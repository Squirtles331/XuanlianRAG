"""通过真实目录、事实、材料、审核与成果库演练从提纲交付草稿。

测试全部使用隔离数据和合成签核引用，不产生正式件。
"""

from datetime import UTC, datetime, timedelta
from io import BytesIO
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.industrial import IndustrialPorts
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.delivery import Delivery
from industrial_ai.engines.artifact.planning import PlannedDelivery
from industrial_ai.engines.fact.contracts import FactDecision
from industrial_ai.engines.fact.service import FactService
from industrial_ai.engines.fact.snapshots import Freeze, Selection, SnapshotService
from industrial_ai.engines.review.gate import ReviewGate, ReviewRule
from industrial_ai.engines.writing.editing import MaterialEditor
from industrial_ai.engines.writing.material import Reference
from industrial_ai.engines.writing.snapshots import SnapshotBinding
from industrial_ai.industry.assets.cards import ReviewProof, Template, load_card, reviewer
from industrial_ai.industry.assets.contracts import (
    AppendAsset,
    Content,
    RegisterAsset,
    ReleaseAsset,
    digest,
)
from industrial_ai.industry.assets.planning import Blueprint, Planning, WritingRequest
from industrial_ai.industry.assets.service import AssetCatalog, AssetPorts
from industrial_ai.interfaces.delivery import delivery_router
from industrial_ai.interfaces.planned_delivery import planned_delivery_router
from industrial_ai.platform.releases.governed import GovernedReleases
from tests.integration.test_compat_registry import config
from tests.integration.test_wp055_facts import facts as facts

pytestmark = pytest.mark.integration


def _planning(fx, snapshot, fmt):
    """发布真实目录模板，绑定固定运行与快照。

    夹具中的章节配置只允许对应的业务请求，未知事实必须保留待补。
    """
    template = Template(
        kind="I08",
        asset_key="consult",
        industries=("synthetic",),
        scenarios=("presales",),
        material_type="presales",
        sections=("line",),
        required_facts=("load", "missing"),
        layout="sample",
        formats=("md", "docx"),
    )
    content = Content(
        source_ref=uuid4(),
        source_version="1",
        card_ref=uuid4(),
        card_digest=digest(template.model_dump(mode="json")),
        valid_from=datetime.now(UTC) - timedelta(minutes=1),
        valid_to=fx.expiry,
    )

    chapter = Blueprint(key="line", title="合成工况", required=template.required_facts)

    def bind(engine, access):
        """每次使用调用者当前的授权构建目录。

        对象读取不得跨请求复用创建模板时的主体或数据库。
        """

        def read(conn, current, ref, checksum):
            """仅提供本次受审模板。

            模板原文始终匹配固定对象摘要。
            """
            assert current is access and conn.engine is engine
            assert (ref, checksum) == (content.card_ref, content.card_digest)
            return template.model_dump(mode="json")

        ports = AssetPorts(
            GovernedReleases(engine, access),
            lambda c, a, r, op: r.scope_id == a.project_id,
            lambda *_: False,
            reviewer(read, lambda *_: proof),
        )
        return Planning(AssetCatalog(engine, access, ports), read, lambda *_: (chapter,))

    registry = bind(fx.engine, fx.access).catalog
    asset = registry.create(
        RegisterAsset(kind="I08", asset_key="consult", scope_kind="project", scope_id=fx.project),
        "register",
    )
    for resource in (asset.asset_id, content.source_ref, content.card_ref):
        fx.grant(resource)
    draft = registry.append(
        asset.asset_id, AppendAsset(expected_revision=1, content=content), "append"
    )
    proof = ReviewProof(
        tenant_id=fx.tenant,
        revision_id=draft.revision_id,
        revision_digest=draft.digest,
        decision_ref=uuid4(),
        signer=uuid4(),
        expires_at=fx.expiry,
        decision="approved",
    )
    manifest = fx.manifest(
        registry.validate(asset.asset_id, draft.revision_id).model_dump(mode="json")
    )
    registry.publish(
        asset.asset_id, ReleaseAsset(revision_id=draft.revision_id, manifest_id=manifest), "publish"
    )
    data = WritingRequest(
        run_id=uuid4(),
        material_id=uuid4(),
        industry="synthetic",
        kind="presales",
        template_revision=draft.revision_id,
        template_digest=content.card_digest,
        snapshot_id=snapshot.snapshot_id,
        snapshot_digest=snapshot.digest,
        requested_format=fmt,
    )
    fx.grant(data.material_id)
    return bind, data


def _confirmed(facts, fmt):
    """经原事实和快照端口创建提纲输入。

    独立应用请求继续使用相同的事实依据与合成确认凭据。
    """
    fx, svc, item, allowed, _ = facts
    candidate = svc.propose(item, "candidate")
    decision = FactDecision(expected_generation=1, action="confirm", decision_id=uuid4())
    allowed.add(decision.decision_id)
    confirmed = svc.decide(candidate.candidate_id, decision, "confirm")
    req = Freeze(items=(Selection(fact_id=confirmed.fact_id, revision=1),), decision_id=uuid4())
    snapshots = SnapshotService(svc, lambda c, a, i, h: i == req.decision_id, lambda *_: None)
    frozen = snapshots.freeze(req, "snapshot")
    bind, request = _planning(fx, frozen, fmt)
    return fx, item, snapshots, bind, request


@pytest.mark.parametrize("fmt", ["md", "docx"])
def test_snapshot_to_registered_draft(facts, fmt):
    """同一命令从文件上传中断处恢复，检查初稿、问题和下载全程可追溯。

    改格式不复用旧请求，事实来源撤销后重放和下载都应阻断。
    """
    fx, item, snapshots, bind, request = _confirmed(facts, fmt)
    plan = bind(fx.engine, fx.access)
    refs, objects, files = {}, {}, {}
    failures = [True]

    def sources(conn, access, doc, action):
        """同步复查材料引用的模板和事实快照。

        来源检查不依赖当前路由，也适用于单独下载。
        """
        card = load_card(conn, plan.catalog, doc.outline.template.ref, plan.read)
        return (
            request.snapshot_id == doc.outline.snapshot.ref
            and digest(card.model_dump(mode="json")) == doc.outline.template.digest_hex
        )

    def put(data, doc, key):
        """隔离对象区同时固定命令号、完整请求和候选正文。

        已上传的对象不可由另一个请求重新解释。
        """
        if key not in refs:
            refs[key] = Reference(ref=uuid4(), digest_hex=doc.digest())
            fx.grant(refs[key].ref)
            objects[refs[key]] = (data, doc)
        if objects[refs[key]] != (data, doc):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "候选请求变化")
        return refs[key]

    def upload(access, key, body, checksum):
        """第一次写入后丢失应答，随后原命令可重试。

        多次写入必须保持文件字节一致。
        """
        assert files.setdefault(key, body) == body
        if failures:
            failures.pop()
            raise OSError
        return key

    check = SnapshotBinding(snapshots.material_values, sources)
    store = MaterialEditor(fx.engine, fx.access, check, lambda a, r: objects[r][1])
    rule = ReviewRule(revision=Reference(ref=uuid4(), digest_hex="d" * 64))
    gate = ReviewGate(
        fx.engine,
        fx.access,
        check.review(lambda *_: (rule, None)),
        lambda *_: pytest.fail("不应签核"),
    )
    delivery = Delivery(store, gate, upload, lambda a, k: files[k])
    service = PlannedDelivery(
        plan, delivery, put, lambda data, doc: (data, doc) in objects.values()
    )
    app = FastAPI()
    app.include_router(delivery_router(lambda *_: delivery))
    app.include_router(planned_delivery_router(lambda *_: service))
    url = "/api/v1/materials/from-plan"
    body = request.model_dump(mode="json")
    headers = {"Authorization": "Bearer synthetic", "Idempotency-Key": "prepared"}
    with TestClient(app, headers=headers) as client:
        assert client.post(url, json={**body, "formal": True}).status_code == 422
        assert client.post(url, json={**body, "snapshot_digest": "0" * 64}).status_code == 409
        assert not objects and not files
        failed = client.post(url, json=body)
        assert failed.json()["code"] == "EFFECT_UNKNOWN" and len(files) == 1
        response = client.post(url, json=body)
        assert response.status_code == 201, response.text
        result = response.json()
        assert client.post(url, json=body).json() == result
        assert client.post(url, json={**body, "run_id": str(uuid4())}).status_code == 409
        assert result["revision"] == 1 and result["artifact"]["formal"] is False
        assert {i["reason"] for i in result["review"]["findings"]} == {"missing", "unverified"}
        route = f"/api/v1/materials/{request.material_id}"
        material = client.get(route).json()
        assert material["facts"][0]["value"] == "12.50 kg"
        assert material["facts"][1]["value"] is None
        assert client.get(route + "/reviews/latest").json() == result["review"]
        download = "/api/v1/artifacts/" + result["artifact"]["id"] + "/download"
        content = client.get(download)
        assert content.status_code == 200
        if fmt == "md":
            assert "草稿" in content.text and r"12\.50 kg" in content.text
        else:
            with ZipFile(BytesIO(content.content)) as archive:
                body_xml = archive.read("word/document.xml").decode()
            assert "草稿" in body_xml and "12.50 kg" in body_xml
        assert (
            client.post(
                url, json={**body, "requested_format": "docx" if fmt == "md" else "md"}
            ).status_code
            == 409
        )
        with fx.engine.connect() as conn:
            for table in ("material_revision", "review_report", "artifact"):
                assert (
                    conn.scalar(
                        text(f"SELECT count(*) FROM {table} WHERE material_id=:m"),
                        {"m": request.material_id},
                    )
                    == 1
                )
        fx.remove(item.evidence[0].document_id)
        assert client.post(url, json=body).status_code == 403
        assert client.get(download).status_code == 403
        assert len(objects) == len(files) == 1


def test_planned_delivery_uses_current_application_context(facts):
    """通过唯一组合根创建初稿并自动换请求复核。

    身份相同但错误复用上个请求的服务也应在进入业务前被拒绝。
    """
    fx, _, snapshots, bind, request = _confirmed(facts, "md")
    objects, files = {}, {}
    contexts, services = [], []
    stale = False
    rule = ReviewRule(revision=Reference(ref=uuid4(), digest_hex="d" * 64))

    def delivery(engine, access):
        """将模板、快照、事实、审核和交付绑定到当前凭据解析结果。

        所有回读依旧使用应用本次请求的事务和身份。
        """
        contexts.append(access.trace_id)
        plan = bind(engine, access)
        old = snapshots.facts
        active = FactService(engine, access, old.dictionary, old.evidence, old.approve)
        source = SnapshotService(active, snapshots.decision, snapshots.formula)

        def check(conn, principal, doc, action):
            """每次核对同请求的授权上下文与受审卡。

            在成果下载中也要重新检查来源。
            """
            assert principal is access
            card = load_card(conn, plan.catalog, doc.outline.template.ref, plan.read)
            return digest(card.model_dump(mode="json")) == doc.outline.template.digest_hex

        binding = SnapshotBinding(source.material_values, check)
        store = MaterialEditor(engine, access, binding, lambda a, r: objects[r][1])
        gate = ReviewGate(
            engine,
            access,
            binding.review(lambda *_: (rule, None)),
            lambda *_: pytest.fail("不签核"),
        )

        def upload(principal, key, body, checksum):
            """按原命令号保留文件，重试不能替换已生成的字节。

            只允许当前身份写入隔离区。
            """
            assert principal is access and files.setdefault(key, body) == body
            return key

        return Delivery(store, gate, upload, lambda a, k: files[k])

    def planned(current):
        """绑定本次请求的交付端，并单独演练错误复用上次服务。

        已成功的对象不能被重试覆盖。
        """
        if stale:
            return services[0]

        def put(data, doc, key):
            """以固定的临时对象号登记唯一受控候选。

            对象权限按原合成主体授予，其他主体不能借用。
            """
            ref = Reference(ref=key, digest_hex=doc.digest())
            if ref not in objects:
                fx.grant(key)
                objects[ref] = (data, doc)
            assert objects[ref] == (data, doc)
            return ref

        service = PlannedDelivery(
            bind(current.engine, current.access),
            current,
            put,
            lambda data, doc: (data, doc) in objects.values(),
        )
        services.append(service)
        return service

    app = create_app(
        config(),
        agent_access=fx.authenticate,
        industrial=IndustrialPorts(delivery=delivery, planned_delivery=planned),
    )
    url = "/api/v1/materials/from-plan"
    body = request.model_dump(mode="json")
    headers = {"Authorization": "Bearer " + fx.jti, "Idempotency-Key": "application"}
    with TestClient(app, headers=headers) as client:
        created = client.post(url, json=body)
        assert created.status_code == 201, created.text
        assert UUID(created.headers["x-trace-id"]) == contexts[-1]
        artifact = created.json()["artifact"]
        assert artifact["formal"] is False and artifact["material_id"] == str(request.material_id)
        stale = True
        refused = client.post(url, json=body)
        assert refused.status_code == 403 and refused.json()["code"] == "ACL_DENIED"
        stale = False
        replay = client.post(url, json=body)
        assert replay.status_code == 201 and replay.json() == created.json()
        download = "/api/v1/artifacts/" + artifact["id"] + "/download"
        assert client.get(download).content == files[UUID(artifact["id"])]
        fx.remove(fx.project)
        assert client.get(download).status_code == 403
        assert len(contexts) == len(set(contexts)) == 5
        assert len(files) == len(objects) == 1
