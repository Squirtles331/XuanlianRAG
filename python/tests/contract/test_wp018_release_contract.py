"""WP-018 契约轨测试：M04-FUNC（发布/配置合同对象与生命周期）。

按 specs/modules/M04 与 specs/contracts/05 验证所拥有合同对象的形状与状态
机：ReleaseManifest、ActiveBinding、ConfigRevision、ConfigSchema、灰度与
运行固定；digest 绑定（内容不可变、状态不改变摘要）；审批/发布输出结构；
影响分析结论枚举；TypedError problem 字段。离线运行，不访问任何外部服务。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.platform.releases import (
    ActiveBinding,
    AgentBinding,
    ConfigFieldSpec,
    ConfigRevision,
    ConfigSchema,
    ManifestDependency,
    PinnedDependency,
    ReleaseError,
    ReleaseManifest,
    ReleaseRollout,
    ReleaseService,
    ReleaseState,
    RolloutState,
    closure_digest,
)

pytestmark = pytest.mark.contract

TENANT = uuid4()
APPROVER = uuid4()
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _manifest(version: str = "1.0.0", **overrides) -> ReleaseManifest:
    """构造合同测试用 ReleaseManifest（默认 workflow/1.0.0）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    payload = {
        "tenant_id": TENANT,
        "resource_kind": "workflow",
        "resource_key": "main",
        "version": version,
        "config": {"nodes": ["n01"]},
    }
    payload.update(overrides)
    return ReleaseManifest(**payload)


def _published(service: ReleaseService, manifest: ReleaseManifest):
    """走完整生命周期并返回 PUBLISHED 清单与绑定。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    saved = service.save(manifest)
    validated = service.validate(saved.manifest_id)
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    binding = service.publish(approved.manifest_id, now=NOW)
    return service.get(approved.manifest_id), binding


def test_release_state_enum_and_manifest_contract_fields() -> None:
    """合同：生命周期枚举封闭；ReleaseManifest 封闭字段集且冻结不可变。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    assert [state.value for state in ReleaseState] == [
        "draft",
        "validated",
        "approved",
        "published",
        "suspended",
        "revoked",
    ]
    manifest = _manifest()
    fields = set(ReleaseManifest.model_fields)
    assert {
        "manifest_id",
        "tenant_id",
        "resource_kind",
        "resource_key",
        "version",
        "config",
        "dependencies",
        "state",
        "content_digest",
        "approved_by",
        "approved_digest",
        "approved_at",
        "approval_expires_at",
        "row_version",
        "schema_ref",
        "capabilities",
        "required_capabilities",
        "pinned_closure",
        "closure_digest",
    } <= fields
    assert manifest.state == ReleaseState.DRAFT
    with pytest.raises(ValidationError):
        manifest.version = "2.0.0"  # type: ignore[misc]
    dependency = ManifestDependency(
        resource_kind="model",
        resource_key="llm",
        required_version="1.0.0",
        compatible_major=1,
        required_capabilities=("chat",),
        required_schema="api@1",
    )
    assert dependency.model_dump(mode="json")["required_version"] == "1.0.0"
    with pytest.raises(ValidationError):
        dependency.required_version = "2.0.0"  # type: ignore[misc]


def test_manifest_digest_binds_content_not_lifecycle_state() -> None:
    """合同：digest 覆盖 config/依赖/能力/schema/闭包，不被状态/审批人改变。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    base = _manifest()
    variant_cases = [
        base.model_copy(update={"config": {"nodes": ["n02"]}}),
        base.model_copy(update={"version": "1.0.1"}),
        base.model_copy(update={"capabilities": ("chat",)}),
        base.model_copy(update={"required_capabilities": ("embed",)}),
        base.model_copy(update={"schema_ref": "workflow-ir@2"}),
        base.model_copy(
            update={
                "dependencies": (
                    ManifestDependency(
                        resource_kind="model", resource_key="llm", required_version="1.0.0"
                    ),
                )
            }
        ),
        base.model_copy(
            update={
                "pinned_closure": (
                    PinnedDependency(
                        resource_kind="model",
                        resource_key="llm",
                        version="1.0.0",
                        manifest_id=uuid4(),
                        content_digest="a" * 64,
                    ),
                )
            }
        ),
    ]
    digests = {base.compute_digest()} | {variant.compute_digest() for variant in variant_cases}
    assert len(digests) == len(variant_cases) + 1
    state_only = base.model_copy(
        update={
            "state": ReleaseState.APPROVED,
            "approved_by": APPROVER,
            "approved_digest": base.compute_digest(),
        }
    )
    assert state_only.compute_digest() == base.compute_digest()
    pins = tuple(
        PinnedDependency(
            resource_kind="model",
            resource_key="llm",
            version=v,
            manifest_id=uuid4(),
            content_digest=v * 64,
        )
        for v in ("1.0.0", "1.0.1")
    )
    assert closure_digest(pins) != closure_digest(tuple(reversed(pins)))
    assert len(closure_digest(())) == 64


def test_manifest_lifecycle_digest_binding_contract() -> None:
    """合同：save→validate→approve→publish 各状态输出与 digest 绑定一致。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    saved = service.save(_manifest())
    assert saved.state == ReleaseState.DRAFT
    assert saved.content_digest == saved.compute_digest() and len(saved.content_digest) == 64
    assert saved.pinned_closure == () and saved.closure_digest == ""
    validated = service.validate(saved.manifest_id)
    assert validated.state == ReleaseState.VALIDATED
    assert validated.content_digest == validated.compute_digest()
    assert validated.closure_digest == closure_digest(())
    approved = service.approve(validated.manifest_id, APPROVER, NOW + timedelta(hours=1), NOW)
    assert approved.state == ReleaseState.APPROVED
    assert approved.approved_digest == approved.content_digest == approved.compute_digest()
    assert approved.approved_by == APPROVER and approved.approved_at == NOW
    assert approved.approval_expires_at == NOW + timedelta(hours=1)
    binding = service.publish(approved.manifest_id, now=NOW)
    assert isinstance(binding, ActiveBinding)
    assert (binding.tenant_id, binding.resource_kind, binding.resource_key) == (
        TENANT,
        "workflow",
        "main",
    )
    assert binding.manifest_id == approved.manifest_id
    assert binding.manifest_digest == approved.content_digest
    assert binding.row_version == 1
    published = service.get(approved.manifest_id)
    assert published.state == ReleaseState.PUBLISHED
    active = service.resolve_active(TENANT, "workflow", "main")
    assert active.manifest_id == approved.manifest_id
    assert active.content_digest == binding.manifest_digest
    # 暂停/恢复/撤销状态机。
    assert service.suspend(published.manifest_id).state == ReleaseState.SUSPENDED
    assert service.resume(published.manifest_id).state == ReleaseState.PUBLISHED
    assert service.revoke(published.manifest_id).state == ReleaseState.REVOKED


def test_illegal_lifecycle_transitions_are_typed_contract_errors() -> None:
    """合同：非法生命周期转换均以冻结 ErrorCode + retryable 返回。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    saved = service.save(_manifest())
    cases = [
        (lambda: service.approve(saved.manifest_id, APPROVER, None, NOW), "VERSION_CONFLICT"),
        (lambda: service.publish(saved.manifest_id, now=NOW), "APPROVAL_REQUIRED"),
        (lambda: service.suspend(saved.manifest_id), "VERSION_CONFLICT"),
    ]
    for call, expected in cases:
        with pytest.raises(ReleaseError) as exc:
            call()
        assert exc.value.code.value == expected
        assert exc.value.retryable is False
    validated = service.validate(saved.manifest_id)
    with pytest.raises(ReleaseError) as exc2:
        service.validate(validated.manifest_id, schema_fields={"missing"})
    assert exc2.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_config_schema_and_revision_contract() -> None:
    """合同：ConfigSchema 字段规格/摘要；ConfigRevision 生命周期与摘要绑定。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    schema = ConfigSchema(
        schema_id="agent-config",
        version="1",
        fields={
            "name": ConfigFieldSpec(type="string", required=True, pattern=r"[a-z]+"),
            "steps": ConfigFieldSpec(type="integer", required=True, minimum=1, maximum=9),
            "mode": ConfigFieldSpec(type="string", enum=("safe", "fast")),
        },
        overridable_fields=("name", "steps"),
        required_capabilities=("chat",),
    )
    assert schema.schema_ref() == "agent-config@1"
    assert len(schema.compute_digest()) == 64
    changed = schema.model_copy(update={"overridable_fields": ("name",)})
    assert changed.compute_digest() != schema.compute_digest()
    service = ReleaseService(clock=FrozenClock(NOW))
    registered = service.register_config_schema(TENANT, schema)
    assert registered.compute_digest() == schema.compute_digest()
    revision = ConfigRevision(
        tenant_id=TENANT,
        config_key="agent-default",
        revision=1,
        config={"name": "alpha", "steps": 2},
    )
    saved = service.save_config_revision(revision)
    assert saved.state == ReleaseState.DRAFT
    assert saved.content_digest == saved.compute_digest()
    assert saved.schema_id is None and saved.schema_digest is None
    validated = service.validate_config_revision(saved.revision_id, "agent-config", "1")
    assert validated.state == ReleaseState.VALIDATED
    assert validated.schema_id == "agent-config" and validated.schema_version == "1"
    assert validated.schema_digest == schema.compute_digest()
    approved = service.approve_config_revision(validated.revision_id, APPROVER, None, NOW)
    assert approved.approved_digest == approved.content_digest == approved.compute_digest()
    binding = service.publish_config_revision(approved.revision_id, now=NOW)
    assert binding.revision_id == revision.revision_id
    assert binding.revision_digest == approved.content_digest
    active = service.resolve_config(TENANT, "agent-default")
    assert active.revision_id == revision.revision_id
    assert active.state == ReleaseState.PUBLISHED
    # revision 摘要对内容/键/租户/revision 敏感。
    assert (
        revision.compute_digest()
        != revision.model_copy(update={"config": {"name": "beta", "steps": 2}}).compute_digest()
    )
    assert revision.compute_digest() != revision.model_copy(update={"revision": 2}).compute_digest()
    assert (
        revision.compute_digest()
        != revision.model_copy(update={"tenant_id": uuid4()}).compute_digest()
    )
    assert (
        revision.compute_digest()
        != revision.model_copy(update={"config_key": "other"}).compute_digest()
    )


def test_rollout_contract_requires_explicit_tenant_agent_traffic_baseline() -> None:
    """合同：灰度合同明确 tenant/agent/流量/观察时间/基准/回滚条件并冻结。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    v1, _ = _published(service, _manifest("1.0.0"))
    v2, _ = _published(service, _manifest("2.0.0"))
    first = service.opt_in_agent(TENANT, "agent-a", "workflow", "main", v1.manifest_id, now=NOW)
    assert isinstance(first, AgentBinding)
    assert (first.agent_key, first.manifest_id, first.row_version) == ("agent-a", v1.manifest_id, 1)
    rollout = service.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=25,
        observation_seconds=120,
        baseline_ref="eval:baseline-v1",
        rollback_condition="f1_drop>0.02",
        now=NOW,
    )
    assert isinstance(rollout, ReleaseRollout)
    assert rollout.tenant_id == TENANT and rollout.agent_key == "agent-a"
    assert rollout.traffic_percent == 25 and rollout.observation_seconds == 120
    assert rollout.observation_ends_at == NOW + timedelta(seconds=120)
    assert rollout.baseline_ref == "eval:baseline-v1"
    assert rollout.rollback_condition == "f1_drop>0.02"
    assert rollout.manifest_id == v2.manifest_id
    assert rollout.previous_manifest_id == v1.manifest_id
    assert rollout.state == RolloutState.OBSERVING
    assert [s.value for s in RolloutState] == [
        "observing",
        "completed",
        "paused",
        "rolled_back",
        "auto_stopped",
    ]
    with pytest.raises(ValidationError):
        ReleaseRollout(**{**rollout.model_dump(), "traffic_percent": 0})
    with pytest.raises(ValidationError):
        ReleaseRollout(**{**rollout.model_dump(), "baseline_ref": ""})


def test_impact_report_and_pin_contract() -> None:
    """合同：影响分析逐 Agent 输出封闭状态；运行固定记录 manifest 摘要。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    v1, _ = _published(service, _manifest("1.0.0"))
    v2, _ = _published(service, _manifest("2.0.0"))
    service.opt_in_agent(TENANT, "agent-a", "workflow", "main", v1.manifest_id, now=NOW)
    report = service.analyze_impact(TENANT, v2.manifest_id)
    assert report.tenant_id == TENANT and report.manifest_id == v2.manifest_id
    assert report.resource_kind == "workflow" and report.resource_key == "main"
    assert report.candidate_version == "2.0.0" and report.opt_in_required is True
    assert [agent.agent_key for agent in report.agents] == ["agent-a"]
    assert report.agents[0].status in {
        "already_active",
        "unchanged_requires_opt_in",
        "rollout_in_progress",
        "unsubscribed_no_effect",
    }
    run_id = uuid4()
    pinned = service.pin_for_run(TENANT, run_id, "agent-a", "workflow", "main", now=NOW)
    assert pinned.manifest_id == v1.manifest_id
    resolved = service.resolve_for_run(TENANT, run_id, "workflow", "main")
    assert resolved.content_digest == pinned.content_digest
    assert service._run_pins[(TENANT, run_id, "workflow", "main")].manifest_digest == (
        pinned.content_digest
    )


def test_typed_error_problem_contract_fields() -> None:
    """合同：错误 problem 稳定字段 code/message/retryable/details/correlation_id。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    error = ReleaseError(
        ErrorCode.VERSION_CONFLICT,
        "依赖缺失: model/llm@1.0.0",
        details=[{"type": "dependency", "message": "missing"}],
        correlation_id="cid-contract",
    )
    assert error.retryable is False
    problem = error.to_problem()
    assert set(problem) == {"code", "message", "retryable", "details", "correlation_id"}
    assert problem["code"] == "VERSION_CONFLICT"
    assert problem["retryable"] is False
    assert problem["correlation_id"] == "cid-contract"
    assert problem["details"][-1] == {
        "type": "correlation_id",
        "message": "cid-contract",
    }
    retryable_error = ReleaseError(ErrorCode.DEPENDENCY_UNAVAILABLE, "临时不可用")
    assert retryable_error.retryable is True
    assert len(retryable_error.correlation_id) == 32
    assert retryable_error.to_problem()["correlation_id"] == retryable_error.correlation_id
