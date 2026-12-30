"""受控 PG 中的显式订阅和影响矩阵。

使用合成资源、回归授权逻辑夹具，不代表真实授权或验收。
"""

from uuid import uuid4

import pytest
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.contracts import BindBundle, BundleSpec
from industrial_ai.industry.assets.service import AssetCatalog, AssetPorts
from industrial_ai.industry.assets.strategy import OptIn, StrategyService, Subscription
from tests.integration.test_wp019_registry import fx as fx
from tests.integration.test_wp052_assets import publish

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "revocation",
    ["owner", "peer_replay", "peer_read", "new_subscriber", "binding_version", "current"],
)
def test_subscription(fx, revocation: str) -> None:
    """A 升级不能改变 B，未完成全量回归前不能升级。

    订阅回放重新验证授权，回退保留历史版本。
    """
    c = AssetCatalog(
        fx.engine,
        fx.access,
        AssetPorts(
            fx.m04,
            lambda c, a, r, op: r.scope_id == a.project_id,
            lambda *_: False,
            lambda c, a, r: r.kind == "I01",
        ),
    )
    base = publish(fx, c, "base")
    members = [uuid4(), uuid4()]
    proofs = set()
    release_id = uuid4()
    service = StrategyService(
        c,
        lambda _, a, s, op: s.agent_id in members and s.release_id == release_id,
        lambda _, a, agent, fp, proof: (agent, fp, proof) in proofs,
    )
    for agent in members:
        fx.grant(agent)
    if revocation == "current":
        assert service.current(members[0]) is None
        with pytest.raises(DomainError) as unknown:
            service.current(uuid4())
        assert unknown.value.code == ErrorCode.ACL_DENIED
    for version in (1, 2):
        spec = BundleSpec(bundle_key="common", version=version, revisions=(base.revision_id,))
        manifest = fx.manifest(
            c.validate_bundle(spec).model_dump(mode="json"), expected=version - 1
        )
        bundle = c.bind_bundle(BindBundle(spec=spec, manifest_id=manifest), str(version))
        fx.grant(bundle.bundle_id)
        for agent in members if version == 1 else members[:1]:
            sub = Subscription(
                agent_id=agent,
                release_id=release_id,
                bundle_id=bundle.bundle_id,
                expected_revision=version - 1,
                private=(),
            )
            impact = service.analyze(sub)
            data = OptIn(proposal=sub, fingerprint=impact.fingerprint, proof_id=uuid4())
            key = f"{version}.{agent}"
            proofs.add((agent, impact.fingerprint, data.proof_id))
            if version == 2:
                assert set(impact.subscribers) == set(members)
                with pytest.raises(DomainError) as exc:
                    service.subscribe(data, key)
                assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
            proofs.update((a, impact.fingerprint, data.proof_id) for a in impact.subscribers)
            binding = service.subscribe(data, key)
            assert binding == service.subscribe(data, key)
            assert binding.revision == version
    with fx.engine.begin() as conn:
        assert service.resolve(conn, members[1], 1).selection.proposal.bundle_id != bundle.bundle_id
        assert service.resolve(conn, members[0], 2).selection.proposal.bundle_id == bundle.bundle_id
    if revocation == "current":
        assert service.current(members[0]) == binding
        assert service.current(members[1]).revision == 1
        proofs.remove((members[1], data.fingerprint, data.proof_id))
        with pytest.raises(DomainError) as revoked:
            service.current(members[0])
        assert revoked.value.code == ErrorCode.APPROVAL_REQUIRED
        assert service.current(members[1]).revision == 1
        return
    if revocation == "binding_version":
        # v2 的写入以前置 v1 为 CAS 条件，读取必须按实际请求的 v2 授权。
        # 在同一资源上先限制到第一版，再明确切换至第二版。
        for allowed, denied in ((1, 2), (2, 1)):
            with fx.engine.begin() as conn:
                conn.execute(
                    text("""
                    UPDATE resource_acl SET required_object_version=:version
                    WHERE tenant_id=:tenant AND project_id=:project AND resource_id=:agent
                """),
                    dict(
                        version=str(allowed), tenant=fx.tenant, project=fx.project, agent=members[0]
                    ),
                )
                assert service.resolve(conn, members[0], allowed).revision == allowed
            with pytest.raises(DomainError) as exc, fx.engine.begin() as conn:
                service.resolve(conn, members[0], denied)
            assert exc.value.code == ErrorCode.ACL_DENIED
        return
    if revocation == "new_subscriber":
        # 后续增加的消费者不在原有矩阵内，不能反向要求补签旧版本。
        members.append(uuid4())
        fx.grant(members[-1])
        extra = sub.model_copy(update={"agent_id": members[-1], "expected_revision": 0})
        matrix = service.analyze(extra)
        approval = OptIn(proposal=extra, fingerprint=matrix.fingerprint, proof_id=uuid4())
        proofs.update((a, matrix.fingerprint, approval.proof_id) for a in matrix.subscribers)
        assert service.subscribe(approval, "added").revision == 1
        assert service.subscribe(data, key) == binding
        return
    if revocation.startswith("peer"):
        proofs.remove((members[1], data.fingerprint, data.proof_id))
        with pytest.raises(DomainError) as revoked:
            if revocation == "peer_replay":
                service.subscribe(data, key)
            else:
                with fx.engine.begin() as conn:
                    service.resolve(conn, members[0], 2)
        assert revoked.value.code == ErrorCode.APPROVAL_REQUIRED
        # B 的原版具有单独的回归批准，升级 A 的授权撤回不能影响 B。
        with fx.engine.begin() as conn:
            assert service.resolve(conn, members[1], 1).revision == 1
        return
    fx.remove(members[0])
    with pytest.raises(DomainError) as exc:
        service.subscribe(data, key)
    assert exc.value.code == ErrorCode.ACL_DENIED
