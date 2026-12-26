"""DS-0053 STEP-036 WP-018 R2 复验（源 DS-0048/DS-0043）· SECURITY：TC-018-SECURITY-2 / M04-EDGE。

A16 独立编写，期望值取自冻结规格 M04-R02、specs/contracts/05 与
execution/TEST_CASES.json。逐项独立断言：缺失/循环/不兼容/撤销依赖拒发、
过期审批拒绝、在途旧版本不漂移、共享升级不影响未订阅 Agent、撤销不可复用、
陈旧 CAS fence、实时权限活检（真实 M01 AclEvaluator）、受保护字段不可被
局部配置覆盖、错误不回显原文/secret。仅离线（无外部服务/无真实模型）。
"""
import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases import (
    ConfigFieldSpec,
    ConfigRevision,
    ConfigSchema,
    ReleaseError,
    ReleaseManifest,
    ReleaseService,
    ReleaseState,
)
from industrial_ai.platform.security import (
    AclEntry,
    AclEvaluator,
    Action,
    Principal,
    ResourceAcl,
    Scope,
)

_UNIT_DIR = Path(__file__).resolve().parents[1] / "unit"
if str(_UNIT_DIR) not in sys.path:
    sys.path.insert(0, str(_UNIT_DIR))

from _wp018_verify_support import (  # noqa: E402
    VERIFY_APPROVER,
    VERIFY_NOW,
    make_config_revision,
    make_dependency,
    make_manifest,
    make_open_schema,
    make_schema,
    make_tenant,
    publish_manifest,
)

pytestmark = pytest.mark.security


def _published(
    service: ReleaseService,
    tenant,
    *,
    kind: str = "workflow",
    key: str = "verify-sec-main",
    version: str = "1.0.0",
    deps=(),
    **extra: object,
) -> ReleaseManifest:
    """发布一份安全轨夹具清单并返回 PUBLISHED 清单。

    参数:
        service: 发布服务。
        tenant: 租户主键。
        kind/key/version: 资源种类、键与版本。
        deps: 直接依赖声明元组。
        extra: 追加到 ReleaseManifest 的扩展字段。
    返回:
        ReleaseManifest: 发布后的权威清单。
    """
    manifest = make_manifest(
        tenant, kind=kind, key=key, version=version, deps=tuple(deps), **extra
    )
    published, _binding = publish_manifest(service, manifest)
    return published


# ----------------------------------------------------------------------
# M04-EDGE：依赖边界逐项反例
# ----------------------------------------------------------------------
def test_m04_edge_missing_dependency_refused() -> None:
    """M04-EDGE：缺失依赖（引用不存在的精确版本）拒发且不产生假成功。

    独立断言 VERSION_CONFLICT、诊断信息含缺失资源键、清单仍为 DRAFT 且无绑定。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    saved = service.save(
        make_manifest(
            tenant,
            key="verify-sec-missing",
            deps=(make_dependency("verify-sec-absent", "7.7.7"),),
        )
    )
    with pytest.raises(ReleaseError) as exc:
        service.validate(saved.manifest_id)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert "缺失" in exc.value.message
    assert "verify-sec-absent" in exc.value.message
    assert "7.7.7" in exc.value.message
    assert service.get(saved.manifest_id).state == ReleaseState.DRAFT
    assert service.get(saved.manifest_id).row_version == 1
    assert service.get_active_binding(tenant, "workflow", "verify-sec-missing") is None


def test_m04_edge_cycle_dependency_refused() -> None:
    """M04-EDGE：循环依赖拒发（三节点环），失败后不写入闭包或绑定。

    独立断言 VERSION_CONFLICT 与“循环”诊断；环中节点均保持 DRAFT。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    first = service.save(
        make_manifest(
            tenant, kind="model", key="verify-sec-cycle-a",
            deps=(make_dependency("verify-sec-cycle-b"),),
        )
    )
    second = service.save(
        make_manifest(
            tenant, kind="model", key="verify-sec-cycle-b",
            deps=(make_dependency("verify-sec-cycle-c"),),
        )
    )
    third = service.save(
        make_manifest(
            tenant, kind="model", key="verify-sec-cycle-c",
            deps=(make_dependency("verify-sec-cycle-a"),),
        )
    )
    with pytest.raises(ReleaseError) as exc:
        service.validate(first.manifest_id)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert "循环" in exc.value.message
    for manifest in (first, second, third):
        current = service.get(manifest.manifest_id)
        assert current.state == ReleaseState.DRAFT
        assert current.pinned_closure == ()
        assert current.closure_digest == ""


def test_m04_edge_incompatible_dependency_refused() -> None:
    """M04-EDGE：主版本/schema/能力任一不兼容都拒发，分别独立断言。

    每个维度单独捕获异常并断言 VERSION_CONFLICT 与诊断关键字；发布绑定不变。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    service.register_config_schema(tenant, make_open_schema("a16-sec-llm", "3"))
    _published(
        service,
        tenant,
        kind="model",
        key="verify-sec-llm",
        version="3.2.0",
        schema_ref="a16-sec-llm@3",
        capabilities=("chat",),
    )
    dimensions = (
        ("major", make_dependency("verify-sec-llm", "3.2.0", compatible_major=2), "主版本"),
        (
            "schema",
            make_dependency("verify-sec-llm", "3.2.0", required_schema="a16-sec-llm@2"),
            "schema",
        ),
        (
            "capability",
            make_dependency(
                "verify-sec-llm", "3.2.0", required_capabilities=("embedding",)
            ),
            "能力",
        ),
    )
    for label, dependency, token in dimensions:
        parent = service.save(
            make_manifest(
                tenant, key=f"verify-sec-incompat-{label}", deps=(dependency,)
            )
        )
        with pytest.raises(ReleaseError) as exc:
            service.validate(parent.manifest_id)
        assert exc.value.code == ErrorCode.VERSION_CONFLICT, label
        assert token in exc.value.message, label
        assert service.get(parent.manifest_id).state == ReleaseState.DRAFT
        assert (
            service.get_active_binding(tenant, "workflow", f"verify-sec-incompat-{label}")
            is None
        )


def test_m04_edge_revoked_dependency_refused_at_validate_publish_and_resolve() -> None:
    """M04-EDGE：已撤销依赖在验证/发布/实时解析（含固定运行）均拒发。

    三个时点各自独立断言 REVOKED；深层依赖撤销对已发布父清单同样生效。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))

    # 时点 1：验证前依赖已撤销。
    revoked_before = _published(
        service, tenant, kind="model", key="verify-sec-dep1"
    )
    parent1 = service.save(
        make_manifest(
            tenant, key="verify-sec-parent1",
            deps=(make_dependency("verify-sec-dep1"),),
        )
    )
    service.revoke(revoked_before.manifest_id)
    with pytest.raises(ReleaseError) as exc_val:
        service.validate(parent1.manifest_id)
    assert exc_val.value.code == ErrorCode.REVOKED
    assert "撤销" in exc_val.value.message
    assert service.get(parent1.manifest_id).state == ReleaseState.DRAFT

    # 时点 2：审批后、发布前依赖被撤销。
    revoked_after_approval = _published(
        service, tenant, kind="model", key="verify-sec-dep2"
    )
    parent2 = service.save(
        make_manifest(
            tenant, key="verify-sec-parent2",
            deps=(make_dependency("verify-sec-dep2"),),
        )
    )
    validated2 = service.validate(parent2.manifest_id)
    approved2 = service.approve(
        validated2.manifest_id, VERIFY_APPROVER, None, VERIFY_NOW
    )
    service.revoke(revoked_after_approval.manifest_id)
    with pytest.raises(ReleaseError) as exc_pub:
        service.publish(approved2.manifest_id, now=VERIFY_NOW)
    assert exc_pub.value.code == ErrorCode.REVOKED
    assert (
        service.get_active_binding(tenant, "workflow", "verify-sec-parent2") is None
    )

    # 时点 3：已发布父清单的依赖被撤销 → 实时解析/在途固定/Agent 解析都拒绝。
    deep = _published(service, tenant, kind="model", key="verify-sec-deep")
    mid = _published(
        service,
        tenant,
        kind="model",
        key="verify-sec-mid",
        deps=(make_dependency("verify-sec-deep"),),
    )
    parent3 = _published(
        service,
        tenant,
        key="verify-sec-parent3",
        deps=(make_dependency("verify-sec-mid"),),
    )
    agent = "verify-sec-dep-agent"
    service.opt_in_agent(
        tenant, agent, "workflow", "verify-sec-parent3", parent3.manifest_id,
        now=VERIFY_NOW,
    )
    run_id = uuid4()
    assert (
        service.pin_for_run(
            tenant, run_id, agent, "workflow", "verify-sec-parent3", now=VERIFY_NOW
        ).manifest_id
        == parent3.manifest_id
    )
    assert (
        service.resolve_active(tenant, "workflow", "verify-sec-parent3").manifest_id
        == parent3.manifest_id
    )
    service.revoke(deep.manifest_id)
    with pytest.raises(ReleaseError) as exc_active:
        service.resolve_active(tenant, "workflow", "verify-sec-parent3")
    assert exc_active.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_agent:
        service.resolve_for_agent(tenant, agent, "workflow", "verify-sec-parent3")
    assert exc_agent.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_pin:
        service.resolve_for_run(tenant, run_id, "workflow", "verify-sec-parent3")
    assert exc_pin.value.code == ErrorCode.REVOKED
    assert service.get(parent3.manifest_id).state == ReleaseState.PUBLISHED
    _ = mid


def test_m04_edge_expired_approval_and_digest_drift_refused() -> None:
    """M04-EDGE：过期审批（含等时边界）与审批后 digest 漂移拒绝发布。

    独立断言 APPROVAL_REQUIRED、诊断关键字、失败后清单仍 APPROVED 且无绑定；
    同时确认未经验证不能审批/发布。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    draft = service.save(make_manifest(tenant, key="verify-sec-unvalidated"))
    with pytest.raises(ReleaseError) as exc_approve:
        service.approve(draft.manifest_id, VERIFY_APPROVER, None, VERIFY_NOW)
    assert exc_approve.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_publish:
        service.publish(draft.manifest_id, now=VERIFY_NOW)
    assert exc_publish.value.code == ErrorCode.APPROVAL_REQUIRED

    def _approved(key: str, expires_at):
        """为指定键构建一份已审批清单（有效期由调用方指定）。"""
        saved = service.save(make_manifest(tenant, key=key))
        validated = service.validate(saved.manifest_id)
        return service.approve(
            validated.manifest_id, VERIFY_APPROVER, expires_at, VERIFY_NOW
        )

    past = _approved("verify-sec-expired-past", VERIFY_NOW - timedelta(minutes=1))
    with pytest.raises(ReleaseError) as exc_past:
        service.publish(past.manifest_id, now=VERIFY_NOW)
    assert exc_past.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc_past.value.message
    assert service.get(past.manifest_id).state == ReleaseState.APPROVED
    assert service.get_active_binding(tenant, "workflow", "verify-sec-expired-past") is None

    boundary = _approved("verify-sec-expired-boundary", VERIFY_NOW)
    with pytest.raises(ReleaseError) as exc_boundary:
        service.publish(boundary.manifest_id, now=VERIFY_NOW)
    assert exc_boundary.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc_boundary.value.message

    drift = _approved("verify-sec-drift", None)
    service._manifests[drift.manifest_id] = drift.model_copy(
        update={"config": {"tampered": "after-approval"}}
    )
    with pytest.raises(ReleaseError) as exc_drift:
        service.publish(drift.manifest_id, now=VERIFY_NOW)
    assert exc_drift.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "不一致" in exc_drift.value.message
    assert service.get_active_binding(tenant, "workflow", "verify-sec-drift") is None


def test_m04_edge_inflight_old_version_does_not_drift() -> None:
    """M04-EDGE：在途固定旧版本不随共享升级、灰度扩量或改绑漂移。

    pin 首次固定 v1 后，发布 v2 并完成 100% 灰度到 v2，旧 run 仍解析 v1；
    重复 pin 幂等返回首次版本；新 run 取当前 v2。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    key = "verify-sec-inflight"
    agent = "verify-sec-inflight-agent"
    v1 = _published(service, tenant, key=key, version="1.0.0")
    service.opt_in_agent(
        tenant, agent, "workflow", key, v1.manifest_id, now=VERIFY_NOW
    )
    run_old = uuid4()
    run_new = uuid4()
    assert (
        service.pin_for_run(
            tenant, run_old, agent, "workflow", key, now=VERIFY_NOW
        ).manifest_id
        == v1.manifest_id
    )
    v2 = _published(service, tenant, key=key, version="2.0.0")
    assert (
        service.resolve_for_run(tenant, run_old, "workflow", key).manifest_id
        == v1.manifest_id
    )
    rollout = service.start_rollout(
        v2.manifest_id,
        agent,
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:a16-sec-v1",
        rollback_condition="regression>0.01",
        now=VERIFY_NOW,
    )
    service.complete_rollout(
        rollout.rollout_id, now=VERIFY_NOW + timedelta(seconds=61)
    )
    assert (
        service.resolve_for_agent(tenant, agent, "workflow", key).manifest_id
        == v2.manifest_id
    )
    assert (
        service.resolve_for_run(tenant, run_old, "workflow", key).manifest_id
        == v1.manifest_id
    )
    repinned = service.pin_for_run(
        tenant,
        run_old,
        agent,
        "workflow",
        key,
        traffic_key="changed-after-completion",
        now=VERIFY_NOW + timedelta(hours=1),
    )
    assert repinned.manifest_id == v1.manifest_id
    assert (
        service.pin_for_run(
            tenant, run_new, agent, "workflow", key, now=VERIFY_NOW
        ).manifest_id
        == v2.manifest_id
    )


def test_m04_edge_shared_upgrade_does_not_affect_unsubscribed_agents() -> None:
    """M04-EDGE：共享升级只改租户默认，不自动影响未 opt-in/未订阅 Agent。

    独立断言 v2 发布后：已绑定 v1 的 agent-a/agent-b 仍 v1；从未订阅的
    agent-c 解析报 VERSION_CONFLICT；影响分析给出的逐 Agent 结论互不覆盖。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    key = "verify-sec-shared"
    v1 = _published(service, tenant, key=key, version="1.0.0")
    service.opt_in_agent(
        tenant, "agent-a", "workflow", key, v1.manifest_id, now=VERIFY_NOW
    )
    service.opt_in_agent(
        tenant, "agent-b", "workflow", key, v1.manifest_id, now=VERIFY_NOW
    )
    v2 = _published(service, tenant, key=key, version="2.0.0")
    assert service.resolve_active(tenant, "workflow", key).manifest_id == v2.manifest_id
    for agent in ("agent-a", "agent-b"):
        assert (
            service.resolve_for_agent(tenant, agent, "workflow", key).manifest_id
            == v1.manifest_id
        )
    with pytest.raises(ReleaseError) as exc_unsub:
        service.resolve_for_agent(tenant, "agent-c", "workflow", key)
    assert exc_unsub.value.code == ErrorCode.VERSION_CONFLICT
    report = service.analyze_impact(tenant, v2.manifest_id)
    statuses = {impact.agent_key: impact.status for impact in report.agents}
    assert statuses == {
        "agent-a": "unchanged_requires_opt_in",
        "agent-b": "unchanged_requires_opt_in",
    }
    unsub = service.analyze_impact_for_agent(
        tenant, "agent-c", "workflow", key, v2.manifest_id
    )
    assert unsub.status == "unsubscribed_no_effect"
    service.opt_in_agent(
        tenant, "agent-a", "workflow", key, v2.manifest_id, now=VERIFY_NOW
    )
    assert (
        service.resolve_for_agent(tenant, "agent-a", "workflow", key).manifest_id
        == v2.manifest_id
    )
    assert (
        service.resolve_for_agent(tenant, "agent-b", "workflow", key).manifest_id
        == v1.manifest_id
    )


# ----------------------------------------------------------------------
# TC-018-SECURITY-2：同一组安全边界独立验证
# ----------------------------------------------------------------------
def test_tc018_security_2_stale_cas_fence_never_overwrites_binding() -> None:
    """TC-018-SECURITY-2：陈旧 row_version 的发布/回滚被 STALE_FENCE 拒绝。

    独立断言失败前后绑定清单/摘要/行版本不变；只有携带当前 fence 才切换，
    且切换结果只指向唯一目标。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    key = "verify-sec-cas"
    v1 = _published(service, tenant, key=key, version="1.0.0")
    binding = service.get_active_binding(tenant, "workflow", key)
    assert binding is not None
    assert binding.row_version == 1
    assert binding.manifest_id == v1.manifest_id

    saved = service.save(make_manifest(tenant, key=key, version="2.0.0"))
    validated = service.validate(saved.manifest_id)
    approved = service.approve(validated.manifest_id, VERIFY_APPROVER, None, VERIFY_NOW)
    for stale in (0, 7):
        with pytest.raises(ReleaseError) as exc:
            service.publish(approved.manifest_id, expected_row_version=stale, now=VERIFY_NOW)
        assert exc.value.code == ErrorCode.STALE_FENCE
        current = service.get_active_binding(tenant, "workflow", key)
        assert current is not None
        assert current.row_version == 1
        assert current.manifest_id == v1.manifest_id
        assert current.manifest_digest == v1.content_digest
        assert service.get(approved.manifest_id).state == ReleaseState.APPROVED

    second = service.publish(
        approved.manifest_id, expected_row_version=1, now=VERIFY_NOW
    )
    assert second.row_version == 2
    assert second.manifest_id == approved.manifest_id
    with pytest.raises(ReleaseError) as exc_rollback:
        service.rollback(
            tenant, "workflow", key, "1.0.0", expected_row_version=1, now=VERIFY_NOW
        )
    assert exc_rollback.value.code == ErrorCode.STALE_FENCE
    current = service.get_active_binding(tenant, "workflow", key)
    assert current is not None
    assert current.row_version == 2
    assert current.manifest_id == approved.manifest_id


def test_tc018_security_2_revoked_version_cannot_be_reused_or_resurrected() -> None:
    """TC-018-SECURITY-2：撤销版本不可登记复用、恢复、回滚或重新订阅。

    独立断言 save/resume/rollback/rollback_agent/opt_in_agent 的错误码与
    撤销状态不变；合法回滚到仍有效的旧版本不复活被撤销版本。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    key = "verify-sec-revoked"
    agent = "verify-sec-revoked-agent"
    v1 = _published(service, tenant, key=key, version="1.0.0")
    v2 = _published(service, tenant, key=key, version="2.0.0")
    service.opt_in_agent(
        tenant, agent, "workflow", key, v1.manifest_id, now=VERIFY_NOW
    )
    revoked = service.revoke(v2.manifest_id)
    assert revoked.state == ReleaseState.REVOKED
    with pytest.raises(ReleaseError) as exc_save:
        service.save(make_manifest(tenant, key=key, version="2.0.0"))
    assert exc_save.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_resume:
        service.resume(v2.manifest_id)
    assert exc_resume.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_rollback:
        service.rollback(tenant, "workflow", key, "2.0.0")
    assert exc_rollback.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_optin:
        service.opt_in_agent(
            tenant, agent, "workflow", key, v2.manifest_id, now=VERIFY_NOW
        )
    assert exc_optin.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_rollback_agent:
        service.rollback_agent(tenant, agent, "workflow", key, "2.0.0")
    assert exc_rollback_agent.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_active:
        service.resolve_active(tenant, "workflow", key)
    assert exc_active.value.code == ErrorCode.REVOKED
    legal = service.rollback(tenant, "workflow", key, "1.0.0", now=VERIFY_NOW)
    assert legal.manifest_id == v1.manifest_id
    assert service.get(v2.manifest_id).state == ReleaseState.REVOKED


def test_tc018_security_2_real_m01_acl_biopsy_overrides_pinned_release() -> None:
    """TC-018-SECURITY-2：注入真实 M01 AclEvaluator；撤权后固定版本立即拒绝。

    使用 engineer/WRITE 动作与 subject 绑定条目（独立于 A13 的 operator
    样例）；策略版本 1→2 后 resolve_for_run/for_agent/active 均 ACL_DENIED，
    而清单仍为 PUBLISHED。恢复策略版本后重新允许。
    """
    tenant = make_tenant()
    principal = Principal(
        principal_id=uuid4(),
        tenant_id=tenant,
        roles=("engineer",),
        policy_revision=1,
        expires_at=VERIFY_NOW + timedelta(hours=3),
    )
    evaluator = AclEvaluator()
    state = {"policy_revision": 1}

    def probe(tenant_id, resource_kind, resource_key, manifest) -> bool:
        """真实 M01 ACL 活检端口：按当前策略版本求交 engineer/WRITE。"""
        acl = ResourceAcl(
            entries=[
                AclEntry(
                    tenant_id=tenant,
                    resource_id=manifest.manifest_id,
                    subject_id=principal.principal_id,
                    actions=frozenset({Action.WRITE}),
                    required_object_version="1.0.0",
                )
            ],
            object_version=manifest.version,
            policy_revision=int(state["policy_revision"]),
        )
        decision = evaluator.evaluate(
            principal,
            Scope(tenant_id=tenant_id, resource_id=manifest.manifest_id),
            Action.WRITE,
            acl,
            object_version=manifest.version,
            now=VERIFY_NOW,
        )
        return bool(decision.allowed)

    service = ReleaseService(authorization_probe=probe, clock=FrozenClock(VERIFY_NOW))
    key = "verify-sec-acl"
    v1 = _published(service, tenant, key=key, version="1.0.0")
    agent = "verify-sec-acl-agent"
    service.opt_in_agent(
        tenant, agent, "workflow", key, v1.manifest_id, now=VERIFY_NOW
    )
    run_id = uuid4()
    assert (
        service.pin_for_run(tenant, run_id, agent, "workflow", key, now=VERIFY_NOW).manifest_id
        == v1.manifest_id
    )
    assert service.resolve_for_run(tenant, run_id, "workflow", key).manifest_id == v1.manifest_id

    state["policy_revision"] = 2
    for call in (
        lambda: service.resolve_for_run(tenant, run_id, "workflow", key),
        lambda: service.resolve_for_agent(tenant, agent, "workflow", key),
        lambda: service.resolve_active(tenant, "workflow", key),
    ):
        with pytest.raises(DomainError) as exc:
            call()
        assert exc.value.code == ErrorCode.ACL_DENIED
    assert service.get(v1.manifest_id).state == ReleaseState.PUBLISHED

    state["policy_revision"] = 1
    assert service.resolve_for_run(tenant, run_id, "workflow", key).manifest_id == v1.manifest_id


def test_tc018_security_2_permission_probe_false_and_exception_fail_closed() -> None:
    """TC-018-SECURITY-2：活检返回 False 或抛一般异常时 fail-closed。

    独立断言所有解析入口（含固定运行）ACL_DENIED；DomainError 原样传播；
    拒绝不改变清单状态；探针每次解析都被调用。
    """
    tenant = make_tenant()
    gate = {"allow": True, "raise": False, "calls": 0}

    def probe(tenant_id, resource_kind, resource_key, manifest) -> bool:
        """可切换的离线权限活检探针：支持拒绝与一般异常注入。"""
        gate["calls"] += 1
        if gate["raise"]:
            raise TimeoutError("probe timeout")
        return bool(gate["allow"])

    service = ReleaseService(authorization_probe=probe, clock=FrozenClock(VERIFY_NOW))
    key = "verify-sec-probe"
    v1 = _published(service, tenant, key=key)
    agent = "verify-sec-probe-agent"
    service.opt_in_agent(
        tenant, agent, "workflow", key, v1.manifest_id, now=VERIFY_NOW
    )
    run_id = uuid4()
    service.pin_for_run(tenant, run_id, agent, "workflow", key, now=VERIFY_NOW)
    before = gate["calls"]
    assert service.resolve_for_run(tenant, run_id, "workflow", key).manifest_id == v1.manifest_id
    assert gate["calls"] == before + 1

    gate["allow"] = False
    for call in (
        lambda: service.resolve_for_run(tenant, run_id, "workflow", key),
        lambda: service.resolve_for_agent(tenant, agent, "workflow", key),
        lambda: service.resolve_active(tenant, "workflow", key),
    ):
        with pytest.raises(ReleaseError) as exc:
            call()
        assert exc.value.code == ErrorCode.ACL_DENIED
    assert service.get(v1.manifest_id).state == ReleaseState.PUBLISHED

    gate["raise"] = True
    with pytest.raises(ReleaseError) as exc_timeout:
        service.resolve_for_run(tenant, run_id, "workflow", key)
    assert exc_timeout.value.code == ErrorCode.ACL_DENIED
    assert exc_timeout.value.retryable is False


def test_tc018_security_2_local_overrides_cannot_override_platform_rules() -> None:
    """TC-018-SECURITY-2：局部配置不得覆盖权限/版本/分级/预算/审计/外部 API 规则。

    对每个受保护字段逐一断言 ACL_DENIED（不短路）；白名单外字段同样拒绝；
    受保护字段进入 schema 字段/白名单在注册时也被拒绝；普通白名单字段正向通过。
    R1 之下的 schema 字段名只允许小写 snake_case，受保护语义仍按 override 与
    注册两条路径分别断言。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    protected_fields = (
        "permissions",
        "permission",
        "acl",
        "security",
        "version",
        "version_policy",
        "release_policy",
        "schema_version",
        "schema_ref",
        "policy_revision",
        "data_classification",
        "data_level",
        "classification",
        "budget",
        "quota",
        "audit",
        "audit_policy",
        "external_api",
        "external_api_rules",
        "egress",
        "egress_policy",
        "approval",
        "approval_policy",
        "review_policy",
    )
    schema = ConfigSchema(
        schema_id="a16-verify-sec-config",
        version="1",
        fields={
            "safe_setting": ConfigFieldSpec(type="string"),
            "display_name": ConfigFieldSpec(type="string"),
        },
        overridable_fields=("safe_setting",),
    )
    service.register_config_schema(tenant, schema)
    assert service.validate_local_overrides(
        tenant, schema.schema_id, schema.version, {"safe_setting": "value"}
    ) == {"safe_setting": "value"}
    for name in protected_fields:
        with pytest.raises(ReleaseError) as exc:
            service.validate_local_overrides(
                tenant, schema.schema_id, schema.version, {name: "override"}
            )
        assert exc.value.code == ErrorCode.ACL_DENIED, name
        assert exc.value.retryable is False
    for name in ("system.any_flag", "platform.any_flag", "_private_flag"):
        with pytest.raises(ReleaseError) as exc_ns:
            service.validate_local_overrides(
                tenant, schema.schema_id, schema.version, {name: "override"}
            )
        assert exc_ns.value.code == ErrorCode.ACL_DENIED, name
    with pytest.raises(ReleaseError) as exc_undeclared:
        service.validate_local_overrides(
            tenant, schema.schema_id, schema.version, {"undeclared_setting": "x"}
        )
    assert exc_undeclared.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(ReleaseError) as exc_declared_not_whitelisted:
        service.validate_local_overrides(
            tenant, schema.schema_id, schema.version, {"display_name": "x"}
        )
    assert exc_declared_not_whitelisted.value.code == ErrorCode.ACL_DENIED

    for name in ("budget", "permissions", "data_classification", "audit",
                 "external_api", "version", "acl", "quota"):
        bad_schema = ConfigSchema(
            schema_id="a16-verify-sec-bad",
            version=name,
            fields={name: ConfigFieldSpec(type="string")},
            overridable_fields=(name,),
        )
        with pytest.raises(ReleaseError) as exc_reg:
            service.register_config_schema(tenant, bad_schema)
        assert exc_reg.value.code == ErrorCode.ACL_DENIED, name


def test_tc018_security_2_errors_do_not_echo_config_values_or_secrets() -> None:
    """TC-018-SECURITY-2：校验错误的 message/details/problem 不回显原始取值。

    以 secret 哨兵与非法取值分别触发 schema 校验与局部覆盖错误，独立断言
    错误包含字段名/错误码但不包含哨兵原文，并可经 correlation_id 关联。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    schema = ConfigSchema(
        schema_id="a16-verify-sec-redact",
        version="1",
        fields={
            "name": ConfigFieldSpec(
                type="string", required=True, pattern=r"[a-z]{1,8}"
            ),
            "count": ConfigFieldSpec(type="integer", required=True, minimum=1),
        },
        overridable_fields=("name",),
    )
    service.register_config_schema(tenant, schema)
    sentinel = "VERIFY-RAW-SECRET-SENTINEL-9f6b1c"
    revision = ConfigRevision(
        tenant_id=tenant,
        config_key="verify-sec-redact",
        revision=1,
        config={"name": sentinel, "count": "not-a-number"},
    )
    saved = service.save_config_revision(revision)
    with pytest.raises(ReleaseError) as exc:
        service.validate_config_revision(
            saved.revision_id, schema.schema_id, schema.version, correlation_id="a16-redact-1"
        )
    error = exc.value
    assert error.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert error.correlation_id == "a16-redact-1"
    blob = repr(error.to_problem()) + " " + error.message
    assert sentinel not in blob
    assert "not-a-number" not in blob
    assert "name" in blob
    assert "count" in blob
    assert service.get_config_revision(saved.revision_id).state == ReleaseState.DRAFT

    with pytest.raises(ReleaseError) as exc_override:
        service.validate_local_overrides(
            tenant, schema.schema_id, schema.version, {"name": sentinel}
        )
    assert sentinel not in repr(exc_override.value.to_problem())
    assert exc_override.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_tc018_security_2_revoked_config_revision_realtime_and_cas() -> None:
    """TC-018-SECURITY-2：配置 revision 撤销实时生效、不可恢复，配置绑定 CAS 生效。

    独立断言 suspend→resolve 拒绝、resume 恢复、revoke 后 resolve REVOKED、
    resume/rollback/重复登记拒绝；陈旧 expected_row_version 不覆盖绑定。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    schema = service.register_config_schema(tenant, make_schema())
    saved = service.save_config_revision(make_config_revision(tenant))
    validated = service.validate_config_revision(
        saved.revision_id, schema.schema_id, schema.version
    )
    approved = service.approve_config_revision(
        validated.revision_id, VERIFY_APPROVER, None, VERIFY_NOW
    )
    first = service.publish_config_revision(approved.revision_id, now=VERIFY_NOW)
    assert first.row_version == 1
    assert service.resolve_config(tenant, "verify-config").state == ReleaseState.PUBLISHED

    service.suspend_config_revision(saved.revision_id)
    with pytest.raises(ReleaseError) as exc_suspended:
        service.resolve_config(tenant, "verify-config")
    assert exc_suspended.value.code == ErrorCode.VERSION_CONFLICT
    service.resume_config_revision(saved.revision_id)
    assert service.resolve_config(tenant, "verify-config").state == ReleaseState.PUBLISHED

    service.revoke_config_revision(saved.revision_id)
    with pytest.raises(ReleaseError) as exc_revoked:
        service.resolve_config(tenant, "verify-config")
    assert exc_revoked.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_resume:
        service.resume_config_revision(saved.revision_id)
    assert exc_resume.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_rollback:
        service.rollback_config(tenant, "verify-config", 1)
    assert exc_rollback.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_reuse:
        service.save_config_revision(make_config_revision(tenant))
    assert exc_reuse.value.code == ErrorCode.VERSION_CONFLICT

    other = make_tenant()
    service.register_config_schema(other, make_schema())
    r1 = service.save_config_revision(
        make_config_revision(other, config_key="verify-sec-cas-config", revision=1)
    )
    v1 = service.validate_config_revision(r1.revision_id, schema.schema_id, schema.version)
    a1 = service.approve_config_revision(v1.revision_id, VERIFY_APPROVER, None, VERIFY_NOW)
    service.publish_config_revision(a1.revision_id, now=VERIFY_NOW)
    r2 = service.save_config_revision(
        make_config_revision(other, config_key="verify-sec-cas-config", revision=2)
    )
    v2 = service.validate_config_revision(r2.revision_id, schema.schema_id, schema.version)
    a2 = service.approve_config_revision(v2.revision_id, VERIFY_APPROVER, None, VERIFY_NOW)
    with pytest.raises(ReleaseError) as exc_cas:
        service.publish_config_revision(
            a2.revision_id, expected_row_version=0, now=VERIFY_NOW
        )
    assert exc_cas.value.code == ErrorCode.STALE_FENCE
    assert service.resolve_config(other, "verify-sec-cas-config").revision_id == r1.revision_id
    published2 = service.publish_config_revision(
        a2.revision_id, expected_row_version=1, now=VERIFY_NOW
    )
    assert published2.row_version == 2
    assert published2.revision_id == r2.revision_id
