"""WP-018 离线单测：逐 Agent 灰度、独立影响分析、在途固定与权限活检。

覆盖 M04-R01/R02 的灰度与固定版本行为（无网络/无外部服务）：
- 共享升级不自动影响未订阅 Agent；显式 opt-in 才切换；
- 灰度流量确定性分桶、观察期未满不得扩量、暂停/恢复/取消/基准回归自动停止；
- 在途运行固定旧版本不漂移，但撤销/暂停/依赖撤销/实时权限活检立即生效；
- 影响分析逐 Agent 独立结论；CAS 与回滚只允许合法已发布版本。
"""

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases import (
    ManifestDependency,
    ReleaseError,
    ReleaseManifest,
    ReleaseRollout,
    ReleaseService,
    ReleaseState,
    RolloutState,
)

pytestmark = pytest.mark.unit

TENANT = UUID("10000000-0000-0000-0000-000000000018")
OTHER_TENANT = UUID("20000000-0000-0000-0000-000000000018")
APPROVER = uuid4()
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
KIND = "workflow"
KEY = "wf"


def _dep(key: str, version: str = "1.0.0") -> ManifestDependency:
    """构造默认 model 资源的精确版本依赖。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ManifestDependency(resource_kind="model", resource_key=key, required_version=version)


def _manifest(version: str = "1.0.0", key: str = KEY, config: dict | None = None):
    """构造工作流清单（默认无依赖，可附加依赖与配置）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ReleaseManifest(
        tenant_id=TENANT,
        resource_kind=KIND,
        resource_key=key,
        version=version,
        config=config if config is not None else {"nodes": ["n01"]},
    )


def _publish(service: ReleaseService, version: str = "1.0.0", key: str = KEY):
    """保存→验证→审批→发布并返回 PUBLISHED 清单。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    saved = service.save(_manifest(version, key))
    validated = service.validate(saved.manifest_id)
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    service.publish(approved.manifest_id, now=NOW)
    return service.get(approved.manifest_id)


def _agent_version(service: ReleaseService, agent: str = "agent-a", key: str = "k") -> str:
    """解析 Agent 当前有效版本并返回版本号（简化断言）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return service.resolve_for_agent(TENANT, agent, KIND, KEY, traffic_key=key).version


def _bound_service():
    """返回已发布 v1 且 agent-a/agent-b 显式订阅 v1 的服务。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    v1 = _publish(service, "1.0.0")
    service.opt_in_agent(TENANT, "agent-a", KIND, KEY, v1.manifest_id, now=NOW)
    service.opt_in_agent(TENANT, "agent-b", KIND, KEY, v1.manifest_id, now=NOW)
    return service, v1


def test_shared_upgrade_does_not_affect_unsubscribed_agents() -> None:
    """POS/NEG：共享升级只改租户默认；未 opt-in 的已绑定/未订阅 Agent 不变。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service, v1 = _bound_service()
    v2 = _publish(service, "2.0.0")
    # 租户默认已切到 v2，但显式绑定 v1 的 Agent 仍固定 v1。
    assert service.resolve_active(TENANT, KIND, KEY).manifest_id == v2.manifest_id
    assert service.resolve_for_agent(TENANT, "agent-a", KIND, KEY).manifest_id == v1.manifest_id
    assert service.resolve_for_agent(TENANT, "agent-b", KIND, KEY).manifest_id == v1.manifest_id
    # 从未订阅的 Agent 不会自动继承共享版本。
    with pytest.raises(ReleaseError) as exc:
        service.resolve_for_agent(TENANT, "agent-unsubscribed", KIND, KEY)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    # 显式 opt-in 后 agent-b 才切到 v2；agent-a 仍为 v1。
    service.opt_in_agent(TENANT, "agent-b", KIND, KEY, v2.manifest_id, now=NOW)
    assert service.resolve_for_agent(TENANT, "agent-b", KIND, KEY).manifest_id == v2.manifest_id
    assert service.resolve_for_agent(TENANT, "agent-a", KIND, KEY).manifest_id == v1.manifest_id
    # 独立影响分析：a 未 opt-in、b 已活跃、c 未订阅。
    report = service.analyze_impact(TENANT, v2.manifest_id)
    statuses = {impact.agent_key: impact.status for impact in report.agents}
    assert statuses == {
        "agent-a": "unchanged_requires_opt_in",
        "agent-b": "already_active",
    }
    assert report.opt_in_required is True
    unsub = service.analyze_impact_for_agent(TENANT, "agent-c", KIND, KEY, v2.manifest_id)
    assert unsub.status == "unsubscribed_no_effect"
    assert unsub.current_manifest_id is None


def test_opt_in_cas_and_isolation_between_tenants() -> None:
    """NEG：opt-in CAS 过期拒绝；其他租户无法订阅/影响本租户清单。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service, v1 = _bound_service()
    with pytest.raises(ReleaseError) as exc:
        service.opt_in_agent(TENANT, "agent-a", KIND, KEY, v1.manifest_id, expected_row_version=99)
    assert exc.value.code == ErrorCode.STALE_FENCE
    assert service.get_agent_binding(TENANT, "agent-a", KIND, KEY).row_version == 1
    with pytest.raises(ReleaseError) as exc2:
        service.opt_in_agent(OTHER_TENANT, "agent-x", KIND, KEY, v1.manifest_id)
    assert exc2.value.code == ErrorCode.VERSION_CONFLICT
    assert service.get_agent_binding(OTHER_TENANT, "agent-x", KIND, KEY) is None
    with pytest.raises(ReleaseError) as exc3:
        service.analyze_impact(OTHER_TENANT, v1.manifest_id)
    assert exc3.value.code == ErrorCode.VERSION_CONFLICT


def test_rollout_traffic_bucketing_and_completion() -> None:
    """POS：灰度流量分桶确定性、影响分析进行中、观察期后 CAS 完成扩量。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service, v1 = _bound_service()
    v2 = _publish(service, "2.0.0")
    rollout = service.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=50,
        observation_seconds=60,
        baseline_ref="eval:golden-v1",
        rollback_condition="regression_rate>0.01",
        now=NOW,
    )
    assert rollout.state == RolloutState.OBSERVING
    assert rollout.previous_manifest_id == v1.manifest_id
    assert rollout.observation_ends_at == NOW + timedelta(seconds=60)
    assert rollout.baseline_ref == "eval:golden-v1"
    # 确定性分桶：同 traffic_key 结果一致，且 50% 灰度下两版本都出现。
    seen = set()
    details = {}
    for index in range(60):
        manifest = service.resolve_for_agent(
            TENANT, "agent-a", KIND, KEY, traffic_key=f"req-{index}", now=NOW
        )
        seen.add(manifest.version)
        details[f"req-{index}"] = manifest.version
    assert seen == {"1.0.0", "2.0.0"}
    for traffic_key, version in details.items():
        again = service.resolve_for_agent(
            TENANT, "agent-a", KIND, KEY, traffic_key=traffic_key, now=NOW
        )
        assert again.version == version
    # agent-b 不在灰度中，始终 v1。
    assert service.resolve_for_agent(TENANT, "agent-b", KIND, KEY).version == "1.0.0"
    # 影响分析：agent-a 处于灰度中，agent-b 未 opt-in v2。
    report = service.analyze_impact(TENANT, v2.manifest_id)
    by_agent = {impact.agent_key: impact for impact in report.agents}
    assert by_agent["agent-a"].status == "rollout_in_progress"
    assert by_agent["agent-a"].rollout_id == rollout.rollout_id
    assert by_agent["agent-b"].status == "unchanged_requires_opt_in"
    # 观察期未满不得完成。
    with pytest.raises(ReleaseError) as exc:
        service.complete_rollout(rollout.rollout_id, now=NOW + timedelta(seconds=59))
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert "观察期" in exc.value.message
    # expected_row_version 过期拒绝，不产生绑定变化。
    with pytest.raises(ReleaseError) as exc2:
        service.complete_rollout(
            rollout.rollout_id, expected_row_version=99, now=NOW + timedelta(seconds=61)
        )
    assert exc2.value.code == ErrorCode.STALE_FENCE
    assert service.get_agent_binding(TENANT, "agent-a", KIND, KEY).manifest_id == v1.manifest_id
    binding = service.complete_rollout(
        rollout.rollout_id,
        expected_row_version=rollout.row_version,
        now=NOW + timedelta(seconds=61),
    )
    assert binding.manifest_id == v2.manifest_id
    assert binding.row_version == 2
    assert service.get_rollout(rollout.rollout_id).state == RolloutState.COMPLETED
    assert (
        service.resolve_for_agent(
            TENANT, "agent-a", KIND, KEY, traffic_key="any", now=NOW
        ).manifest_id
        == v2.manifest_id
    )


def test_rollout_parameter_validation_and_requires_subscription() -> None:
    """NEG：流量/观察期/基准/回滚条件非法或 Agent 未订阅时拒绝启动灰度。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service, _v1 = _bound_service()
    v2 = _publish(service, "2.0.0")
    invalid = [
        {"traffic_percent": 0, "observation_seconds": 30},
        {"traffic_percent": 101, "observation_seconds": 30},
        {"traffic_percent": 20, "observation_seconds": 0},
        {"traffic_percent": 20, "observation_seconds": 30, "baseline_ref": " "},
        {"traffic_percent": 20, "observation_seconds": 30, "rollback_condition": ""},
    ]
    for index, overrides in enumerate(invalid):
        kwargs = {
            "traffic_percent": 20,
            "observation_seconds": 30,
            "baseline_ref": "eval:v1",
            "rollback_condition": "regress>0",
            **overrides,
        }
        with pytest.raises(ReleaseError) as exc:
            service.start_rollout(v2.manifest_id, "agent-a", now=NOW, **kwargs)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID, index
    with pytest.raises(ReleaseError) as exc2:
        service.start_rollout(
            v2.manifest_id,
            "agent-unsubscribed",
            traffic_percent=20,
            observation_seconds=30,
            baseline_ref="eval:v1",
            rollback_condition="regress>0",
            now=NOW,
        )
    assert exc2.value.code == ErrorCode.VERSION_CONFLICT
    # 当前绑定就是候选 → 拒绝（无条件灰度）。
    with pytest.raises(ReleaseError) as exc3:
        service.start_rollout(
            _v1.manifest_id,
            "agent-a",
            traffic_percent=20,
            observation_seconds=30,
            baseline_ref="eval:v1",
            rollback_condition="regress>0",
            now=NOW,
        )
    assert exc3.value.code == ErrorCode.VERSION_CONFLICT
    assert isinstance(
        service.start_rollout(
            v2.manifest_id,
            "agent-a",
            traffic_percent=20,
            observation_seconds=30,
            baseline_ref="eval:v1",
            rollback_condition="regress>0",
            now=NOW,
        ),
        ReleaseRollout,
    )
    # 同一 Agent 未结束灰度期间不得重复启动或直接改绑。
    with pytest.raises(ReleaseError) as exc4:
        service.start_rollout(
            v2.manifest_id,
            "agent-a",
            traffic_percent=20,
            observation_seconds=30,
            baseline_ref="eval:v1",
            rollback_condition="regress>0",
            now=NOW,
        )
    assert exc4.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc5:
        service.opt_in_agent(TENANT, "agent-a", KIND, KEY, v2.manifest_id, now=NOW)
    assert exc5.value.code == ErrorCode.VERSION_CONFLICT


def test_pause_resume_cancel_and_baseline_auto_stop() -> None:
    """POS/NEG：暂停不分流、恢复/取消、基准失败自动停止并记录回滚状态。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service, v1 = _bound_service()
    v2 = _publish(service, "2.0.0")
    rollout = service.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:v1",
        rollback_condition="regress>0",
        now=NOW,
    )
    assert _agent_version(service) == "2.0.0"
    paused = service.pause_rollout(rollout.rollout_id, expected_row_version=rollout.row_version)
    assert paused.state == RolloutState.PAUSED
    assert _agent_version(service) == "1.0.0"
    resumed = service.resume_rollout(paused.rollout_id, now=NOW + timedelta(seconds=1))
    assert resumed.state == RolloutState.OBSERVING
    assert _agent_version(service) == "2.0.0"
    cancelled = service.cancel_rollout(resumed.rollout_id)
    assert cancelled.state == RolloutState.ROLLED_BACK
    assert _agent_version(service) == "1.0.0"
    with pytest.raises(ReleaseError) as exc:
        service.complete_rollout(cancelled.rollout_id, now=NOW + timedelta(seconds=120))
    assert exc.value.code == ErrorCode.VERSION_CONFLICT

    rollout2 = service.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:v1",
        rollback_condition="regress>0",
        now=NOW,
    )
    assert service.report_baseline_result(rollout2.rollout_id, True).state == RolloutState.OBSERVING
    stopped = service.report_baseline_result(rollout2.rollout_id, False)
    assert stopped.state == RolloutState.AUTO_STOPPED
    assert stopped.rollback_blocked_reason is None
    assert _agent_version(service) == "1.0.0"
    with pytest.raises(ReleaseError):
        service.resume_rollout(stopped.rollout_id)
    assert service.get_agent_binding(TENANT, "agent-a", KIND, KEY).manifest_id == v1.manifest_id


def test_auto_stop_never_restores_revoked_previous_version() -> None:
    """SECURITY 边界：灰度失败时旧版本已撤销 → 记录阻断且解析 REVOKED，绝不恢复。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service, v1 = _bound_service()
    v2 = _publish(service, "2.0.0")
    rollout = service.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:v1",
        rollback_condition="regress>0",
        now=NOW,
    )
    service.revoke(v1.manifest_id)
    stopped = service.report_baseline_result(rollout.rollout_id, False)
    assert stopped.state == RolloutState.AUTO_STOPPED
    assert stopped.rollback_blocked_reason is not None
    assert "撤销" in stopped.rollback_blocked_reason or "失效" in stopped.rollback_blocked_reason
    # AUTO_STOPPED 后回落到已撤销的原绑定 → 实时 REVOKED（不因回滚恢复权限）。
    with pytest.raises(ReleaseError) as exc:
        service.resolve_for_agent(TENANT, "agent-a", KIND, KEY, traffic_key="k")
    assert exc.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc2:
        service.rollback_agent(TENANT, "agent-a", KIND, KEY, "1.0.0")
    assert exc2.value.code == ErrorCode.REVOKED


def test_inflight_run_pin_does_not_drift_but_revocation_wins() -> None:
    """POS/NEG：在途运行固定旧版本不随扩量漂移；撤销仍实时拒绝固定版本。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service, v1 = _bound_service()
    run_old = uuid4()
    pinned = service.pin_for_run(TENANT, run_old, "agent-a", KIND, KEY, traffic_key="k", now=NOW)
    assert pinned.manifest_id == v1.manifest_id
    v2 = _publish(service, "2.0.0")
    rollout = service.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:v1",
        rollback_condition="regress>0",
        now=NOW,
    )
    # 灰度 100% 时新运行固定 v2；旧运行仍 v1。
    run_new = uuid4()
    assert (
        service.pin_for_run(
            TENANT, run_new, "agent-a", KIND, KEY, traffic_key="k", now=NOW
        ).manifest_id
        == v2.manifest_id
    )
    assert service.resolve_for_run(TENANT, run_old, KIND, KEY).manifest_id == v1.manifest_id
    # 完成扩量（Agent 绑定切 v2）后旧运行仍固定 v1。
    service.complete_rollout(rollout.rollout_id, now=NOW + timedelta(seconds=61))
    assert service.resolve_for_agent(TENANT, "agent-a", KIND, KEY).manifest_id == v2.manifest_id
    assert service.resolve_for_run(TENANT, run_old, KIND, KEY).manifest_id == v1.manifest_id
    # 重复 pin 幂等返回首次固定版本（不会漂移到 v2）。
    again = service.pin_for_run(
        TENANT, run_old, "agent-a", KIND, KEY, traffic_key="k", now=NOW + timedelta(hours=1)
    )
    assert again.manifest_id == v1.manifest_id
    # 新运行固定当前 v2。
    run_latest = uuid4()
    assert (
        service.pin_for_run(
            TENANT, run_latest, "agent-a", KIND, KEY, now=NOW + timedelta(hours=1)
        ).manifest_id
        == v2.manifest_id
    )
    # 撤销 v1 → 固定 v1 的旧运行立即 REVOKED；固定 v2 的运行仍可用。
    service.revoke(v1.manifest_id)
    with pytest.raises(ReleaseError) as exc:
        service.resolve_for_run(TENANT, run_old, KIND, KEY)
    assert exc.value.code == ErrorCode.REVOKED
    assert service.resolve_for_run(TENANT, run_new, KIND, KEY).manifest_id == v2.manifest_id
    with pytest.raises(ReleaseError) as exc2:
        service.resolve_for_run(TENANT, uuid4(), KIND, KEY)
    assert exc2.value.code == ErrorCode.VERSION_CONFLICT


def test_authorization_probe_biopsy_is_live_even_for_pinned_run() -> None:
    """SECURITY：实时权限活检优先于固定版本；False/异常 fail-closed。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    gate = {"allowed": True, "calls": 0}

    def probe(tenant_id, resource_kind, resource_key, manifest) -> bool:
        gate["calls"] += 1
        return bool(gate["allowed"])

    service = ReleaseService(clock=FrozenClock(NOW), authorization_probe=probe)
    v1 = _publish(service, "1.0.0")
    service.opt_in_agent(TENANT, "agent-a", KIND, KEY, v1.manifest_id, now=NOW)
    run_id = uuid4()
    service.pin_for_run(TENANT, run_id, "agent-a", KIND, KEY, now=NOW)
    assert gate["calls"] >= 1
    assert service.resolve_for_run(TENANT, run_id, KIND, KEY).manifest_id == v1.manifest_id
    gate["allowed"] = False
    for call in (
        lambda: service.resolve_for_run(TENANT, run_id, KIND, KEY),
        lambda: service.resolve_for_agent(TENANT, "agent-a", KIND, KEY),
        lambda: service.resolve_active(TENANT, KIND, KEY),
    ):
        with pytest.raises(ReleaseError) as exc:
            call()
        assert exc.value.code == ErrorCode.ACL_DENIED
        assert exc.value.retryable is False
    gate["allowed"] = True
    assert service.resolve_for_run(TENANT, run_id, KIND, KEY).manifest_id == v1.manifest_id

    # 活检端口抛 DomainError 原样传播（REVOKED 语义不被改写）。
    mode = {"value": "allow"}

    def raising_probe(tenant_id, resource_kind, resource_key, manifest):
        if mode["value"] == "raise":
            raise DomainError(ErrorCode.REVOKED, "权限已实时撤销")
        if mode["value"] == "broken":
            raise RuntimeError("probe backend unavailable")
        return True

    service2 = ReleaseService(clock=FrozenClock(NOW), authorization_probe=raising_probe)
    v2 = _publish(service2, "1.0.0")
    service2.opt_in_agent(TENANT, "agent-a", KIND, KEY, v2.manifest_id, now=NOW)
    mode["value"] = "raise"
    with pytest.raises(DomainError) as exc2:
        service2.resolve_for_agent(TENANT, "agent-a", KIND, KEY)
    assert exc2.value.code == ErrorCode.REVOKED

    # 活检端口不可用（非 DomainError 异常）→ fail-closed ACL_DENIED。
    mode["value"] = "broken"
    with pytest.raises(ReleaseError) as exc3:
        service2.resolve_for_agent(TENANT, "agent-a", KIND, KEY)
    assert exc3.value.code == ErrorCode.ACL_DENIED
    assert exc3.value.retryable is False


def test_rollback_agent_only_to_legal_published_version() -> None:
    """NEG：逐 Agent 回滚只允许合法已发布目标；灰度期间需先取消。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service, v1 = _bound_service()
    v2 = _publish(service, "2.0.0")
    service.opt_in_agent(TENANT, "agent-a", KIND, KEY, v2.manifest_id, now=NOW)
    draft = service.save(_manifest("3.0.0"))
    with pytest.raises(ReleaseError) as exc:
        service.rollback_agent(TENANT, "agent-a", KIND, KEY, "3.0.0")
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    # 灰度观察中不允许直接回滚。
    rollout = service.start_rollout(
        v1.manifest_id,
        "agent-a",
        traffic_percent=50,
        observation_seconds=30,
        baseline_ref="eval:v2",
        rollback_condition="regress>0",
        now=NOW,
    )
    with pytest.raises(ReleaseError) as exc2:
        service.rollback_agent(TENANT, "agent-a", KIND, KEY, "2.0.0")
    assert exc2.value.code == ErrorCode.VERSION_CONFLICT
    service.cancel_rollout(rollout.rollout_id)
    # 过期 expected_row_version 拒绝覆盖。
    binding = service.get_agent_binding(TENANT, "agent-a", KIND, KEY)
    assert binding is not None
    with pytest.raises(ReleaseError) as exc3:
        service.rollback_agent(
            TENANT, "agent-a", KIND, KEY, "2.0.0", expected_row_version=binding.row_version + 5
        )
    assert exc3.value.code == ErrorCode.STALE_FENCE
    # 合法回滚到仍 PUBLISHED 的 v1：CAS 切换。
    rolled = service.rollback_agent(
        TENANT, "agent-a", KIND, KEY, "1.0.0", expected_row_version=binding.row_version
    )
    assert rolled.manifest_id == v1.manifest_id
    assert rolled.row_version == binding.row_version + 1
    assert service.resolve_for_agent(TENANT, "agent-a", KIND, KEY).manifest_id == v1.manifest_id
    # 暂停后的 v2 不再是合法回滚目标。
    service.suspend(v2.manifest_id)
    with pytest.raises(ReleaseError) as exc4:
        service.rollback_agent(TENANT, "agent-a", KIND, KEY, "2.0.0")
    assert exc4.value.code == ErrorCode.VERSION_CONFLICT
    # 撤销后的 v1 不可回滚恢复。
    service.revoke(v1.manifest_id)
    with pytest.raises(ReleaseError) as exc5:
        service.rollback_agent(TENANT, "agent-a", KIND, KEY, "1.0.0")
    assert exc5.value.code == ErrorCode.REVOKED
    _ = draft
    assert service.get(draft.manifest_id).state == ReleaseState.DRAFT


def test_traffic_bucket_is_stable_pure_function_of_inputs() -> None:
    """合同：流量分桶只依赖 tenant/agent/资源/rollout/key 的 SHA-256 哈希。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    rollout_id = UUID("30000000-0000-0000-0000-000000000018")
    selected = ReleaseService._traffic_selected(
        TENANT, "agent-a", KIND, KEY, rollout_id, "req-1", 50
    )
    digest = hashlib.sha256(
        f"{TENANT}|agent-a|{KIND}|{KEY}|{rollout_id}|req-1".encode()
    ).hexdigest()
    expected = int(digest[:8], 16) % 100 < 50
    assert selected is expected
    assert ReleaseService._traffic_selected(TENANT, "agent-a", KIND, KEY, rollout_id, "x", 100)
