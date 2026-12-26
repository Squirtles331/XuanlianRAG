"""WP-018 安全轨测试：M04-EDGE（发布边界、停用与权限活检）。

逐项执行反例并独立断言（禁止用一个子断言覆盖其他分支）：
- 缺失/循环/不兼容/撤销依赖拒发；
- 过期审批拒绝、审批后内容漂移拒绝；
- 在途旧版本不漂移；共享升级不自动影响未订阅 Agent；
- 撤销/暂停/依赖撤销实时生效，固定版本不恢复权限；撤销版本不可复用；
- 真实 M01 AclEvaluator 实时权限活检优先于固定版本（撤权后立即 ACL_DENIED）；
- 权限/版本/数据分级/预算/审计/外部 API 规则不可通过局部配置覆盖；
- 错误 message/details 不回显配置原文或 secret 哨兵。
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases import (
    ConfigFieldSpec,
    ConfigRevision,
    ConfigSchema,
    ManifestDependency,
    ReleaseError,
    ReleaseManifest,
    ReleaseService,
    ReleaseState,
    RolloutState,
)
from industrial_ai.platform.security import (
    AclEntry,
    AclEvaluator,
    Action,
    Principal,
    ResourceAcl,
    Scope,
)

pytestmark = pytest.mark.security

TENANT = UUID("40000000-0000-0000-0000-000000000018")
APPROVER = uuid4()
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
KIND = "workflow"
KEY = "main"
RAW_SENTINEL = "CONFIDENTIAL-RAW-VALUE-018"


def _dep(key: str, version: str = "1.0.0", **extra) -> ManifestDependency:
    """构造 model 资源的精确版本依赖（可追加兼容性约束）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ManifestDependency(
        resource_kind="model", resource_key=key, required_version=version, **extra
    )


def _manifest(
    version: str = "1.0.0",
    key: str = KEY,
    kind: str = KIND,
    deps: tuple[ManifestDependency, ...] = (),
    config: dict | None = None,
    **extra,
) -> ReleaseManifest:
    """构造发布清单（默认 workflow/main，可指定依赖与能力）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ReleaseManifest(
        tenant_id=TENANT,
        resource_kind=kind,
        resource_key=key,
        version=version,
        config=config if config is not None else {"nodes": ["n01"]},
        dependencies=deps,
        **extra,
    )


def _publish(service: ReleaseService, manifest: ReleaseManifest):
    """保存→验证→审批→发布并返回 PUBLISHED 清单。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    saved = service.save(manifest)
    validated = service.validate(saved.manifest_id)
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    service.publish(approved.manifest_id, now=NOW)
    return service.get(approved.manifest_id)


def _published_pair():
    """返回已发布 v1 且 agent-a 显式订阅 v1、并已发布 v2 的服务。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    v1 = _publish(service, _manifest("1.0.0"))
    service.opt_in_agent(TENANT, "agent-a", KIND, KEY, v1.manifest_id, now=NOW)
    v2 = _publish(service, _manifest("2.0.0"))
    return service, v1, v2


# ----------------------------------------------------------------------
# 依赖反例
# ----------------------------------------------------------------------
def test_missing_dependency_refused() -> None:
    """NEG：缺失的直接依赖拒绝验证并给出“缺失”诊断。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    saved = service.save(_manifest(deps=(_dep("llm"),)))
    with pytest.raises(ReleaseError) as exc:
        service.validate(saved.manifest_id)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert "缺失" in exc.value.message


def test_circular_dependency_refused() -> None:
    """NEG：依赖循环（A→B→A）拒绝并给出“循环”诊断。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    a = service.save(_manifest(kind="model", key="a", deps=(_dep("b"),)))
    service.save(_manifest(kind="model", key="b", deps=(_dep("a"),)))
    with pytest.raises(ReleaseError) as exc:
        service.validate(a.manifest_id)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert "循环" in exc.value.message


def test_incompatible_major_dependency_refused() -> None:
    """NEG：已发布依赖主版本不兼容（compatible_major）拒绝验证。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    _publish(service, _manifest(kind="model", key="llm", version="2.1.0"))
    parent = service.save(_manifest(deps=(_dep("llm", "2.1.0", compatible_major=1),)))
    with pytest.raises(ReleaseError) as exc:
        service.validate(parent.manifest_id)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert "主版本" in exc.value.message


def test_revoked_dependency_refused() -> None:
    """NEG：已撤销依赖拒绝（验证/发布前重解析），错误码 REVOKED。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    dep = _publish(service, _manifest(kind="model", key="llm", version="1.0.0"))
    parent = service.save(_manifest(deps=(_dep("llm"),)))
    service.revoke(dep.manifest_id)
    with pytest.raises(ReleaseError) as exc:
        service.validate(parent.manifest_id)
    assert exc.value.code == ErrorCode.REVOKED
    assert "撤销" in exc.value.message

    dep2 = _publish(service, _manifest(kind="model", key="llm2", version="1.0.0"))
    parent2 = service.save(_manifest(key="main2", deps=(_dep("llm2"),)))
    validated = service.validate(parent2.manifest_id)
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    service.revoke(dep2.manifest_id)
    with pytest.raises(ReleaseError) as exc2:
        service.publish(approved.manifest_id, now=NOW)
    assert exc2.value.code == ErrorCode.REVOKED


def test_expired_approval_and_digest_drift_refused() -> None:
    """NEG：过期审批拒绝；审批后内容漂移使审批 digest 失效。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    saved = service.save(_manifest())
    validated = service.validate(saved.manifest_id)
    expired = service.approve(validated.manifest_id, APPROVER, NOW - timedelta(seconds=1), NOW)
    with pytest.raises(ReleaseError) as exc:
        service.publish(expired.manifest_id, now=NOW)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc.value.message

    v2 = _publish(service, _manifest("2.0.0"))
    approved = service.approve(
        service.validate(service.save(_manifest("3.0.0")).manifest_id).manifest_id,
        APPROVER,
        None,
        NOW,
    )
    service._manifests[approved.manifest_id] = approved.model_copy(
        update={"config": {"nodes": ["TAMPERED"]}}
    )
    with pytest.raises(ReleaseError) as exc2:
        service.publish(approved.manifest_id, now=NOW)
    assert exc2.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "不一致" in exc2.value.message
    _ = v2


# ----------------------------------------------------------------------
# 在途不漂移 / 共享升级 / 停用实时
# ----------------------------------------------------------------------
def test_inflight_pinned_old_version_does_not_drift() -> None:
    """POS：在途运行固定 v1，灰度扩量完成后再解析仍是 v1 而非 v2。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service, v1, v2 = _published_pair()
    run_old = uuid4()
    pinned = service.pin_for_run(TENANT, run_old, "agent-a", KIND, KEY, now=NOW)
    assert pinned.manifest_id == v1.manifest_id
    rollout = service.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=100,
        observation_seconds=30,
        baseline_ref="eval:v1",
        rollback_condition="regress>0",
        now=NOW,
    )
    assert (
        service.resolve_for_agent(
            TENANT, "agent-a", KIND, KEY, traffic_key="any", now=NOW
        ).manifest_id
        == v2.manifest_id
    )
    binding = service.complete_rollout(rollout.rollout_id, now=NOW + timedelta(seconds=31))
    assert binding.manifest_id == v2.manifest_id
    resolved = service.resolve_for_run(TENANT, run_old, KIND, KEY)
    assert resolved.manifest_id == v1.manifest_id
    assert resolved.content_digest == pinned.content_digest
    assert service.resolve_for_agent(TENANT, "agent-a", KIND, KEY).manifest_id == v2.manifest_id


def test_shared_upgrade_does_not_affect_unsubscribed_agents() -> None:
    """POS/NEG：共享默认升级到 v2 后，显式绑定 v1 的 Agent 仍 v1；未订阅拒绝。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service, v1, v2 = _published_pair()
    assert service.resolve_active(TENANT, KIND, KEY).manifest_id == v2.manifest_id
    assert service.resolve_for_agent(TENANT, "agent-a", KIND, KEY).manifest_id == v1.manifest_id
    with pytest.raises(ReleaseError) as exc:
        service.resolve_for_agent(TENANT, "agent-never-subscribed", KIND, KEY)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT


def test_revoke_suspend_realtime_blocks_active_agent_pinned_and_dependency() -> None:
    """SECURITY：撤销/暂停实时生效：租户默认、Agent 绑定、固定运行全部立即拒绝。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    # 1) 撤销 Agent 绑定的版本：Agent 解析与固定运行立即 REVOKED。
    service, v1, v2 = _published_pair()
    run_id = uuid4()
    service.pin_for_run(TENANT, run_id, "agent-a", KIND, KEY, now=NOW)
    service.revoke(v1.manifest_id)
    with pytest.raises(ReleaseError) as exc:
        service.resolve_for_agent(TENANT, "agent-a", KIND, KEY)
    assert exc.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc2:
        service.resolve_for_run(TENANT, run_id, KIND, KEY)
    assert exc2.value.code == ErrorCode.REVOKED
    # 2) 活跃默认版本暂停后不可用于新运行，恢复后才可用。
    service.suspend(v2.manifest_id)
    with pytest.raises(ReleaseError) as exc3:
        service.resolve_active(TENANT, KIND, KEY)
    assert exc3.value.code == ErrorCode.VERSION_CONFLICT
    assert "暂停" in exc3.value.message
    assert service.resume(v2.manifest_id).state == ReleaseState.PUBLISHED
    assert service.resolve_active(TENANT, KIND, KEY).manifest_id == v2.manifest_id
    service.revoke(v2.manifest_id)
    with pytest.raises(ReleaseError) as exc4:
        service.resolve_active(TENANT, KIND, KEY)
    assert exc4.value.code == ErrorCode.REVOKED

    # 3) 依赖闭包中的深层版本被撤销 → 活跃父版本立即 REVOKED。
    service2 = ReleaseService(clock=FrozenClock(NOW))
    provider = _publish(service2, _manifest(kind="model", key="provider", version="1.0.0"))
    embed = _publish(
        service2,
        _manifest(
            kind="model",
            key="embed",
            version="1.0.0",
            deps=(_dep("provider"),),
        ),
    )
    _ = embed
    _publish(service2, _manifest(deps=(_dep("embed"),)))
    assert service2.resolve_active(TENANT, KIND, KEY).version == "1.0.0"
    service2.revoke(provider.manifest_id)
    with pytest.raises(ReleaseError) as exc5:
        service2.resolve_active(TENANT, KIND, KEY)
    assert exc5.value.code == ErrorCode.REVOKED


def test_revoked_version_cannot_be_reused_resurrected_or_rolled_back() -> None:
    """SECURITY：已撤销版本不可重新登记、opt-in、回滚恢复或重新发布。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service, v1, _v2 = _published_pair()
    service.revoke(v1.manifest_id)
    with pytest.raises(ReleaseError) as exc:
        service.save(_manifest("1.0.0"))
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc2:
        service.opt_in_agent(TENANT, "agent-b", KIND, KEY, v1.manifest_id, now=NOW)
    assert exc2.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc3:
        service.rollback(TENANT, KIND, KEY, "1.0.0")
    assert exc3.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc4:
        service.rollback_agent(TENANT, "agent-b", KIND, KEY, "1.0.0")
    assert exc4.value.code == ErrorCode.VERSION_CONFLICT  # 未订阅优先
    service.opt_in_agent(TENANT, "agent-b", KIND, KEY, _v2.manifest_id, now=NOW)
    with pytest.raises(ReleaseError) as exc5:
        service.rollback_agent(TENANT, "agent-b", KIND, KEY, "1.0.0")
    assert exc5.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc6:
        service.resume(v1.manifest_id)
    assert exc6.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc7:
        service.publish(v1.manifest_id, now=NOW)
    assert exc7.value.code == ErrorCode.APPROVAL_REQUIRED


def test_real_m01_acl_biopsy_overrides_fixed_release() -> None:
    """SECURITY：注入真实 M01 AclEvaluator 活检；策略版本撤权后固定版本立即拒绝。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    principal = Principal(
        principal_id=uuid4(),
        tenant_id=TENANT,
        roles=("operator",),
        policy_revision=1,
        expires_at=NOW + timedelta(hours=4),
    )
    evaluator = AclEvaluator()
    state = {"policy_revision": 1, "entries": None}

    def make_acl(manifest: ReleaseManifest) -> ResourceAcl:
        if state["entries"] is None:
            state["entries"] = [
                AclEntry(
                    tenant_id=TENANT,
                    resource_id=manifest.manifest_id,
                    role="operator",
                    actions=frozenset({Action.EXECUTE, Action.READ}),
                )
            ]
        return ResourceAcl(
            entries=state["entries"],
            object_version=manifest.version,
            policy_revision=int(state["policy_revision"]),
        )

    def probe(tenant_id, resource_kind, resource_key, manifest) -> bool:
        decision = evaluator.evaluate(
            principal,
            Scope(tenant_id=tenant_id, resource_id=manifest.manifest_id),
            Action.EXECUTE,
            make_acl(manifest),
            object_version=manifest.version,
            now=NOW,
        )
        return bool(decision.allowed)

    service = ReleaseService(clock=FrozenClock(NOW), authorization_probe=probe)
    v1 = _publish(service, _manifest("1.0.0"))
    service.opt_in_agent(TENANT, "agent-a", KIND, KEY, v1.manifest_id, now=NOW)
    run_id = uuid4()
    assert (
        service.pin_for_run(TENANT, run_id, "agent-a", KIND, KEY, now=NOW).manifest_id
        == v1.manifest_id
    )
    assert service.resolve_for_run(TENANT, run_id, KIND, KEY).manifest_id == v1.manifest_id
    # 撤权：策略版本变更，旧 Principal 的权限立即失效。
    state["policy_revision"] = 2
    with pytest.raises(DomainError) as exc:
        service.resolve_for_run(TENANT, run_id, KIND, KEY)
    assert exc.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(DomainError) as exc2:
        service.resolve_for_agent(TENANT, "agent-a", KIND, KEY)
    assert exc2.value.code == ErrorCode.ACL_DENIED
    # 清单本身仍是 PUBLISHED——拒绝来自实时权限活检，而非版本状态。
    assert service.get(v1.manifest_id).state == ReleaseState.PUBLISHED


def test_local_overrides_cannot_override_platform_rules() -> None:
    """SECURITY：权限/版本/数据分级/预算/审计/外部 API 等字段一律不可局部覆盖。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    schema = ConfigSchema(
        schema_id="agent-config",
        version="1",
        fields={
            "name": ConfigFieldSpec(type="string"),
            "steps": ConfigFieldSpec(type="integer", minimum=1, maximum=9),
        },
        overridable_fields=("name", "steps"),
    )
    service.register_config_schema(TENANT, schema)
    assert service.validate_local_overrides(TENANT, "agent-config", "1", {"name": "alpha"}) == {
        "name": "alpha"
    }
    for field_name in (
        "budget",
        "security",
        "permissions",
        "data_classification",
        "audit",
        "external_api",
        "version",
        "budget_limit",
        "model_version",
        "permission_mode",
        "security_profile",
        "rate_limit",
        "approval_policy",
        "dataClassification",
        "dataLevel",
        "externalApi",
        "approvalPolicy",
        "systemConfig",
        "ｂｕｄｇｅｔ",
        "budget\u200b",
    ):
        overrides = {field_name: "anything"}
        with pytest.raises(ReleaseError) as exc:
            service.validate_local_overrides(TENANT, "agent-config", "1", overrides)
        assert exc.value.code == ErrorCode.ACL_DENIED, field_name
        assert exc.value.retryable is False
    with pytest.raises(ReleaseError) as exc2:
        service.validate_local_overrides(TENANT, "agent-config", "1", {"undeclared": 1})
    assert exc2.value.code == ErrorCode.ACL_DENIED

    # 即使 schema 作者试图把受保护语义字段写进 fields/白名单，注册时也被拒绝。
    for protected in (
        "budget",
        "security",
        "data_classification",
        "audit",
        "external_api",
        "budget_limit",
        "dataClassification",
        "ｂｕｄｇｅｔ",
        "budget\u200b",
        "custom.budget",
    ):
        bad = ConfigSchema(
            schema_id="bad",
            version="1",
            fields={protected: ConfigFieldSpec(type="string")},
            overridable_fields=(protected,),
        )
        with pytest.raises(ReleaseError) as exc3:
            service.register_config_schema(TENANT, bad)
        assert exc3.value.code == ErrorCode.ACL_DENIED
        assert exc3.value.retryable is False

    # 白名单 object 字段的嵌套键：受保护语义递归拒绝，未声明嵌套键也拒绝。
    nested_schema = ConfigSchema(
        schema_id="nested",
        version="1",
        fields={"settings": ConfigFieldSpec(type="object")},
        overridable_fields=("settings",),
    )
    service.register_config_schema(TENANT, nested_schema)
    for nested in (
        {"budget": 999},
        {"permissions": ["*"]},
        {"audit": False},
        {"security": "off"},
        {"data_classification": "secret"},
        {"version": "9.9.9"},
        {"externalApi": "http://attacker.invalid"},
        {"model_version": "99"},
        {"budget_limit": 999},
    ):
        with pytest.raises(ReleaseError) as exc4:
            service.validate_local_overrides(TENANT, "nested", "1", {"settings": nested})
        assert exc4.value.code == ErrorCode.ACL_DENIED, nested
    with pytest.raises(ReleaseError) as exc5:
        service.validate_local_overrides(TENANT, "nested", "1", {"settings": {"benign": "value"}})
    assert exc5.value.code == ErrorCode.ACL_DENIED
    base = {"settings": {"benign": "value"}}
    with pytest.raises(ReleaseError) as exc6:
        service.apply_local_overrides(TENANT, "nested", "1", base, {"settings": {"budget": 999999}})
    assert exc6.value.code == ErrorCode.ACL_DENIED
    # 基线配置本身也不得夹带受保护语义键。
    with pytest.raises(ReleaseError) as exc7:
        service.apply_local_overrides(
            TENANT, "nested", "1", {"settings": {"permissions": ["*"]}}, {}
        )
    assert exc7.value.code == ErrorCode.ACL_DENIED


def test_errors_do_not_echo_config_values_or_secrets() -> None:
    """SECURITY：校验错误 message/details/problem 不回显配置值/secret 哨兵。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    schema = ConfigSchema(
        schema_id="strict",
        version="1",
        fields={
            "name": ConfigFieldSpec(type="string", required=True, pattern=r"[a-z]+"),
            "steps": ConfigFieldSpec(type="integer", required=True, minimum=1, maximum=9),
        },
        overridable_fields=("name",),
    )
    service.register_config_schema(TENANT, schema)
    revision = service.save_config_revision(
        ConfigRevision(
            tenant_id=TENANT,
            config_key="k",
            revision=1,
            config={"name": RAW_SENTINEL, "steps": "not-a-number"},
        )
    )
    with pytest.raises(ReleaseError) as exc:
        service.validate_config_revision(revision.revision_id, "strict", "1")
    problem = exc.value.to_problem()
    blob = repr(problem)
    assert RAW_SENTINEL not in blob
    assert "not-a-number" not in blob
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert "name" in blob and "steps" in blob
    with pytest.raises(ReleaseError) as exc2:
        service.validate_local_overrides(TENANT, "strict", "1", {"name": RAW_SENTINEL})
    assert RAW_SENTINEL not in repr(exc2.value.to_problem())


# ----------------------------------------------------------------------
# R1 安全整改回归（A18 H-01/M-02/L-01/L-03，A17 DEFECT-01）
# ----------------------------------------------------------------------
def test_wp018_r1_protected_semantic_names_exhaustive_and_nested_lists() -> None:
    """R1-01：A15/A18 探针的全部变体名、全角/零宽、嵌套 list/dict 均 ACL_DENIED。

    同时验证合法字段仍可覆盖，且注册 schema 时受保护语义名（含变体）拒绝。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    schema = ConfigSchema(
        schema_id="r1-protected",
        version="1",
        fields={
            "name": ConfigFieldSpec(type="string"),
            "steps": ConfigFieldSpec(type="integer", minimum=1, maximum=9),
            "settings": ConfigFieldSpec(type="object"),
        },
        overridable_fields=("name", "steps", "settings"),
    )
    service.register_config_schema(TENANT, schema)
    assert service.validate_local_overrides(
        TENANT, "r1-protected", "1", {"name": "alpha", "steps": 3}
    ) == {"name": "alpha", "steps": 3}
    names = (
        "permission_mode",
        "egress_allowlist",
        "audit_log",
        "audit_level",
        "approval_required",
        "approval_ttl",
        "data_classification_level",
        "data_sensitivity",
        "model_version",
        "budget_limit",
        "monthly_budget",
        "security_profile",
        "security_policy",
        "policy",
        "policy_revision_id",
        "tool_policy",
        "allowed_tools",
        "max_cost",
        "cost_limit",
        "rate_limit",
        "quota_limit",
        "release_version",
        "prompt_version",
        "ｂｕｄｇｅｔ",
        "budget\u200b",
        "budget limit",
        "budget-limit",
        "budget.limit",
        "dataClassification",
        "dataLevel",
        "externalApi",
        "approvalPolicy",
        "systemConfig",
    )
    for name in names:
        with pytest.raises(ReleaseError) as exc:
            service.validate_local_overrides(TENANT, "r1-protected", "1", {name: "x"})
        assert exc.value.code == ErrorCode.ACL_DENIED, name
    for nested in (
        {"settings": {"budget": 1}},
        {"settings": {"rules": [{"permission_mode": "all"}]}},
        {"settings": {"items": [{"audit_log": False}]}},
        {"settings": {"security": {"allow_all": True}}},
        {"settings": {"data_level": "public"}},
        {"settings": {"modelVersion": "99"}},
    ):
        with pytest.raises(ReleaseError) as exc2:
            service.apply_local_overrides(
                TENANT, "r1-protected", "1", {"name": "a", "steps": 1}, nested
            )
        assert exc2.value.code == ErrorCode.ACL_DENIED, nested
    # schema 注册：受保护语义名（含后缀/camelCase/全角/零宽）进 fields 即拒绝。
    for name in (
        "budget",
        "budget_limit",
        "dataClassification",
        "ｂｕｄｇｅｔ",
        "budget\u200b",
        "permission_mode",
        "external_api",
    ):
        bad = ConfigSchema(
            schema_id="bad-r1",
            version="1",
            fields={name: ConfigFieldSpec(type="string")},
            overridable_fields=(name,),
        )
        with pytest.raises(ReleaseError) as exc3:
            service.register_config_schema(TENANT, bad)
        assert exc3.value.code == ErrorCode.ACL_DENIED, name


def test_wp018_r1_now_cannot_bypass_expiry_on_default_clock() -> None:
    """R1-06（security）：默认 SystemClock 下传入过去/未来 now 均被拒绝，不能绕过门禁。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService()
    saved = service.save(
        ReleaseManifest(
            tenant_id=TENANT,
            resource_kind="workflow",
            resource_key=KEY,
            version="1.0.0",
            config={"nodes": ["n01"]},
        )
    )
    validated = service.validate(saved.manifest_id)
    expired = service.approve(
        validated.manifest_id, APPROVER, datetime.now(UTC) - timedelta(seconds=1)
    )
    with pytest.raises(ReleaseError) as exc:
        service.publish(expired.manifest_id, now=NOW + timedelta(days=3650))
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert "now" in exc.value.message or "时钟" in exc.value.message
    with pytest.raises(ReleaseError) as exc2:
        service.publish(expired.manifest_id)
    assert exc2.value.code == ErrorCode.APPROVAL_REQUIRED


def test_wp018_r1_redos_pattern_and_oversized_values_rejected() -> None:
    """R1-07（security）：灾难性回溯 pattern 注册即拒；超长字符串/数组/配置拒绝。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    for pattern in ("(a+)+$", "([a-z]+)*$", "(a|aa)+$", "a" * 5000):
        schema = ConfigSchema(
            schema_id="redos",
            version="1",
            fields={"name": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(TENANT, schema)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    service.register_config_schema(
        TENANT,
        ConfigSchema(
            schema_id="limits",
            version="1",
            fields={
                "name": ConfigFieldSpec(type="string", max_length=8),
                "items": ConfigFieldSpec(type="array", items_type="string", max_items=2),
            },
        ),
    )
    for index, config in enumerate(
        (
            {"name": "x" * 9, "items": []},
            {"name": "ok", "items": ["a", "b", "c"]},
            {"name": "x" * 5000, "items": []},
        ),
        start=1,
    ):
        rev = service.save_config_revision(
            ConfigRevision(tenant_id=TENANT, config_key="limits", revision=index, config=config)
        )
        with pytest.raises(ReleaseError) as exc2:
            service.validate_config_revision(rev.revision_id, "limits", "1")
        assert exc2.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_wp018_r1_probe_domain_error_still_autostops_rollout() -> None:
    """R1-08（security）：旧版本活检抛 DomainError 时仍落 AUTO_STOPPED 且不再分流候选。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    state = {"mode": "ok"}

    def probe(tenant_id, resource_kind, resource_key, manifest) -> bool:
        if state["mode"] == "acl":
            raise DomainError(ErrorCode.ACL_DENIED, "ACL_DENIED: revoked")
        return True

    service = ReleaseService(clock=FrozenClock(NOW), authorization_probe=probe)
    v1 = service.save(_manifest("1.0.0"))
    validated = service.validate(v1.manifest_id)
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    service.publish(approved.manifest_id, now=NOW)
    service.opt_in_agent(TENANT, "agent-a", KIND, KEY, approved.manifest_id, now=NOW)
    saved2 = service.save(_manifest("2.0.0"))
    validated2 = service.validate(saved2.manifest_id)
    approved2 = service.approve(validated2.manifest_id, APPROVER, None, NOW)
    service.publish(approved2.manifest_id, now=NOW)
    rollout = service.start_rollout(
        approved2.manifest_id,
        "agent-a",
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:v1",
        rollback_condition="regress>0",
        now=NOW,
    )
    state["mode"] = "acl"
    stopped = service.report_baseline_result(rollout.rollout_id, False, now=NOW)
    assert stopped.state == RolloutState.AUTO_STOPPED
    assert stopped.rollback_blocked_reason is not None
    with pytest.raises(DomainError) as exc:
        service.resolve_for_agent(TENANT, "agent-a", KIND, KEY, traffic_key="k")
    assert exc.value.code == ErrorCode.ACL_DENIED
