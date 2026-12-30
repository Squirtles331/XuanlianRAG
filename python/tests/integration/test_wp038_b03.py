"""B03 资料空间的真实回环 HTTP 验收。

使用合成签名主体、虚构分类回执和临时原件。实际启动应用、PG 事务和解析子进程，
不访问企业资料、公共存储或模型服务。
"""

import os
import socket
import time
from threading import Thread
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn
from sqlalchemy import text

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.knowledge.catalog.contracts import AddVersion, DocumentVersion, Upload
from industrial_ai.knowledge.parser.service import recorded_versions
from tests.integration.test_wp019_registry import fx as fx
from tests.integration.test_wp037_catalog import _command, _fails, _file
from tests.integration.test_wp037_catalog import env as env
from tests.integration.test_wp038_parser import _event, _parser

pytestmark = [pytest.mark.integration, pytest.mark.e2e]


@pytest.fixture
def api(env):
    """使用系统分配的回环端口运行真实服务。

    客户端不读取系统代理，关闭访问日志避免输出查询参数。退出时有界等待线程停止。
    """
    who = env.identity
    app = create_app(
        Settings(environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]),
        agent_access=who.authenticate,
        catalog_factory=env.make,
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_config=None, ws="none"))
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and worker.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert server.started
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}/api/v1/",
                headers={"Authorization": "Bearer " + who.jti},
                trust_env=False,
                timeout=10,
            ) as client:
                yield client
        finally:
            server.should_exit = True
            worker.join(5)
            assert not worker.is_alive()


def _send(api, path, data, *, method="POST"):
    """提交独立的受权命令并核对响应元数据。

    不把原件、凭据或请求体拼接进错误信息。
    """
    response = api.request(method, path, json=data, headers={"Idempotency-Key": uuid4().hex})
    assert response.status_code in (200, 201)
    assert response.headers["Cache-Control"] == "no-store"
    assert UUID(response.headers["X-Trace-Id"])
    return response.json()


def _progress(api, *versions):
    """一次请求查询指定原版，包含不同文档及同一文档的不同版本。

    记录顺序以调用者的原版顺序为准。
    """
    return api.get("documents/progress", params={"version_ids": ",".join(map(str, versions))})


def test_b03_project_personal_version_retention_and_batch_progress(env, api):
    """真实服务串联项目和个人空间、隔离、扫描分级、解析、下载、版本及移除。

    批次同时覆盖未扫描、已扫描无解析和已有解析修订。已移除原件仍按策略留存，
    但不再提供下载、解析摘要或批次状态。
    """
    who = env.identity
    sources = ["项目原件 12.00".encode(), "个人临时原件 0.50".encode()]
    versions = []
    for kind, data in zip(("project", "personal"), sources, strict=True):
        space = _send(api, "knowledge-spaces", {"name": "批次样本", "kind": kind})
        assert space["kind"] == kind and UUID(space["project_id"]) == who.project
        who.grant(UUID(space["space_id"]))
        upload = Upload(space_id=space["space_id"], **_file(data))
        v = DocumentVersion.model_validate(
            _send(api, "documents/uploads", upload.model_dump(mode="json"))
        )
        assert v.source_ref == upload.source_ref and v.state == "QUARANTINED"
        path = f"documents/{v.document_id}/versions/{v.version_id}/content"
        assert api.get(path).status_code == 403
        who.grant(v.document_id)
        assert api.get(path).json()["code"] == "SCAN_REQUIRED"
        versions.append(v)
    assert {s["kind"] for s in api.get("knowledge-spaces").json()["items"]} == {
        "project",
        "personal",
    }
    project, personal = versions
    batch = (personal.version_id, project.version_id)
    start = _progress(api, *batch).json()
    assert start["scanned"] == start["parsed"] == 0
    for index, version in enumerate(versions):
        doc = f"documents/{version.document_id}"
        info = _send(api, doc + "/process", _command(version).model_dump(mode="json"))
        ready = DocumentVersion.model_validate(info)
        assert ready.classification == "D2_internal" and ready.state == "READY"
        assert ready.generation_id is None
        path = f"{doc}/versions/{ready.version_id}/content"
        assert api.get(path).content == sources[index]
        scanned = _progress(api, *batch).json()
        assert (scanned["scanned"], scanned["parsed"]) == (index + 1, index)
        # 取真实事件并用原主体交付给受信工作入口，HTTP 请求本身不能指定扫描结果。
        ir = _parser(env).consume(_event(env, ready))
        quality = api.get(doc + "/quality", params={"version_id": str(ready.version_id)}).json()
        assert quality["parse_id"] == str(ir.parse_id) and ir.source_ref == ready.source_ref
        assert sources[index].decode() == ir.blocks[0].text
        assert api.get(f"{doc}/versions/{ready.version_id}").json() == info
        versions[index] = ready
    project, personal = versions
    complete = _progress(api, *batch)
    assert complete.headers["Cache-Control"] == "no-store"
    assert complete.json() == {
        "scanned": 2,
        "parsed": 2,
        "items": [
            {
                "document_id": str(v.document_id),
                "version_id": str(v.version_id),
                "state": "READY",
                "parsed": True,
            }
            for v in (personal, project)
        ],
    }
    doc = f"documents/{project.document_id}"
    change = AddVersion(expected_revision=project.revision, **_file("第二版".encode()))
    newer = DocumentVersion.model_validate(
        _send(api, doc + "/versions", change.model_dump(mode="json"))
    )
    assert newer.version == 2 and newer.state == "QUARANTINED"
    status = _progress(api, newer.version_id, *batch).json()
    assert [item["parsed"] for item in status["items"]] == [False, True, True]
    original = f"{doc}/versions/{project.version_id}/content"
    assert api.get(original).content == sources[0]
    removed = _send(api, doc, _command(newer).model_dump(mode="json"), method="DELETE")
    assert removed["state"] == "DELETED"
    assert api.get(original).status_code == 403
    assert (
        api.get(doc + "/quality", params={"version_id": str(project.version_id)}).status_code == 403
    )
    denied = _progress(api, *batch)
    assert denied.status_code == 403 and all(str(v) not in denied.text for v in batch)
    assert _progress(api, personal.version_id).json()["parsed"] == 1
    with who.engine.begin() as conn:
        blob = conn.execute(
            text("""
            SELECT b.id,b.digest,b.size FROM document_blob_ref b
            JOIN document_version v ON v.blob_id=b.id
            WHERE v.tenant_id=:t AND v.id=:v AND v.state='DELETED'
            AND v.retain_until > clock_timestamp()
        """),
            dict(t=who.tenant, v=project.version_id),
        ).one()
    assert env.blobs.read(who.tenant, blob.id, blob.digest, blob.size) == sources[0]


def test_b03_progress_rejects_ambiguous_unknown_and_revoked(env, api):
    """错误参数拒绝进入业务查询，未知或已撤权原版不得返回部分结果。

    包含重复字段、重复标识、数量上限和不规范 UUID。
    """
    a, b = env.upload(), env.upload()
    for ids in (
        (),
        ("x" * 36,),
        (a.version_id, a.version_id),
        (uuid4().hex, uuid4()),
        tuple(uuid4() for _ in range(21)),
    ):
        assert _progress(api, *ids).status_code == 422
    repeated = [("version_ids", str(v.version_id)) for v in (a, b)]
    assert api.get("documents/progress", params=repeated).status_code == 400
    assert _progress(api, a.version_id, b.version_id).status_code == 200
    env.identity.remove(b.document_id)
    for last in (uuid4(), b.version_id):
        denied = _progress(api, a.version_id, last)
        assert denied.status_code == 403 and "items" not in denied.json()
        assert str(a.version_id) not in denied.text and str(last) not in denied.text


def test_b03_progress_rechecks_generation_and_acl(env):
    """批量查询同样核验已发布代际和处理中的实时撤权。

    模拟在解析修订查询返回后失去授权，整批都不能交付。
    """
    v = env.publish()
    query = env.catalog.progress
    assert query((v.version_id,), recorded_versions).items[0].state == "PUBLISHED"
    saved = env.generation.pop(v.version_id)
    _fails(ErrorCode.INDEX_NOT_READY, query, (v.version_id,), recorded_versions)
    env.generation[v.version_id] = saved.model_copy(update={"approved": False})
    _fails(ErrorCode.APPROVAL_REQUIRED, query, (v.version_id,), recorded_versions)
    env.generation[v.version_id] = saved

    def revoke(conn, tenant, project, versions):
        """模拟查询前后目录授权变化。

        同一事务删除当前资源的授权记录，拒绝查询后应一并回滚。
        """
        result = recorded_versions(conn, tenant, project, versions)
        conn.execute(
            text("DELETE FROM resource_acl WHERE tenant_id=:t AND resource_id=:doc"),
            dict(t=tenant, doc=v.document_id),
        )
        return result

    _fails(ErrorCode.ACL_DENIED, query, (v.version_id,), revoke)
    assert query((v.version_id,), recorded_versions).scanned == 1
