"""DS-0058 STEP-036 WP-018 R3 终验（源 DS-0048/DS-0043）· CONTRACT 轨：M04-FUNC。

A16 独立编写，依据冻结规格 M04-R01 与 specs/contracts/05 的联合发布合同：
草稿→验证→审批→发布→暂停/撤销；发布解析全部传递依赖、hash、匹配 schema 与
能力，原子切换绑定；Agent/工作流/节点工具/提示词/知识 generation/策略/
评测口径/模型可用版本一并固定；安全停用实时生效；回滚仅合法版本；
逐 Agent 灰度与独立影响分析。期望值来自冻结规格而非 A13 自测。
"""
import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases import (
    ActiveBinding,
    AgentBinding,
    AgentImpact,
    ConfigRevision,
    ImpactReport,
    ReleaseError,
    ReleaseManifest,
    ReleaseRollout,
    ReleaseService,
    ReleaseState,
    RolloutState,
    closure_digest,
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

pytestmark = pytest.mark.contract


def _published(
    service: ReleaseService,
    tenant,
    *,
    kind: str = "workflow",
    key: str = "verify-contract-main",
    version: str = "1.0.0",
    deps=(),
    **extra: object,
) -> ReleaseManifest:
    """发布一份合同轨夹具清单并返回 PUBLISHED 清单。

    参数:
        service: 发布服务。
        tenant: 租户主键。
        key/version: 资源键与版本。
        deps: 直接依赖元组。
        extra: 追加到 ReleaseManifest 的扩展字段。
    返回:
        ReleaseManifest: 发布后的清单。
    """
    manifest = make_manifest(
        tenant, kind=kind, key=key, version=version, deps=tuple(deps), **extra
    )
    published, _binding = publish_manifest(service, manifest)
    return published


def _publish_config(service: ReleaseService, tenant, revision: int = 1, key: str | None = None):
    """登记并发布一份合法配置 revision，返回发布后的 ConfigRevision。

    参数:
        service: 发布服务。
        tenant: 租户主键。
        revision: revision 序号。
        key: 配置键；None 时使用默认验证键。
    返回:
        ConfigRevision: 已发布 revision。
    """
    schema = service.register_config_schema(tenant, make_schema())
    saved = service.save_config_revision(
        make_config_revision(tenant, revision=revision, config_key=key or "verify-config")
    )
    validated = service.validate_config_revision(
        saved.revision_id, schema.schema_id, schema.version
    )
    approved = service.approve_config_revision(
        validated.revision_id, VERIFY_APPROVER, None, VERIFY_NOW
    )
    service.publish_config_revision(approved.revision_id, now=VERIFY_NOW)
    return service.get_config_revision(saved.revision_id)


def test_m04_func_manifest_lifecycle_atomic_binding_and_illegal_transitions() -> None:
    """M04-FUNC：草稿→验证→审批→发布→暂停/恢复/撤销全状态机与原子绑定。

    独立断言每个状态的返回对象字段、row_version 递增、绑定摘要等于清单
    内容摘要、未发布前无绑定，以及非法转换的冻结错误码。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    key = "verify-contract-main"
    schema = service.register_config_schema(tenant, make_schema(with_capabilities=True))
    assert {state.value for state in ReleaseState} == {
        "draft",
        "validated",
        "approved",
        "published",
        "suspended",
        "revoked",
    }

    manifest = make_manifest(
        tenant,
        key=key,
        config={
            "display_name": "Contract Agent",
            "max_steps": 3,
            "mode": "strict",
            "labels": ["contract"],
            "nested": {"node": "n07"},
        },
        schema_ref=schema.schema_ref(),
        capabilities=("verify-config-v1",),
    )
    saved = service.save(manifest)
    assert saved.state == ReleaseState.DRAFT
    assert saved.row_version == 1
    assert saved.content_digest == saved.compute_digest()
    assert saved.pinned_closure == ()
    assert saved.closure_digest == ""
    assert saved.approved_by is None
    assert saved.approved_digest is None
    assert service.get_active_binding(tenant, "workflow", key) is None

    with pytest.raises(ReleaseError) as exc_approve:
        service.approve(saved.manifest_id, VERIFY_APPROVER, None, VERIFY_NOW)
    assert exc_approve.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_publish:
        service.publish(saved.manifest_id, now=VERIFY_NOW)
    assert exc_publish.value.code == ErrorCode.APPROVAL_REQUIRED
    with pytest.raises(ReleaseError) as exc_suspend:
        service.suspend(saved.manifest_id)
    assert exc_suspend.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_resume:
        service.resume(saved.manifest_id)
    assert exc_resume.value.code == ErrorCode.VERSION_CONFLICT

    validated = service.validate(
        saved.manifest_id, expected_major=1, schema=schema
    )
    assert validated.state == ReleaseState.VALIDATED
    assert validated.row_version == 2
    assert validated.content_digest == validated.compute_digest()
    assert validated.pinned_closure == ()
    assert validated.closure_digest == closure_digest(())

    expires_at = VERIFY_NOW + timedelta(minutes=30)
    approved = service.approve(
        validated.manifest_id, VERIFY_APPROVER, expires_at, VERIFY_NOW
    )
    assert approved.state == ReleaseState.APPROVED
    assert approved.row_version == 3
    assert approved.approved_by == VERIFY_APPROVER
    assert approved.approved_digest == approved.content_digest
    assert approved.approved_at == VERIFY_NOW
    assert approved.approval_expires_at == expires_at

    binding = service.publish(
        approved.manifest_id, expected_row_version=0, now=VERIFY_NOW
    )
    assert isinstance(binding, ActiveBinding)
    assert binding.tenant_id == tenant
    assert binding.resource_kind == "workflow"
    assert binding.resource_key == key
    assert binding.manifest_id == approved.manifest_id
    assert binding.manifest_digest == approved.content_digest
    assert binding.row_version == 1
    published = service.get(approved.manifest_id)
    assert published.state == ReleaseState.PUBLISHED
    assert published.row_version == 4
    assert service.resolve_active(tenant, "workflow", key).manifest_id == binding.manifest_id

    suspended = service.suspend(published.manifest_id)
    assert suspended.state == ReleaseState.SUSPENDED
    assert suspended.row_version == 5
    with pytest.raises(ReleaseError) as exc_live:
        service.resolve_active(tenant, "workflow", key)
    assert exc_live.value.code == ErrorCode.VERSION_CONFLICT
    resumed = service.resume(suspended.manifest_id)
    assert resumed.state == ReleaseState.PUBLISHED
    assert resumed.row_version == 6
    assert service.resolve_active(tenant, "workflow", key).manifest_id == published.manifest_id

    revoked = service.revoke(resumed.manifest_id)
    assert revoked.state == ReleaseState.REVOKED
    assert revoked.row_version == 7
    with pytest.raises(ReleaseError) as exc_revoked:
        service.resolve_active(tenant, "workflow", key)
    assert exc_revoked.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_resume_revoked:
        service.resume(revoked.manifest_id)
    assert exc_resume_revoked.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_suspend_revoked:
        service.suspend(revoked.manifest_id)
    assert exc_suspend_revoked.value.code == ErrorCode.VERSION_CONFLICT


def test_m04_func_closure_hash_schema_capability_and_digest_sensitivity() -> None:
    """M04-FUNC：传递闭包固定版本/hash；schema 与能力匹配；内容摘要敏感。

    构造 model_profile←prompt_revision←workflow 链，验证 pinned_closure 含
    全部传递依赖的精确版本/清单 ID/内容摘要、closure_digest 一致；逐项改
    config/依赖/能力/schema_ref/pinned_closure 都改变 compute_digest。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    schema = service.register_config_schema(tenant, make_schema(with_capabilities=True))
    service.register_config_schema(tenant, make_open_schema("a16-model-api", "2"))
    service.register_config_schema(tenant, make_open_schema("a16-prompt", "1"))

    model = _published(
        service,
        tenant,
        kind="model_profile",
        key="verify-contract-model",
        version="1.2.0",
        schema_ref="a16-model-api@2",
        capabilities=("chat", "tool-call"),
    )
    prompt = _published(
        service,
        tenant,
        kind="prompt_revision",
        key="verify-contract-prompt",
        deps=(
            make_dependency(
                "verify-contract-model",
                "1.2.0",
                kind="model_profile",
                compatible_major=1,
                required_schema="a16-model-api@2",
                required_capabilities=("chat",),
            ),
        ),
        schema_ref="a16-prompt@1",
        capabilities=("prompt-v1",),
    )

    root_manifest = make_manifest(
        tenant,
        key="verify-contract-closure",
        deps=(
            make_dependency(
                "verify-contract-prompt",
                required_schema="a16-prompt@1",
                required_capabilities=("prompt-v1",),
                compatible_major=1,
                kind="prompt_revision",
            ),
        ),
        required_capabilities=("prompt-v1",),
        schema_ref=schema.schema_ref(),
        capabilities=("verify-config-v1",),
        config={
            "display_name": "Closure Agent",
            "max_steps": 2,
            "mode": "balanced",
            "labels": ["a", "b"],
            "nested": {"kb_ref": "kb-gen-7"},
        },
    )
    saved = service.save(root_manifest)
    validated = service.validate(saved.manifest_id, schema=schema)
    approved = service.approve(validated.manifest_id, VERIFY_APPROVER, None, VERIFY_NOW)
    service.publish(approved.manifest_id, now=VERIFY_NOW)
    published = service.get(approved.manifest_id)

    pinned = published.pinned_closure
    by_kind = {item.resource_kind: item for item in pinned}
    assert set(by_kind) == {"model_profile", "prompt_revision"}
    assert by_kind["model_profile"].manifest_id == model.manifest_id
    assert by_kind["model_profile"].version == "1.2.0"
    assert by_kind["model_profile"].content_digest == model.content_digest
    assert by_kind["prompt_revision"].manifest_id == prompt.manifest_id
    assert by_kind["prompt_revision"].version == "1.0.0"
    assert by_kind["prompt_revision"].content_digest == prompt.content_digest
    assert published.closure_digest == closure_digest(pinned)
    assert published.content_digest == published.compute_digest()
    assert len(published.content_digest) == 64

    base_digest = published.compute_digest()
    assert (
        published.model_copy(update={"config": {**published.config, "max_steps": 9}})
        .compute_digest()
        != base_digest
    )
    assert (
        published.model_copy(
            update={"dependencies": ()}
        ).compute_digest()
        != base_digest
    )
    assert (
        published.model_copy(update={"capabilities": ("other",)}).compute_digest()
        != base_digest
    )
    assert (
        published.model_copy(update={"schema_ref": "a16-other@9"}).compute_digest()
        != base_digest
    )
    assert (
        published.model_copy(update={"pinned_closure": ()}).compute_digest()
        != base_digest
    )

    # 依赖的 schema/能力不匹配必须拒发（不产生假成功）。
    bad = service.save(
        make_manifest(
            tenant,
            key="verify-contract-bad-dep",
            deps=(
                make_dependency(
                    "verify-contract-prompt",
                    required_schema="a16-prompt@9",
                    required_capabilities=("prompt-v2",),
                ),
            ),
        )
    )
    with pytest.raises(ReleaseError) as exc_bad:
        service.validate(bad.manifest_id)
    assert exc_bad.value.code == ErrorCode.VERSION_CONFLICT
    assert service.get(bad.manifest_id).state == ReleaseState.DRAFT


def test_m04_func_config_schema_revision_contract_and_capability_matching() -> None:
    """M04-FUNC：ConfigRevision 全生命周期字段/摘要/schema 绑定与能力匹配。

    独立断言 schema 不可变摘要、revision 不可变身份、schema_digest 绑定、
    合规配置正向通过、缺能力/类型错误拒绝、白名单覆盖返回新字典。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    schema = service.register_config_schema(tenant, make_schema(with_capabilities=True))
    assert schema.schema_ref() == "a16-verify-agent-config@1"
    assert len(schema.compute_digest()) == 64
    assert (
        schema.model_copy(update={"allow_extra_fields": True}).compute_digest()
        != schema.compute_digest()
    )

    revision = service.save_config_revision(make_config_revision(tenant))
    validated_revision = service.validate_config_revision(
        revision.revision_id, schema.schema_id, schema.version
    )
    approved_revision = service.approve_config_revision(
        validated_revision.revision_id, VERIFY_APPROVER, None, VERIFY_NOW
    )
    service.publish_config_revision(approved_revision.revision_id, now=VERIFY_NOW)
    revision = service.get_config_revision(revision.revision_id)
    assert isinstance(revision, ConfigRevision)
    assert revision.state == ReleaseState.PUBLISHED
    assert revision.schema_id == schema.schema_id
    assert revision.schema_version == schema.version
    assert revision.schema_digest == schema.compute_digest()
    assert revision.content_digest == revision.compute_digest()
    assert revision.approved_by == VERIFY_APPROVER
    assert revision.row_version == 4
    assert service.resolve_config(tenant, "verify-config").revision_id == revision.revision_id

    # 清单验证：schema 所需能力可由清单自身提供（正向）；缺失则拒绝。
    ok = service.save(
        make_manifest(
            tenant,
            key="verify-contract-cap-ok",
            config=dict(revision.config),
            schema_ref=schema.schema_ref(),
            capabilities=("verify-config-v1",),
        )
    )
    assert service.validate(ok.manifest_id, schema=schema).state == ReleaseState.VALIDATED
    missing_cap = service.save(
        make_manifest(
            tenant,
            key="verify-contract-cap-missing",
            config=dict(revision.config),
            schema_ref=schema.schema_ref(),
        )
    )
    with pytest.raises(ReleaseError) as exc_cap:
        service.validate(missing_cap.manifest_id, schema=schema)
    assert exc_cap.value.code == ErrorCode.VERSION_CONFLICT
    assert "能力" in exc_cap.value.message
    assert service.get(missing_cap.manifest_id).state == ReleaseState.DRAFT

    base = dict(revision.config)
    overrides = service.validate_local_overrides(
        tenant, schema.schema_id, schema.version, {"display_name": "Localized"}
    )
    assert overrides == {"display_name": "Localized"}
    merged = service.apply_local_overrides(
        tenant, schema.schema_id, schema.version, base, {"display_name": "Localized"}
    )
    assert merged == {**base, "display_name": "Localized"}
    assert merged is not base
    assert base["display_name"] == revision.config["display_name"]


def test_m04_func_rollout_explicit_fields_and_independent_impact_report() -> None:
    """M04-FUNC：逐 Agent 灰度必备字段与独立影响分析（四类状态）。

    断言 ReleaseRollout 必填字段/观察期/状态集合、每个 Agent 的独立结论、
    agent 维度状态互不覆盖、以及未订阅 Agent 不继承共享升级。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    key = "verify-contract-rollout"
    assert {state.value for state in RolloutState} == {
        "observing",
        "completed",
        "paused",
        "rolled_back",
        "auto_stopped",
    }
    v1 = _published(service, tenant, key=key, version="1.0.0")
    v2 = _published(service, tenant, key=key, version="2.0.0")

    service.opt_in_agent(tenant, "agent-a", "workflow", key, v1.manifest_id, now=VERIFY_NOW)
    service.opt_in_agent(tenant, "agent-b", "workflow", key, v1.manifest_id, now=VERIFY_NOW)
    service.opt_in_agent(tenant, "agent-d", "workflow", key, v1.manifest_id, now=VERIFY_NOW)
    service.opt_in_agent(tenant, "agent-c", "workflow", key, v2.manifest_id, now=VERIFY_NOW)

    report = service.analyze_impact(tenant, v2.manifest_id)
    assert isinstance(report, ImpactReport)
    assert report.tenant_id == tenant
    assert report.manifest_id == v2.manifest_id
    assert report.resource_kind == "workflow"
    assert report.resource_key == key
    assert report.candidate_version == "2.0.0"
    assert report.opt_in_required is True
    statuses = {agent.agent_key: agent.status for agent in report.agents}
    assert statuses == {
        "agent-a": "unchanged_requires_opt_in",
        "agent-b": "unchanged_requires_opt_in",
        "agent-c": "already_active",
        "agent-d": "unchanged_requires_opt_in",
    }
    for agent in report.agents:
        assert isinstance(agent, AgentImpact)
        assert agent.current_manifest_id is not None
        if agent.agent_key == "agent-c":
            assert agent.current_version == "2.0.0"
        else:
            assert agent.current_version == "1.0.0"
    report_by_agent = {agent.agent_key: agent for agent in report.agents}
    single = service.analyze_impact_for_agent(
        tenant, "agent-a", "workflow", key, v2.manifest_id
    )
    assert single == report_by_agent["agent-a"]
    never = service.analyze_impact_for_agent(
        tenant, "agent-never", "workflow", key, v2.manifest_id
    )
    assert never.status == "unsubscribed_no_effect"
    assert never.current_manifest_id is None
    assert never.current_version is None

    rollout = service.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=35,
        observation_seconds=90,
        baseline_ref="eval:a16-contract-v1",
        rollback_condition="regression>0.01",
        now=VERIFY_NOW,
    )
    assert isinstance(rollout, ReleaseRollout)
    assert rollout.tenant_id == tenant
    assert rollout.agent_key == "agent-a"
    assert rollout.resource_kind == "workflow"
    assert rollout.resource_key == key
    assert rollout.manifest_id == v2.manifest_id
    assert rollout.previous_manifest_id == v1.manifest_id
    assert rollout.previous_binding_row_version == 1
    assert rollout.traffic_percent == 35
    assert rollout.observation_seconds == 90
    assert rollout.baseline_ref == "eval:a16-contract-v1"
    assert rollout.rollback_condition == "regression>0.01"
    assert rollout.state == RolloutState.OBSERVING
    assert rollout.started_at == VERIFY_NOW
    assert rollout.observation_ends_at == VERIFY_NOW + timedelta(seconds=90)
    assert rollout.row_version == 1

    # 进入灰度只影响 agent-a 的结论，其他 Agent 的独立结论保持不变。
    report2 = service.analyze_impact(tenant, v2.manifest_id)
    by_key = {agent.agent_key: agent for agent in report2.agents}
    assert by_key["agent-a"].status == "rollout_in_progress"
    assert by_key["agent-a"].rollout_id == rollout.rollout_id
    assert by_key["agent-b"].status == "unchanged_requires_opt_in"
    assert by_key["agent-c"].status == "already_active"
    assert by_key["agent-d"].status == "unchanged_requires_opt_in"

    # 暂停期间同样标记为 rollout_in_progress（未结束）。
    paused = service.pause_rollout(
        rollout.rollout_id, expected_row_version=rollout.row_version
    )
    assert paused.state == RolloutState.PAUSED
    assert (
        service.analyze_impact_for_agent(
            tenant, "agent-a", "workflow", key, v2.manifest_id
        ).status
        == "rollout_in_progress"
    )
    resumed = service.resume_rollout(paused.rollout_id, now=VERIFY_NOW + timedelta(seconds=1))
    assert resumed.state == RolloutState.OBSERVING
    done = service.complete_rollout(
        resumed.rollout_id, now=VERIFY_NOW + timedelta(seconds=91)
    )
    assert isinstance(done, AgentBinding)
    assert done.manifest_id == v2.manifest_id
    assert done.row_version == 2
    report3 = service.analyze_impact(tenant, v2.manifest_id)
    by_key3 = {agent.agent_key: agent for agent in report3.agents}
    assert by_key3["agent-a"].status == "already_active"
    assert by_key3["agent-b"].status == "unchanged_requires_opt_in"
    assert by_key3["agent-d"].status == "unchanged_requires_opt_in"

    # 仅显式 opt-in 的 agent-b 切换；agent-d 不受影响。
    service.opt_in_agent(tenant, "agent-b", "workflow", key, v2.manifest_id, now=VERIFY_NOW)
    report4 = service.analyze_impact(tenant, v2.manifest_id)
    by_key4 = {agent.agent_key: agent for agent in report4.agents}
    assert by_key4["agent-b"].status == "already_active"
    assert by_key4["agent-d"].status == "unchanged_requires_opt_in"
    assert (
        service.resolve_for_agent(tenant, "agent-d", "workflow", key).manifest_id
        == v1.manifest_id
    )
    with pytest.raises(ReleaseError) as exc_unsub:
        service.resolve_for_agent(tenant, "agent-never", "workflow", key)
    assert exc_unsub.value.code == ErrorCode.VERSION_CONFLICT

    other_tenant = make_tenant()
    with pytest.raises(ReleaseError) as exc_tenant:
        service.analyze_impact(other_tenant, v2.manifest_id)
    assert exc_tenant.value.code == ErrorCode.VERSION_CONFLICT


def test_m04_func_rollback_only_switches_to_legal_published_versions() -> None:
    """M04-FUNC：清单/Agent/配置回滚仅切到仍合法的已发布版本。

    草稿/暂停/撤销目标分别以 VERSION_CONFLICT/REVOKED 拒绝，失败不改绑定；
    合法回滚只切绑定并返回与目标 digest 一致的结果。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    key = "verify-contract-rollback"
    v1 = _published(service, tenant, key=key, version="1.0.0")
    v2 = _published(service, tenant, key=key, version="2.0.0")
    draft = service.save(make_manifest(tenant, key=key, version="3.0.0"))
    v4 = _published(service, tenant, key=key, version="4.0.0")
    service.suspend(v4.manifest_id)
    v5 = _published(service, tenant, key=key, version="5.0.0")
    service.revoke(v5.manifest_id)
    before = service.get_active_binding(tenant, "workflow", key)
    assert before is not None
    assert before.manifest_id == v5.manifest_id
    assert before.row_version == 4

    illegal = (
        ("3.0.0", ErrorCode.VERSION_CONFLICT),
        ("4.0.0", ErrorCode.VERSION_CONFLICT),
        ("5.0.0", ErrorCode.REVOKED),
        ("9.9.9", ErrorCode.VERSION_CONFLICT),
    )
    for version, code in illegal:
        with pytest.raises(ReleaseError) as exc:
            service.rollback(tenant, "workflow", key, version)
        assert exc.value.code == code, version
        unchanged = service.get_active_binding(tenant, "workflow", key)
        assert unchanged is not None
        assert unchanged.row_version == 4
        assert unchanged.manifest_id == v5.manifest_id

    rolled = service.rollback(
        tenant, "workflow", key, "1.0.0", expected_row_version=4, now=VERIFY_NOW
    )
    assert rolled.manifest_id == v1.manifest_id
    assert rolled.manifest_digest == v1.content_digest
    assert rolled.row_version == 5
    assert service.resolve_active(tenant, "workflow", key).manifest_id == v1.manifest_id

    agent = "verify-contract-rollback-agent"
    service.opt_in_agent(tenant, agent, "workflow", key, v2.manifest_id, now=VERIFY_NOW)
    with pytest.raises(ReleaseError) as exc_agent_draft:
        service.rollback_agent(tenant, agent, "workflow", key, "3.0.0")
    assert exc_agent_draft.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_agent_revoked:
        service.rollback_agent(tenant, agent, "workflow", key, "5.0.0")
    assert exc_agent_revoked.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_agent_suspended:
        service.rollback_agent(tenant, agent, "workflow", key, "4.0.0")
    assert exc_agent_suspended.value.code == ErrorCode.VERSION_CONFLICT
    agent_rolled = service.rollback_agent(tenant, agent, "workflow", key, "1.0.0")
    assert agent_rolled.manifest_id == v1.manifest_id
    assert agent_rolled.manifest_digest == v1.content_digest
    assert agent_rolled.row_version == 2
    assert (
        service.resolve_for_agent(tenant, agent, "workflow", key).manifest_id
        == v1.manifest_id
    )

    r1 = _publish_config(service, tenant, revision=1, key="verify-contract-cfg")
    _publish_config(service, tenant, revision=2, key="verify-contract-cfg")
    schema = service.register_config_schema(tenant, make_schema())
    r3 = service.save_config_revision(
        make_config_revision(tenant, revision=3, config_key="verify-contract-cfg")
    )
    r4 = _publish_config(service, tenant, revision=4, key="verify-contract-cfg")
    service.revoke_config_revision(r4.revision_id)
    assert service.get_config_revision(r4.revision_id).state == ReleaseState.REVOKED
    with pytest.raises(ReleaseError) as exc_cfg_draft:
        service.rollback_config(tenant, "verify-contract-cfg", 3)
    assert exc_cfg_draft.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc_cfg_revoked:
        service.rollback_config(tenant, "verify-contract-cfg", 4)
    assert exc_cfg_revoked.value.code == ErrorCode.REVOKED
    cfg_rolled = service.rollback_config(tenant, "verify-contract-cfg", 1)
    assert cfg_rolled.revision_id == r1.revision_id
    assert cfg_rolled.revision_digest == r1.content_digest
    assert service.resolve_config(tenant, "verify-contract-cfg").revision_id == r1.revision_id
    _ = (draft, r3, schema)


def test_m04_func_typed_problem_error_contract_fields_and_correlation() -> None:
    """M04-FUNC：TypedError/DomainError 必含冻结错误码、可重试性与关联 ID。

    独立触发 APPROVAL_REQUIRED/VERSION_CONFLICT/MODEL_SCHEMA_INVALID/
    ACL_DENIED/REVOKED，逐项断言 problem 字段集与 correlation_id 透传，
    message/details 可诊断但不含堆栈。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    collected: list[tuple[ReleaseError, str, ErrorCode]] = []

    draft = service.save(make_manifest(tenant, key="verify-err-approval"))
    with pytest.raises(ReleaseError) as exc_approval:
        service.publish(
            draft.manifest_id, now=VERIFY_NOW, correlation_id="a16-err-approval"
        )
    collected.append((exc_approval.value, "a16-err-approval", ErrorCode.APPROVAL_REQUIRED))

    missing = service.save(
        make_manifest(
            tenant,
            key="verify-err-missing",
            deps=(make_dependency("verify-err-absent"),),
        )
    )
    with pytest.raises(ReleaseError) as exc_missing:
        service.validate(
            missing.manifest_id, correlation_id="a16-err-missing"
        )
    collected.append((exc_missing.value, "a16-err-missing", ErrorCode.VERSION_CONFLICT))

    schema = service.register_config_schema(tenant, make_schema())
    bad_revision = service.save_config_revision(
        make_config_revision(
            tenant,
            revision=1,
            config_key="verify-err-config",
            config={"display_name": "x", "max_steps": "four"},
        )
    )
    with pytest.raises(ReleaseError) as exc_schema:
        service.validate_config_revision(
            bad_revision.revision_id,
            schema.schema_id,
            schema.version,
            correlation_id="a16-err-schema",
        )
    collected.append((exc_schema.value, "a16-err-schema", ErrorCode.MODEL_SCHEMA_INVALID))

    with pytest.raises(ReleaseError) as exc_acl:
        service.validate_local_overrides(
            tenant,
            schema.schema_id,
            schema.version,
            {"budget": 999},
            correlation_id="a16-err-acl",
        )
    collected.append((exc_acl.value, "a16-err-acl", ErrorCode.ACL_DENIED))

    revoked_manifest = _published(service, tenant, key="verify-err-revoked")
    service.revoke(revoked_manifest.manifest_id)
    with pytest.raises(ReleaseError) as exc_revoked:
        service.resolve_active(
            tenant, "workflow", "verify-err-revoked", correlation_id="a16-err-revoked"
        )
    collected.append((exc_revoked.value, "a16-err-revoked", ErrorCode.REVOKED))

    for error, correlation_id, expected_code in collected:
        assert isinstance(error, DomainError)
        assert isinstance(error.code, ErrorCode)
        assert error.code == expected_code
        assert error.retryable is False
        assert error.correlation_id == correlation_id
        assert error.message and "Traceback" not in error.message
        problem = error.to_problem()
        assert set(problem) == {
            "code",
            "message",
            "retryable",
            "details",
            "correlation_id",
        }
        assert problem["code"] == expected_code.value
        assert isinstance(problem["code"], str)
        assert problem["retryable"] is False
        assert problem["correlation_id"] == correlation_id
        assert isinstance(problem["details"], list)
        for detail in problem["details"]:
            assert set(detail) == {"type", "message"}
        assert any(
            detail["type"] == "correlation_id" and detail["message"] == correlation_id
            for detail in problem["details"]
        )


def test_m04_func_safety_stop_is_realtime_even_for_pinned_and_agent_resolution() -> None:
    """M04-FUNC：安全停用实时生效，不因固定版本或 Agent 绑定而恢复权限。

    发布 v1 后显式 opt-in 并固定运行；撤销 v1 后 resolve_for_run /
    resolve_for_agent / resolve_active 立即 REVOKED，且不可恢复、不可复用。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    v1 = _published(service, tenant, key="verify-contract-revoke")
    agent = "verify-contract-revoke-agent"
    service.opt_in_agent(
        tenant, agent, "workflow", "verify-contract-revoke", v1.manifest_id,
        now=VERIFY_NOW,
    )
    run_id = uuid4()
    assert (
        service.pin_for_run(
            tenant, run_id, agent, "workflow", "verify-contract-revoke",
            now=VERIFY_NOW,
        ).manifest_id
        == v1.manifest_id
    )
    assert (
        service.resolve_for_run(
            tenant, run_id, "workflow", "verify-contract-revoke"
        ).manifest_id
        == v1.manifest_id
    )

    revoked = service.revoke(v1.manifest_id)
    assert revoked.state == ReleaseState.REVOKED
    assert service.get(v1.manifest_id).state == ReleaseState.REVOKED
    for call in (
        lambda: service.resolve_for_run(
            tenant, run_id, "workflow", "verify-contract-revoke"
        ),
        lambda: service.resolve_for_agent(
            tenant, agent, "workflow", "verify-contract-revoke"
        ),
        lambda: service.resolve_active(
            tenant, "workflow", "verify-contract-revoke"
        ),
        lambda: service.opt_in_agent(
            tenant, agent, "workflow", "verify-contract-revoke", v1.manifest_id,
            now=VERIFY_NOW,
        ),
        lambda: service.rollback(
            tenant, "workflow", "verify-contract-revoke", "1.0.0",
            now=VERIFY_NOW,
        ),
    ):
        with pytest.raises(ReleaseError) as exc:
            call()
        assert exc.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_resume:
        service.resume(v1.manifest_id)
    assert exc_resume.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc_reuse:
        service.save(make_manifest(tenant, key="verify-contract-revoke", version="1.0.0"))
    assert exc_reuse.value.code == ErrorCode.VERSION_CONFLICT
