"""同一授权事务串联诊断确认、规划和材料提纲。

在临时 PostgreSQL 登记虚构问卷与模板，不签署实际业务材料。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.material import Outline
from industrial_ai.industry.assets.cards import ReviewProof, Template, reviewer
from industrial_ai.industry.assets.contracts import (
    AppendAsset,
    Content,
    RegisterAsset,
    ReleaseAsset,
    digest,
)
from industrial_ai.industry.assets.diagnosis import Diagnosis
from industrial_ai.industry.assets.planning import Blueprint, Planning, WritingRequest
from industrial_ai.industry.assets.service import AssetCatalog, AssetPorts
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp063_diagnosis import example
from tests.unit.test_wp064_planning import route

pytestmark = pytest.mark.integration


def test_authorized_diagnosis_to_plan(fx):
    """固定诊断依据和已批准的建设模板才能生成 M23 提纲。

    同摘要不同快照、重新签核前的撤回、错误连接均需拒绝。
    """
    scope, method, observed = example()
    template = Template(
        kind="I08",
        asset_key="construction",
        industries=(scope.industry,),
        scenarios=("construction",),
        material_type="construction",
        sections=("overview",),
        required_facts=("sample",),
        layout="sample",
        formats=("md",),
    )
    cards = {}
    decisions = {}

    def read(conn, access, ref, checksum):
        """仅返回当前主体被授权的固定内容。

        独立核对内容摘要，模拟受信对象读取端。
        """
        assert access is fx.access
        value = cards[ref]
        assert digest(value) == checksum
        return value

    def proof(conn, access, item, card):
        """合成目录审批投影，只在本次测试租户内有效。

        每一份卡使用独立的审批引用。
        """
        return ReviewProof(
            tenant_id=fx.tenant,
            revision_id=item.revision_id,
            revision_digest=item.digest,
            decision_ref=decisions[item.content.card_ref],
            signer=method.approver,
            expires_at=fx.expiry,
            decision="approved",
        )

    catalog = AssetCatalog(
        fx.engine,
        fx.access,
        AssetPorts(
            fx.m04,
            lambda c, a, r, op: r.scope_id == fx.project,
            lambda *_: False,
            reviewer(read, proof),
        ),
    )

    def publish(card):
        """通过真实目录及发布清单登记临时卡版本。

        不直接更新资产或审批状态列。
        """
        content = Content(
            source_ref=uuid4(),
            source_version="1",
            card_ref=uuid4(),
            card_digest=digest(card.model_dump(mode="json")),
            valid_from=datetime.now(UTC) - timedelta(minutes=1),
            valid_to=fx.expiry,
        )
        cards[content.card_ref] = card.model_dump(mode="json")
        decisions[content.card_ref] = uuid4()
        asset = catalog.create(
            RegisterAsset(
                kind=card.kind, asset_key=card.asset_key, scope_kind="project", scope_id=fx.project
            ),
            card.kind,
        )
        for ref in (asset.asset_id, content.source_ref, content.card_ref):
            fx.grant(ref)
        draft = catalog.append(
            asset.asset_id, AppendAsset(expected_revision=1, content=content), card.kind
        )
        manifest = fx.manifest(
            catalog.validate(asset.asset_id, draft.revision_id).model_dump(mode="json")
        )
        catalog.publish(
            asset.asset_id,
            ReleaseAsset(revision_id=draft.revision_id, manifest_id=manifest),
            card.kind,
        )
        return draft.revision_id

    fx.grant(scope.factory_id)
    scope = scope.model_copy(update={"method_revision": publish(method)})
    decision, signer = uuid4(), uuid4()
    transactions = []
    active = [True]
    diagnosis = Diagnosis(
        catalog,
        read,
        lambda *_: observed,
        lambda conn, a, ref, s, d: (
            signer
            if ref == decision and active[0] and transactions[-1] is conn and s == scope
            else None
        ),
    )
    result = diagnosis.candidate(scope)
    path = route().model_copy(
        update={"diagnosis_digest": result.fingerprint(), "snapshot_digest": scope.snapshot_digest}
    )
    request = WritingRequest(
        run_id=uuid4(),
        material_id=uuid4(),
        industry=scope.industry,
        kind="construction",
        template_revision=publish(template),
        template_digest=digest(template.model_dump(mode="json")),
        snapshot_id=scope.snapshot_id,
        snapshot_digest=scope.snapshot_digest,
        requested_format="md",
        diagnosis_digest=result.fingerprint(),
        roadmap=path,
    )

    def chapters(conn, access, data, card, order):
        """记录实际事务，验证分期顺序与受信布局。

        诊断查询不得另开会话或使用配置时的历史结论。
        """
        transactions.append(conn)
        assert tuple(order) == path.sequence() and template == card
        return (Blueprint(key="overview", title="合成提纲", required=("sample",)),)

    plan = Planning(catalog, read, chapters).with_diagnosis(diagnosis, scope, decision)
    outline = Outline.model_validate(plan.plan(request))
    assert outline.snapshot.ref == scope.snapshot_id
    assert outline.template.ref == request.template_revision
    with pytest.raises(DomainError) as changed:
        plan.plan(request.model_copy(update={"snapshot_id": uuid4()}))
    assert changed.value.code == ErrorCode.VERSION_CONFLICT
    active[0] = False
    with pytest.raises(DomainError) as revoked:
        plan.plan(request)
    assert revoked.value.code == ErrorCode.APPROVAL_REQUIRED
    with fx.engine.connect() as idle, pytest.raises(DomainError) as missing:
        diagnosis.confirmed(scope, result.fingerprint(), decision, conn=idle)
    assert missing.value.code == ErrorCode.ACL_DENIED
