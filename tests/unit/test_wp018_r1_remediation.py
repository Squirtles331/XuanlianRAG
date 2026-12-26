"""WP-018 R1 整改离线单测：schema_ref 绑定、租户作用域、可信时钟、上限。

覆盖 A17 DEFECT-02 / A18 M-01（schema_ref 强制按注册表校验并绑定摘要）、
A18 H-02（config_schema 按租户隔离）、H-03（内存服务 tenant 作用域负例）、
M-02（now 不可绕过可信时钟）、L-01（ReDoS/输入上限）、L-03（基线失败
fail-safe 落态）、A16 O-036-02（空 agent_key 的类型化错误）以及
A15 O-046-01/02（暂停期满可完成、失效候选影响分析拒绝）。
"""

from datetime import UTC, datetime, timedelta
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
    RolloutState,
)

pytestmark = pytest.mark.unit

TENANT = uuid4()
OTHER_TENANT = uuid4()
APPROVER = uuid4()
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _svc() -> ReleaseService:
    """返回注入 FrozenClock(NOW) 的离线 ReleaseService。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ReleaseService(clock=FrozenClock(NOW))


def _publish(service: ReleaseService, manifest: ReleaseManifest) -> ReleaseManifest:
    """保存→验证→审批→发布并返回 PUBLISHED 清单。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    saved = service.save(manifest)
    validated = service.validate(saved.manifest_id)
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    service.publish(approved.manifest_id, now=NOW)
    return service.get(approved.manifest_id)


def _manifest(
    version: str = "1.0.0",
    key: str = "wf",
    schema_ref: str | None = None,
    config: dict | None = None,
    deps: tuple = (),
    **extra,
) -> ReleaseManifest:
    """构造 workflow 清单（可按需设置 schema_ref/config/deps/扩展字段）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ReleaseManifest(
        tenant_id=TENANT,
        resource_kind="workflow",
        resource_key=key,
        version=version,
        config=config if config is not None else {"nodes": ["n01"]},
        schema_ref=schema_ref,
        dependencies=deps,
        **extra,
    )


def _strict_schema() -> ConfigSchema:
    """返回 strict-api@1：name 必填且符合 [a-z]+，steps 必填 1..9。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ConfigSchema(
        schema_id="strict-api",
        version="1",
        fields={
            "name": ConfigFieldSpec(type="string", required=True, pattern=r"[a-z]+"),
            "steps": ConfigFieldSpec(type="integer", required=True, minimum=1, maximum=9),
        },
    )


# ----------------------------------------------------------------------
# R1-02 schema_ref 强制绑定
# ----------------------------------------------------------------------
def test_schema_ref_forces_registered_schema_validation_and_digest_binding() -> None:
    """R1-02：schema_ref 非空时按注册表强制校验并绑定 schema 摘要进 digest。

    既有不传 schema 的调用（manifest 声明 strict-api@1）违反 schema 必须拒绝；
    合法配置通过后 schema_digest 写入且纳入内容摘要/审批绑定。
    """
    service = _svc()
    schema = service.register_config_schema(TENANT, _strict_schema())
    bad = service.save(
        _manifest(
            key="bad",
            schema_ref="strict-api@1",
            config={"name": "BAD-999", "steps": "x"},
        )
    )
    with pytest.raises(ReleaseError) as exc:
        service.validate(bad.manifest_id)
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert service.get(bad.manifest_id).state == ReleaseState.DRAFT

    good = service.save(_manifest(schema_ref="strict-api@1", config={"name": "alpha", "steps": 3}))
    validated = service.validate(good.manifest_id)
    assert validated.state == ReleaseState.VALIDATED
    assert validated.schema_digest == schema.compute_digest()
    assert validated.content_digest == validated.compute_digest()
    # schema 摘要纳入内容摘要：改动 schema_digest 即改变 digest / 审批失配。
    assert (
        validated.compute_digest()
        != validated.model_copy(update={"schema_digest": None}).compute_digest()
    )
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    service.publish(approved.manifest_id, now=NOW)
    assert service.resolve_active(TENANT, "workflow", "wf").schema_digest == (
        schema.compute_digest()
    )


def test_schema_ref_unregistered_mismatched_or_lenient_schema_rejected() -> None:
    """R1-02：未注册 schema_ref 拒绝；传入 schema 与声明不一致或内容不同均拒。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = _svc()
    unregistered = service.save(
        _manifest(key="unreg", schema_ref="ghost-api@1", config={"name": "alpha"})
    )
    with pytest.raises(ReleaseError) as exc:
        service.validate(unregistered.manifest_id)
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert "未在本租户注册" in exc.value.message

    strict = service.register_config_schema(TENANT, _strict_schema())
    lenient = ConfigSchema(
        schema_id="lenient-api",
        version="1",
        fields={"name": ConfigFieldSpec(type="string")},
    )
    service.register_config_schema(TENANT, lenient)
    bad_config = service.save(
        _manifest(key="bad", schema_ref="strict-api@1", config={"name": "NOT-VALID"})
    )
    with pytest.raises(ReleaseError) as exc2:
        service.validate(bad_config.manifest_id, schema=lenient)
    assert exc2.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert "不一致" in exc2.value.message

    good = service.save(_manifest(schema_ref="strict-api@1", config={"name": "alpha", "steps": 2}))
    validated = service.validate(good.manifest_id, schema=strict)
    assert validated.schema_digest == strict.compute_digest()
    # 同名同引用但传入与注册内容不同的 schema 对象 → 拒绝。
    tampered = strict.model_copy(update={"allow_extra_fields": True})
    good2 = service.save(
        _manifest(key="wf2", schema_ref="strict-api@1", config={"name": "beta", "steps": 1})
    )
    with pytest.raises(ReleaseError) as exc3:
        service.validate(good2.manifest_id, schema=tampered)
    assert exc3.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_required_schema_only_matches_actually_validated_schema_digest() -> None:
    """R1-02：required_schema 只接受已绑定真实 schema 摘要的版本，不能凭自报字符串。

    模拟旧/伪造 PUBLISHED 清单 schema_ref 存在但 schema_digest 为空 → 依赖拒。
    """
    service = _svc()
    service.register_config_schema(TENANT, _strict_schema())
    from industrial_ai.platform.releases import ManifestDependency

    dep = _publish(
        service,
        _manifest(
            key="llm",
            schema_ref="strict-api@1",
            config={"name": "alpha", "steps": 2},
            capabilities=("chat",),
        ),
    )
    assert dep.schema_digest is not None

    # 正常已绑定摘要的依赖可被 required_schema 匹配（需要在主清单 capability）。
    parent = _manifest(
        key="parent",
        deps=(
            ManifestDependency(
                resource_kind="workflow",
                resource_key="llm",
                required_version="1.0.0",
                required_schema="strict-api@1",
            ),
        ),
    )
    validated = service.validate(service.save(parent).manifest_id)
    assert validated.state == ReleaseState.VALIDATED

    # 伪造：schema_ref 保留但 schema_digest 为空（未实际按 schema 校验），
    # 依赖 required_schema 不得接受。
    dep2 = _publish(
        service,
        _manifest(
            key="llm2",
            schema_ref="strict-api@1",
            config={"name": "beta", "steps": 2},
        ),
    )
    forged = dep2.model_copy(update={"schema_digest": None})
    forged = forged.model_copy(update={"content_digest": forged.compute_digest()})
    service._manifests[dep2.manifest_id] = forged
    child = _manifest(
        key="child-forged",
        deps=(
            ManifestDependency(
                resource_kind="workflow",
                resource_key="llm2",
                required_version="1.0.0",
                required_schema="strict-api@1",
            ),
        ),
    )
    saved_child = service.save(child)
    with pytest.raises(ReleaseError) as exc:
        service.validate(saved_child.manifest_id)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert "摘要" in exc.value.message or "schema" in exc.value.message

    # 注册表丢失该 schema → 已发布依赖也无法通过校验。
    service2 = _svc()
    service2.register_config_schema(TENANT, _strict_schema())
    _publish(
        service2,
        _manifest(
            key="llm3",
            schema_ref="strict-api@1",
            config={"name": "gamma", "steps": 2},
        ),
    )
    service2._schemas.clear()
    child3 = _manifest(
        key="child-unreg",
        deps=(
            ManifestDependency(
                resource_kind="workflow",
                resource_key="llm3",
                required_version="1.0.0",
                required_schema="strict-api@1",
            ),
        ),
    )
    saved_child3 = service2.save(child3)
    with pytest.raises(ReleaseError) as exc2:
        service2.validate(saved_child3.manifest_id)
    assert exc2.value.code == ErrorCode.MODEL_SCHEMA_INVALID


# ----------------------------------------------------------------------
# R1-04 config_schema 租户隔离（内存）
# ----------------------------------------------------------------------
def test_schema_registry_tenant_isolated() -> None:
    """R1-04：schema 按 (tenant, schema_id, version) 隔离；跨租户不可见/不抢占。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = _svc()
    schema_a = ConfigSchema(
        schema_id="shared-api",
        version="1",
        fields={"name": ConfigFieldSpec(type="string", required=True)},
    )
    schema_b = ConfigSchema(
        schema_id="shared-api",
        version="1",
        fields={"title": ConfigFieldSpec(type="string", required=True)},
    )
    service.register_config_schema(TENANT, schema_a)
    # OTHER 用 TENANT 注册的 schema 校验自己的 revision → 不可见。
    rev_b = service.save_config_revision(
        ConfigRevision(
            tenant_id=OTHER_TENANT,
            config_key="k",
            revision=1,
            config={"title": "hello"},
        )
    )
    with pytest.raises(ReleaseError) as exc:
        service.validate_config_revision(rev_b.revision_id, "shared-api", "1")
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert "未在本租户注册" in exc.value.message
    # OTHER 可注册同名同版本不同定义（互不抢占），并可验证自己的 revision。
    service.register_config_schema(OTHER_TENANT, schema_b)
    validated_b = service.validate_config_revision(rev_b.revision_id, "shared-api", "1")
    assert validated_b.schema_digest == schema_b.compute_digest()
    # TENANT 的 schema_a 仍是自身定义：符合 schema_b 的 title 配置对 A 不通过。
    rev_a = service.save_config_revision(
        ConfigRevision(tenant_id=TENANT, config_key="k", revision=1, config={"title": "hello"})
    )
    with pytest.raises(ReleaseError) as exc2:
        service.validate_config_revision(rev_a.revision_id, "shared-api", "1")
    assert exc2.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    # 同租户同名同版本同摘要注册幂等。
    assert service.register_config_schema(TENANT, schema_a).compute_digest() == (
        schema_a.compute_digest()
    )


# ----------------------------------------------------------------------
# R1-05 内存 tenant 作用域
# ----------------------------------------------------------------------
def test_memory_tenant_scope_denies_cross_tenant_and_keeps_state() -> None:
    """R1-05：内存公开写/读接口带 tenant_id 时跨租户按“不存在”拒绝且不改状态。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = _svc()
    v1 = _publish(service, _manifest(version="1.0.0"))
    draft = service.save(_manifest(version="2.0.0"))
    decoded = service.save(_manifest(version="3.0.0"))
    approved = service.approve(
        service.validate(decoded.manifest_id).manifest_id, APPROVER, None, NOW
    )
    with pytest.raises(ReleaseError) as exc:
        service.get(v1.manifest_id, tenant_id=OTHER_TENANT)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert "不存在" in exc.value.message
    for call in (
        lambda: service.revoke(v1.manifest_id, tenant_id=OTHER_TENANT),
        lambda: service.suspend(v1.manifest_id, tenant_id=OTHER_TENANT),
        lambda: service.validate(draft.manifest_id, tenant_id=OTHER_TENANT),
        lambda: service.approve(draft.manifest_id, APPROVER, None, NOW, tenant_id=OTHER_TENANT),
        lambda: service.publish(approved.manifest_id, now=NOW, tenant_id=OTHER_TENANT),
    ):
        with pytest.raises(ReleaseError) as exc2:
            call()
        assert exc2.value.code == ErrorCode.VERSION_CONFLICT
    assert service.get(v1.manifest_id).state == ReleaseState.PUBLISHED
    assert service.get(draft.manifest_id).state == ReleaseState.DRAFT
    assert service.get(approved.manifest_id).state == ReleaseState.APPROVED
    assert service.resolve_active(TENANT, "workflow", "wf").manifest_id == v1.manifest_id
    # 正确 tenant 作用域仍可读。
    assert service.get(v1.manifest_id, tenant_id=TENANT).manifest_id == v1.manifest_id


# ----------------------------------------------------------------------
# R1-06 可信时钟
# ----------------------------------------------------------------------
def test_system_clock_rejects_external_now_override() -> None:
    """R1-06：默认 SystemClock 下 now 不能篡改过期判断；真实时钟仍判过期。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService()
    saved = service.save(_manifest())
    validated = service.validate(saved.manifest_id)
    real_now = datetime.now(UTC)
    expired = service.approve(validated.manifest_id, APPROVER, real_now - timedelta(seconds=1))
    with pytest.raises(ReleaseError) as exc:
        service.publish(expired.manifest_id, now=NOW - timedelta(hours=1))
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert "now" in exc.value.message or "时钟" in exc.value.message
    with pytest.raises(ReleaseError) as exc2:
        service.publish(expired.manifest_id)
    assert exc2.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc2.value.message
    assert service.get_active_binding(TENANT, "workflow", "wf") is None


def test_frozen_clock_advance_controls_expiry_and_observation() -> None:
    """R1-06：测试仅通过注入 clock 推进时间；审批过期/观察期由可信时钟驱动。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    clock = FrozenClock(NOW)
    service = ReleaseService(clock=clock)
    saved = service.save(_manifest())
    validated = service.validate(saved.manifest_id)
    approved = service.approve(validated.manifest_id, APPROVER, NOW + timedelta(seconds=1))
    clock.advance(2)
    with pytest.raises(ReleaseError) as exc:
        service.publish(approved.manifest_id)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc.value.message
    # 观察期：未满拒绝完成，clock.advance 后无需 now 即可完成扩量。
    clock2 = FrozenClock(NOW)
    service2 = ReleaseService(clock=clock2)
    v1 = _publish(service2, _manifest(version="1.0.0"))
    service2.opt_in_agent(TENANT, "agent-a", "workflow", "wf", v1.manifest_id, now=NOW)
    v2 = _publish(service2, _manifest(version="2.0.0"))
    rollout = service2.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:v1",
        rollback_condition="regress>0",
        now=NOW,
    )
    with pytest.raises(ReleaseError) as exc2:
        service2.complete_rollout(rollout.rollout_id)
    assert exc2.value.code == ErrorCode.VERSION_CONFLICT
    assert "观察期未结束" in exc2.value.message
    clock2.advance(61)
    binding = service2.complete_rollout(rollout.rollout_id)
    assert binding.manifest_id == v2.manifest_id


# ----------------------------------------------------------------------
# R1-07 ReDoS / 输入上限
# ----------------------------------------------------------------------
def test_schema_rejects_dangerous_pattern_and_length_limits() -> None:
    """R1-07：危险回溯正则/超长 pattern/非法上限在注册阶段拒绝（不执行回溯）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = _svc()
    for pattern in ("(a+)+$", "([a-z]+)*$", "(a|aa)+$", "a" * 257):
        schema = ConfigSchema(
            schema_id="unsafe",
            version="1",
            fields={"name": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(TENANT, schema)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    # 非法上限声明（max_length 用于非 string、max_items 用于非 array）拒绝。
    for spec in (
        ConfigFieldSpec(type="integer", max_length=5),
        ConfigFieldSpec(type="string", max_items=5),
    ):
        schema = ConfigSchema(schema_id="badlimit", version="1", fields={"field": spec})
        with pytest.raises(ReleaseError) as exc2:
            service.register_config_schema(TENANT, schema)
        assert exc2.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    service.register_config_schema(
        TENANT,
        ConfigSchema(
            schema_id="safe-api",
            version="1",
            fields={
                "name": ConfigFieldSpec(type="string", pattern=r"[a-z]+", max_length=5),
                "tags": ConfigFieldSpec(type="array", items_type="string", max_items=2),
                "blob": ConfigFieldSpec(type="string"),
            },
        ),
    )
    cases = {
        1: {"name": "abcdef", "tags": [], "blob": "x"},
        2: {"name": "alpha", "tags": ["a", "b", "c"], "blob": "x"},
        3: {"name": "alpha", "tags": [], "blob": "x" * 5000},
    }
    for index, config in cases.items():
        rev = service.save_config_revision(
            ConfigRevision(tenant_id=TENANT, config_key="k", revision=index, config=config)
        )
        with pytest.raises(ReleaseError) as exc3:
            service.validate_config_revision(rev.revision_id, "safe-api", "1")
        assert exc3.value.code == ErrorCode.MODEL_SCHEMA_INVALID, index
    ok = service.save_config_revision(
        ConfigRevision(
            tenant_id=TENANT,
            config_key="k",
            revision=10,
            config={"name": "alpha", "tags": ["a"], "blob": "ok"},
        )
    )
    assert service.validate_config_revision(ok.revision_id, "safe-api", "1").state == (
        ReleaseState.VALIDATED
    )


# ----------------------------------------------------------------------
# R1-08 基线失败 fail-safe
# ----------------------------------------------------------------------
def test_baseline_failure_autostop_when_probe_raises_domain_or_runtime_error() -> None:
    """R1-08：旧版本活检抛 DomainError/其它异常均 fail-safe 写 AUTO_STOPPED。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    state = {"mode": "ok"}

    def probe(tenant_id, resource_kind, resource_key, manifest) -> bool:
        if state["mode"] == "acl":
            raise DomainError(ErrorCode.ACL_DENIED, "ACL_DENIED: real-time acl revoked")
        if state["mode"] == "broken":
            raise RuntimeError("probe backend down")
        return True

    service = ReleaseService(clock=FrozenClock(NOW), authorization_probe=probe)
    v1 = _publish(service, _manifest(version="1.0.0"))
    service.opt_in_agent(TENANT, "agent-a", "workflow", "wf", v1.manifest_id, now=NOW)
    v2 = _publish(service, _manifest(version="2.0.0"))
    rollout = service.start_rollout(
        v2.manifest_id,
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
    assert "ACL_DENIED" in stopped.rollback_blocked_reason or "拒" in (
        stopped.rollback_blocked_reason
    )
    assert service.get_rollout(rollout.rollout_id).state == RolloutState.AUTO_STOPPED
    with pytest.raises(DomainError) as exc:
        service.resolve_for_agent(TENANT, "agent-a", "workflow", "wf", traffic_key="k")
    assert exc.value.code == ErrorCode.ACL_DENIED

    state["mode"] = "ok"
    rollout2 = service.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:v1",
        rollback_condition="regress>0",
        now=NOW,
    )
    state["mode"] = "broken"
    stopped2 = service.report_baseline_result(rollout2.rollout_id, False, now=NOW)
    assert stopped2.state == RolloutState.AUTO_STOPPED
    assert stopped2.rollback_blocked_reason is not None
    assert "RuntimeError" in stopped2.rollback_blocked_reason or "不可用" in (
        stopped2.rollback_blocked_reason
    )
    assert service.get_rollout(rollout2.rollout_id).state == RolloutState.AUTO_STOPPED


# ----------------------------------------------------------------------
# R1-09 空 agent_key 的类型化错误
# ----------------------------------------------------------------------
def test_opt_in_agent_invalid_agent_key_is_typed_error() -> None:
    """R1-09：opt_in_agent 空/空白/超长 agent_key 返回 ReleaseError 而非 ValidationError。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = _svc()
    v1 = _publish(service, _manifest(version="1.0.0"))
    for bad in ("", "   ", "a" * 129):
        with pytest.raises(ReleaseError) as exc:
            service.opt_in_agent(TENANT, bad, "workflow", "wf", v1.manifest_id, now=NOW)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
        assert exc.value.correlation_id
    assert service.get_agent_binding(TENANT, "", "workflow", "wf") is None
    binding = service.opt_in_agent(TENANT, "agent-ok", "workflow", "wf", v1.manifest_id, now=NOW)
    assert binding.agent_key == "agent-ok"


# ----------------------------------------------------------------------
# R1-10 低成本观察项
# ----------------------------------------------------------------------
def test_paused_rollout_can_complete_after_observation_end() -> None:
    """R1-10（A15 O-046-01）：观察期已结束后 PAUSED 灰度可直接完成扩量。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = _svc()
    v1 = _publish(service, _manifest(version="1.0.0"))
    service.opt_in_agent(TENANT, "agent-a", "workflow", "wf", v1.manifest_id, now=NOW)
    v2 = _publish(service, _manifest(version="2.0.0"))
    rollout = service.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:v1",
        rollback_condition="regress>0",
        now=NOW,
    )
    paused = service.pause_rollout(rollout.rollout_id)
    binding = service.complete_rollout(
        paused.rollout_id,
        expected_row_version=paused.row_version,
        now=NOW + timedelta(seconds=61),
    )
    assert binding.manifest_id == v2.manifest_id
    assert service.get_rollout(rollout.rollout_id).state == RolloutState.COMPLETED


def test_impact_analysis_rejects_revoked_or_draft_candidate() -> None:
    """R1-10（A15 O-046-02）：影响分析只接受 PUBLISHED 合法候选，失效候选拒绝。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = _svc()
    v1 = _publish(service, _manifest(version="1.0.0"))
    service.opt_in_agent(TENANT, "agent-a", "workflow", "wf", v1.manifest_id, now=NOW)
    v2 = _publish(service, _manifest(version="2.0.0"))
    service.revoke(v2.manifest_id)
    with pytest.raises(ReleaseError) as exc:
        service.analyze_impact(TENANT, v2.manifest_id)
    assert exc.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc2:
        service.analyze_impact_for_agent(TENANT, "agent-a", "workflow", "wf", v2.manifest_id)
    assert exc2.value.code == ErrorCode.REVOKED
    draft = service.save(_manifest(version="3.0.0"))
    with pytest.raises(ReleaseError) as exc3:
        service.analyze_impact(TENANT, draft.manifest_id)
    assert exc3.value.code == ErrorCode.VERSION_CONFLICT


def test_schema_digest_and_content_digest_cover_schema_binding() -> None:
    """R1-10（A18 O-05）：ConfigRevision 摘要包含 schema 绑定，改绑即审批失效。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = _svc()
    service.register_config_schema(TENANT, _strict_schema())
    rev = service.save_config_revision(
        ConfigRevision(
            tenant_id=TENANT,
            config_key="k",
            revision=1,
            config={"name": "alpha", "steps": 2},
        )
    )
    assert rev.schema_digest is None
    validated = service.validate_config_revision(rev.revision_id, "strict-api", "1")
    assert validated.schema_digest is not None
    changed = validated.model_copy(update={"schema_digest": "0" * 64})
    assert changed.compute_digest() != validated.compute_digest()
    assert _svc().get_active_binding(TENANT, "workflow", "wf") is None
