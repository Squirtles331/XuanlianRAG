"""组合树的记忆与专业资产授权回归。

在隔离 PostgreSQL 测试库中使用合成审批，覆盖跨工作包读取和撤销。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.cards import ReviewProof, reviewer
from industrial_ai.industry.assets.contracts import (
    AppendAsset,
    BindBundle,
    BundleSpec,
    Content,
    RegisterAsset,
    ReleaseAsset,
    digest,
)
from industrial_ai.industry.assets.diagnosis import Diagnosis
from industrial_ai.industry.assets.service import AssetCatalog, AssetPorts
from industrial_ai.industry.assets.strategy import OptIn, StrategyService, Subscription
from tests.integration.test_wp019_registry import fx as fx
from tests.integration.test_wp047_memory import memory as memory
from tests.integration.test_wp048_recall import _confirm, _reader
from tests.unit.test_wp063_diagnosis import example

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("resource", ["source_ref", "value_ref", "project"])
def test_recall_rechecks_earlier_memory_after_last_policy(memory, resource):
    """WP047 的第二条策略读取期间撤销第一条授权。

    WP048 上下文可由外层事务调用，必须在交付前自行核对整页和项目权限。
    """
    fx, svc, proposal = memory
    body = "测试汇总"
    for _ in range(2):
        value = proposal.value.model_copy(update={"source_ref": uuid4(), "value_ref": uuid4()})
        fx.grant(value.source_ref)
        fx.grant(value.value_ref)
        _confirm(svc, proposal.model_copy(update={"value": value}), body)
    reader = _reader(svc, proposal.scope, body)
    assert len(reader.recall(proposal.scope, "汇总").slots) == 2
    seen = []
    policy = svc.policy

    def revoke(conn, access, scope, op, field, value):
        """在最终复核第二条时插入更高版本拒绝策略。

        原记录仍被锁定，独立事务可写入新策略。
        """
        if op == "recall" and value:
            seen.append(value)
            if len(seen) == 4:
                target = fx.project if resource == "project" else getattr(seen[2], resource)
                with fx.engine.begin() as other:
                    other.execute(
                        text("""
                        INSERT INTO resource_acl(id,tenant_id,project_id,resource_id,
                            subject_id,actions,policy_revision)
                        VALUES(:id,:tenant,:project,:ref,:actor,'[]',2)
                    """),
                        dict(
                            id=uuid4(),
                            tenant=fx.tenant,
                            project=fx.project,
                            ref=target,
                            actor=fx.actor,
                        ),
                    )
        return policy(conn, access, scope, op, field, value)

    svc.policy = revoke
    with pytest.raises(DomainError) as exc, fx.engine.begin() as conn:
        reader.for_context(conn, proposal.scope, "汇总")
    assert exc.value.code == ErrorCode.ACL_DENIED
    assert len(seen) == 4 and seen[2] != seen[3]


@pytest.mark.parametrize("phase", ["subscribe", "read", "replay", "diagnosis"])
def test_catalog_revoked_while_consumer_checks_proof(fx, phase):
    """WP052、053 发布现场授权的方法，WP054 与 WP063 消费期间撤签。

    使用真实目录、M04 清单和固定包。审批端口只处理本测试合成的方法版本。
    """
    scope, method, observed = example()
    approved = [True]
    content = Content(
        source_ref=uuid4(),
        source_version="1",
        card_ref=uuid4(),
        card_digest=digest(method.model_dump(mode="json")),
        valid_from=datetime.now(UTC) - timedelta(minutes=1),
        valid_to=fx.expiry,
    )

    def read(conn, access, ref, checksum):
        """只响应原始合成方法编号与版本。

        返回完整卡片供正式合同解析。
        """
        assert ref == content.card_ref and checksum == content.card_digest
        return method.model_dump(mode="json")

    def proof(conn, access, item, card):
        """按实际发布的版本核对审批。

        保持卡片内容不变，仅撤销专业签核。
        """
        return ReviewProof(
            tenant_id=fx.tenant,
            revision_id=item.revision_id,
            revision_digest=item.digest,
            decision_ref=decision,
            signer=method.approver,
            expires_at=fx.expiry,
            decision="approved" if approved[0] else "revoked",
        )

    decision = uuid4()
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
    asset = catalog.create(
        RegisterAsset(
            kind="I07", asset_key=method.asset_key, scope_kind="project", scope_id=fx.project
        ),
        "method",
    )
    for ref in (asset.asset_id, content.source_ref, content.card_ref, scope.factory_id):
        fx.grant(ref)
    draft = catalog.append(
        asset.asset_id, AppendAsset(expected_revision=1, content=content), "draft"
    )
    manifest = fx.manifest(
        catalog.validate(asset.asset_id, draft.revision_id).model_dump(mode="json")
    )
    catalog.publish(
        asset.asset_id, ReleaseAsset(revision_id=draft.revision_id, manifest_id=manifest), "publish"
    )

    if phase == "diagnosis":

        def current(*args):
            """在核实快照时撤销方法。

            观察数据不变也不能沿用已撤销的审批。
            """
            approved[0] = False
            return observed

        service = Diagnosis(catalog, read, current, lambda *_: None)
        with pytest.raises(DomainError) as exc:
            service.candidate(scope.model_copy(update={"method_revision": draft.revision_id}))
        assert exc.value.code == ErrorCode.APPROVAL_REQUIRED and not approved[0]
        return
    spec = BundleSpec(bundle_key="methods", version=1, revisions=(draft.revision_id,))
    manifest = fx.manifest(catalog.validate_bundle(spec).model_dump(mode="json"))
    bundle = catalog.bind_bundle(BindBundle(spec=spec, manifest_id=manifest), "package")
    fx.grant(bundle.bundle_id)
    agent = uuid4()
    fx.grant(agent)
    revoke = [False]

    def regression(*args):
        """只在指定的一次消费者回归中撤签。

        消费者自身回归仍返回通过。
        """
        if revoke[0]:
            approved[0] = False
        return True

    strategy = StrategyService(catalog, lambda *_: True, regression)
    proposal = Subscription(
        agent_id=agent,
        release_id=uuid4(),
        bundle_id=bundle.bundle_id,
        private=(),
        expected_revision=0,
    )
    request = OptIn(
        proposal=proposal, fingerprint=strategy.analyze(proposal).fingerprint, proof_id=uuid4()
    )
    if phase != "subscribe":
        assert strategy.subscribe(request, "once").revision == 1
    revoke[0] = True
    with pytest.raises(DomainError) as exc:
        if phase == "read":
            with fx.engine.begin() as conn:
                strategy.resolve(conn, agent, 1)
        else:
            strategy.subscribe(request, "once")
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED and not approved[0]
    approved[0], revoke[0] = True, False
    assert strategy.subscribe(request, "once").revision == 1
