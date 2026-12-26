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
    service = ReleaseService()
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
    service = ReleaseService()
    saved = service.save(_manifest(deps=(_dep("llm"),)))
    with pytest.raises(ReleaseError) as exc:
        service.validate(saved.manifest_id)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert "缺失" in exc.value.message


def test_circular_dependency_refused() -> None:
    """NEG：依赖循环（A→B→A）拒绝并给出“循环”诊断。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService()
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
    service = ReleaseService()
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
    service = ReleaseService()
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
    service = ReleaseService()
    saved = service.save(_manifest())
    validated = service.validate(saved.manifest_id)
    expired = service.approve(
        validated.manifest_id, APPROVER, NOW - timedelta(seconds=1), NOW
    )
    with pytest.raises(ReleaseError) as exc:
        service.publish(expired.manifest_id, now=NOW)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc.value.message

    v2 = _publish(service, _manifest("2.0.0"))
    approved = service.approve(
        service.validate(
            service.save(_manifest("3.0.0")).manifest_id
        ).manifest_id,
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
        v2.manifest_id, "agent-a",
        traffic_percent=100, observation_seconds=30,
        baseline_ref="eval:v1", rollback_condition="regress>0", now=NOW,
    )
    assert service.resolve_for_agent(
        TENANT, "agent-a", KIND, KEY, traffic_key="any", now=NOW
    ).manifest_id == v2.manifest_id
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
    service2 = ReleaseService()
    provider = _publish(service2, _manifest(kind="model", key="provider", version="1.0.0"))
    embed = _publish(
        service2,
        _manifest(
            kind="model", key="embed", version="1.0.0",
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

    service = ReleaseService(authorization_probe=probe)
    v1 = _publish(service, _manifest("1.0.0"))
    service.opt_in_agent(TENANT, "agent-a", KIND, KEY, v1.manifest_id, now=NOW)
    run_id = uuid4()
    assert service.pin_for_run(
        TENANT, run_id, "agent-a", KIND, KEY, now=NOW
    ).manifest_id == v1.manifest_id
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
    service = ReleaseService()
    schema = ConfigSchema(
        schema_id="agent-config",
        version="1",
        fields={
            "name": ConfigFieldSpec(type="string"),
            "steps": ConfigFieldSpec(type="integer", minimum=1, maximum=9),
            "budget": ConfigFieldSpec(type="integer"),
            "security": ConfigFieldSpec(type="object"),
            "permissions": ConfigFieldSpec(type="string"),
            "data_classification": ConfigFieldSpec(type="string"),
            "audit": ConfigFieldSpec(type="string"),
            "external_api": ConfigFieldSpec(type="string"),
            "version": ConfigFieldSpec(type="string"),
        },
        overridable_fields=("name", "steps"),
    )
    service.register_config_schema(schema)
    assert service.validate_local_overrides("agent-config", "1", {"name": "alpha"}) == {
        "name": "alpha"
    }
    for field_name in (
        "budget", "security", "permissions", "data_classification", "audit",
        "external_api", "version",
    ):
        with pytest.raises(ReleaseError) as exc:
            service.validate_local_overrides("agent-config", "1", {field_name: "anything"})
        assert exc.value.code == ErrorCode.ACL_DENIED, field_name
        assert exc.value.retryable is False
    with pytest.raises(ReleaseError) as exc2:
        service.validate_local_overrides("agent-config", "1", {"undeclared": 1})
    assert exc2.value.code == ErrorCode.ACL_DENIED

    # 即使 schema 作者试图把受保护字段写进白名单，注册时也被拒绝。
    for protected in ("budget", "security", "data_classification", "audit", "external_api"):
        bad = ConfigSchema(
            schema_id="bad", version=protected,
            fields={protected: ConfigFieldSpec(type="string")},
            overridable_fields=(protected,),
        )
        with pytest.raises(ReleaseError) as exc3:
            service.register_config_schema(bad)
        assert exc3.value.code == ErrorCode.ACL_DENIED


def test_errors_do_not_echo_config_values_or_secrets() -> None:
    """SECURITY：校验错误 message/details/problem 不回显配置值/secret 哨兵。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService()
    schema = ConfigSchema(
        schema_id="strict",
        version="1",
        fields={
            "name": ConfigFieldSpec(type="string", required=True, pattern=r"[a-z]+"),
            "steps": ConfigFieldSpec(type="integer", required=True, minimum=1, maximum=9),
        },
        overridable_fields=("name",),
    )
    service.register_config_schema(schema)
    revision = service.save_config_revision(
        ConfigRevision(
            tenant_id=TENANT, config_key="k", revision=1,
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
        service.validate_local_overrides("strict", "1", {"name": RAW_SENTINEL})
    assert RAW_SENTINEL not in repr(exc2.value.to_problem())
