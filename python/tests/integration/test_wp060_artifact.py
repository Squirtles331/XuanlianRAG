"""真实 PG 发布门禁与隔离的测试对象存储。

审批和复核使用不同的虚构身份，不调用实际签名系统。
"""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.delivery import ArtifactRequest, Delivery, Publication
from industrial_ai.engines.review.gate import ReviewGate, ReviewRule
from industrial_ai.engines.writing.material import Reference
from industrial_ai.engines.writing.store import MaterialStore
from industrial_ai.interfaces.delivery import delivery_router
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp059_review import approved_input, assessment_for, decision_for

pytestmark = pytest.mark.integration


@pytest.fixture
def scoped_delivery(fx):
    """独立审核身份和原作者各持有自身的认证权限。

    测试存储只接受本次临时文件，字节可单独篡改以验证完整性。
    """
    doc = approved_input(fx.actor)
    ref = Reference(ref=uuid4(), digest_hex=doc.digest())
    fx.grant(doc.material_id)
    fx.grant(ref.ref)
    store = MaterialStore(fx.engine, fx.access, lambda *a: True, lambda *a: doc)
    store.create(ref, uuid4())
    rule = ReviewRule(revision=ref)
    assessment = assessment_for(doc, rule)
    gate = ReviewGate(fx.engine, fx.access, lambda *a: (rule, assessment), lambda *a: decision)
    report = gate.record(doc, uuid4())
    actor = fx.actor
    fx.actor = uuid4()
    reviewer = fx.authenticate(fx.engine, fx.jti, uuid4())
    for obj in (fx.project, doc.material_id, ref.ref):
        fx.grant(obj)
    decision = decision_for(report, fx.actor)
    fx.actor = actor
    review = ReviewGate(fx.engine, reviewer, gate.dependencies, gate.signed)
    files = {}

    def upload(access, key, data, digest):
        """测试对象仅能在原租户使用，不暴露地址。

        相同命令不得以其他文件覆盖。
        """
        assert access is fx.access
        files.setdefault(key, data)
        return key

    svc = Delivery(store, gate, upload, lambda a, r: files[r])
    return svc, doc, Publication(report_id=report.report_id, proof=decision.proof), files, review


def test_publish_replay_download_and_revoke(scoped_delivery):
    """直接发布无审核失败，签核后可交付，撤销后重放无效。

    草稿和正式件保留独立的文件及撤销状态。
    """
    svc, doc, request, files, review = scoped_delivery
    draft = svc.draft(doc.material_id, ArtifactRequest(revision=1, format="md"), uuid4())
    command = uuid4()
    with pytest.raises(DomainError):
        svc.publish(draft.id, request, command)
    assert len(files) == 1
    review.decide(doc, request.report_id, request.proof)
    formal = svc.publish(draft.id, request, command)
    assert formal.formal and svc.publish(draft.id, request, command) == formal
    assert "正式成果" in svc.download(formal.id)[1].decode()
    assert "草稿" in svc.download(draft.id)[1].decode()
    assert len(files) == 2
    revoke = uuid4()
    svc.revoke(formal.id, revoke)
    svc.revoke(formal.id, revoke)
    with pytest.raises(DomainError):
        svc.download(formal.id)
    with pytest.raises(DomainError):
        svc.publish(draft.id, request, command)
    with pytest.raises(DomainError) as stale:
        svc.publish(draft.id, request, uuid4())
    assert stale.value.code == ErrorCode.VERSION_CONFLICT
    assert len(files) == 2


@pytest.mark.parametrize("damage", ["downgrade", "format", "draft"])
def test_publication_metadata_cannot_change_role(scoped_delivery, fx, damage):
    """撤销后改标草稿或变更发布来源时不得再下载。

    同一材料同一版式的另一份有效草稿也不能替代原始发布命令。
    """
    svc, doc, request, _, review = scoped_delivery
    spec = ArtifactRequest(revision=1, format="md")
    draft = svc.draft(doc.material_id, spec, uuid4())
    other = svc.draft(doc.material_id, spec, uuid4())
    review.decide(doc, request.report_id, request.proof)
    formal = svc.publish(draft.id, request, uuid4())
    if damage == "downgrade":
        svc.revoke(formal.id, uuid4())
    with fx.engine.begin() as conn:
        if damage == "downgrade":
            conn.execute(text("UPDATE artifact SET formal=false WHERE id=:id"), dict(id=formal.id))
        elif damage == "format":
            conn.execute(
                text("UPDATE artifact_publication SET format='docx' WHERE id=:id"),
                dict(id=formal.id),
            )
        else:
            conn.execute(
                text("UPDATE artifact_publication SET draft_id=:draft WHERE id=:id"),
                dict(id=formal.id, draft=other.id),
            )
    with pytest.raises(DomainError) as exc:
        svc.download(formal.id)
    assert exc.value.code == ErrorCode.RECOVERY_REQUIRED
    assert "草稿" in svc.download(draft.id)[1].decode()


def test_corrupt_file_and_live_access(scoped_delivery, fx):
    """存储层内容不同或失去权限时不泄露字节。

    同幂等键不同格式不能命中历史结果。
    """
    svc, doc, request, files, review = scoped_delivery
    draft = svc.draft(doc.material_id, ArtifactRequest(revision=1, format="docx"), uuid4())
    with pytest.raises(DomainError):
        svc.draft(doc.material_id, ArtifactRequest(revision=1, format="md"), draft.id)
    files[draft.id] = b"x" * draft.size
    with pytest.raises(DomainError) as error:
        svc.download(draft.id)
    assert error.value.code == ErrorCode.RECOVERY_REQUIRED
    review.decide(doc, request.report_id, request.proof)
    with pytest.raises(DomainError) as corrupted:
        svc.publish(draft.id, request, uuid4())
    assert corrupted.value.code == ErrorCode.RECOVERY_REQUIRED
    assert len(files) == 1
    fx.remove(doc.material_id)
    with pytest.raises(DomainError) as error:
        svc.download(draft.id)
    assert error.value.code == ErrorCode.ACL_DENIED


def test_source_revoked_before_registration(scoped_delivery, fx):
    """模拟对象上传与主库登记之间发生撤权。

    只有外部隔离对象存在，主库中不可下载。
    """
    svc, doc, _, files, _ = scoped_delivery
    old = svc.upload

    def delayed(*args):
        """在候选写入后失去上游授权。

        模拟并发安全变更。
        """
        key = old(*args)
        fx.remove(doc.material_id)
        return key

    svc.upload = delayed
    command = uuid4()
    with pytest.raises(DomainError):
        svc.draft(doc.material_id, ArtifactRequest(revision=1, format="md"), command)
    with fx.engine.begin() as conn:
        assert command in files
        assert not conn.scalar(text("SELECT 1 FROM artifact WHERE id=:id"), dict(id=command))


@pytest.mark.parametrize("damage", ["missing", "mime", "mutable"])
def test_damaged_object_or_metadata_requires_recovery(scoped_delivery, fx, damage):
    """登记信息损坏或文件丢失，禁止下载字节或借损坏草稿发布。

    对象端口不得返回可在摘要确认后修改的共享缓冲区。
    """
    svc, doc, request, files, review = scoped_delivery
    draft = svc.draft(doc.material_id, ArtifactRequest(revision=1, format="md"), uuid4())
    review.decide(doc, request.report_id, request.proof)
    if damage == "missing":
        files.pop(draft.id)
    elif damage == "mutable":
        files[draft.id] = bytearray(files[draft.id])
    else:
        with fx.engine.begin() as conn:
            conn.execute(
                text("UPDATE artifact SET mime='text/html' WHERE id=:id"),
                {"id": draft.id},
            )
    with pytest.raises(DomainError) as exc:
        svc.download(draft.id)
    assert exc.value.code == ErrorCode.RECOVERY_REQUIRED
    command = uuid4()
    with pytest.raises(DomainError) as exc:
        svc.publish(draft.id, request, command)
    assert exc.value.code == ErrorCode.RECOVERY_REQUIRED and command not in files


def test_publication_right_removed_while_checking_proof(scoped_delivery, fx):
    """签核回读后只剩读权时不能完成正式登记。

    在本轮隔离事务内降权，使用已写入候选对象定位最终门禁。
    """
    svc, doc, request, files, review = scoped_delivery
    draft = svc.draft(doc.material_id, ArtifactRequest(revision=1, format="md"), uuid4())
    review.decide(doc, request.report_id, request.proof)
    command = uuid4()
    signed = svc.gate.signed

    def read_only(conn, access, proof):
        """模拟存储返回后审批端口同步撤销发布动作。

        授权只改当前合成主体的单一项目。
        """
        if command in files:
            conn.execute(
                text("""
                UPDATE resource_acl SET actions=CAST(:actions AS json)
                WHERE tenant_id=:t AND resource_id=:p AND subject_id=:a
            """),
                dict(actions='["read"]', t=fx.tenant, p=fx.project, a=fx.actor),
            )
        return signed(conn, access, proof)

    svc.gate.signed = read_only
    with pytest.raises(DomainError) as exc:
        svc.publish(draft.id, request, command)
    assert exc.value.code == ErrorCode.ACL_DENIED and command in files
    with fx.engine.begin() as conn:
        assert not conn.scalar(text("SELECT 1 FROM artifact WHERE id=:id"), dict(id=command))


def test_http_proxy_requires_proof_and_key(scoped_delivery):
    """使用实际路由、认证头和签核状态执行代理下载。

    同一幂等键不能变更格式或通过注入字段把草稿变为正式件。
    """
    svc, doc, publication, files, review = scoped_delivery
    app = FastAPI()
    app.include_router(delivery_router(lambda token, trace: svc))
    base = "/api/v1"
    target = f"{base}/materials/{doc.material_id}/artifacts"
    data = {"revision": 1, "format": "docx"}
    headers = {"Authorization": "Bearer synthetic", "Idempotency-Key": "fixture"}
    with TestClient(app) as client:
        assert client.post(target, json=data).status_code == 401
        assert (
            client.post(
                target, headers={"Authorization": "Bearer synthetic"}, json=data
            ).status_code
            == 400
        )
        assert (
            client.post(target, headers=headers, json={**data, "formal": True}).status_code == 422
        )
        output = client.post(target, headers=headers, json=data)
        assert output.status_code == 201
        assert client.post(target, headers=headers, json=data).json() == output.json()
        assert (
            client.post(target, headers=headers, json={**data, "format": "md"}).status_code == 409
        )
        assert len(files) == 1
        path = f"{base}/artifacts/{output.json()['id']}"
        response = client.get(path + "/download", headers=headers)
        assert (
            response.content.startswith(b"PK") and response.headers["cache-control"] == "no-store"
        )
        assert "file_ref" not in client.get(path, headers=headers).json()
        body = publication.model_dump(mode="json")
        assert client.post(path + "/publish", json=body, headers=headers).status_code == 422
        review.decide(doc, publication.report_id, publication.proof)
        final = client.post(path + "/publish", json=body, headers=headers)
        assert final.status_code == 201 and final.json()["formal"]
        path = f"{base}/artifacts/{final.json()['id']}"
        assert (
            client.post(path + "/revoke", json={"revision": 2}, headers=headers).status_code == 409
        )
        assert (
            client.post(path + "/revoke", json={"revision": 1}, headers=headers).status_code == 204
        )
        assert client.get(path + "/download", headers=headers).status_code == 403
        assert "/api/v1/reviews/{report_id}/decisions" in app.openapi()["paths"]


def test_project_read_only_cannot_sign(scoped_delivery, fx):
    """单项材料审批权限不可放大项目权限。

    同一事务必须复核项目和对象，而非仅在打开材料时检查读权限。
    """
    svc, doc, request, _, review = scoped_delivery
    with fx.engine.begin() as conn:
        conn.execute(
            text("""UPDATE resource_acl SET actions=CAST(:actions AS json)
            WHERE resource_id=:project AND tenant_id=:tenant"""),
            dict(actions='["read"]', project=fx.project, tenant=fx.tenant),
        )
    with pytest.raises(DomainError) as sign:
        review.decide(doc, request.report_id, request.proof)
    assert sign.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(DomainError) as record:
        svc.gate.record(doc, uuid4())
    assert record.value.code == ErrorCode.ACL_DENIED


def test_sign_and_revoke_commands_are_unique(scoped_delivery):
    """同一审批不能被第二个命令覆盖。

    不同格式可以分开交付，但不能用同一个撤销命令撤销不同文件。
    """
    svc, doc, request, _, review = scoped_delivery
    cmd = uuid4()
    review.decide(doc, request.report_id, request.proof, command=cmd)
    review.decide(doc, request.report_id, request.proof, command=cmd)
    with pytest.raises(DomainError) as other:
        review.decide(doc, request.report_id, request.proof, command=uuid4())
    assert other.value.code == ErrorCode.VERSION_CONFLICT
    versions = []
    for fmt in ("md", "docx"):
        draft = svc.draft(doc.material_id, ArtifactRequest(revision=1, format=fmt), uuid4())
        versions.append(svc.publish(draft.id, request, uuid4()))
    cmd = uuid4()
    svc.revoke(versions[0].id, cmd)
    with pytest.raises(DomainError) as conflict:
        svc.revoke(versions[1].id, cmd)
    assert conflict.value.code == ErrorCode.VERSION_CONFLICT
    assert svc.inspect(versions[1].id) == versions[1]


def test_upload_timeout_requires_reconciliation(scoped_delivery):
    """未知上传结果不能被当作客户端参数错误或自动重试。

    内部对象信息不得暴露。
    """
    svc, doc, _, _, _ = scoped_delivery

    def timeout(*args):
        """模拟存储服务超时。

        错误正文不得转发给调用方。
        """
        raise TimeoutError("private-object")

    svc.upload = timeout
    app = FastAPI()
    app.include_router(delivery_router(lambda token, trace: svc))
    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/materials/{doc.material_id}/artifacts",
            headers={"Authorization": "Bearer synthetic", "Idempotency-Key": "timeout"},
            json={"revision": 1, "format": "md"},
        )
        assert response.status_code == 503
        assert response.json()["code"] == "EFFECT_UNKNOWN"
        assert not response.json()["retryable"] and "private-object" not in response.text
