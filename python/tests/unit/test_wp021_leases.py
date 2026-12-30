"""WP-021 租约、稳定副作用键和恢复目标的离线测试。

以固定时刻、虚构标识核验 TC-021-POS 和 TC-021-NEG 的本地算法部分，
进程中断、并发提交与数据库恢复由独立恢复轨实测。
"""

from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.contracts import StepStatus, check_step
from industrial_ai.runtime.task_engine.effects import _confirmed_intent
from industrial_ai.runtime.task_engine.leases import (
    Effect,
    Lease,
    Output,
    check_fence,
    effect_key,
    recovery_target,
    validate_lease,
)

pytestmark = pytest.mark.unit
_NOW = datetime(2027, 2, 3, 10, 30, tzinfo=UTC)
_TENANT, _ROOT, _STEP = UUID(int=1), UUID(int=2), UUID(int=3)


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("canonical_args_hash", "f" * 64),
        ("effect_slot", "other"),
        ("external_idempotency_key", "f" * 64),
        ("intent_ref", None),
        ("effect_status", "committed"),
    ],
)
def test_commit_requires_original_intent(field: str, replacement: str | None) -> None:
    """即使调用者给出原始键，损坏的持久记录也不能变成有效回执。

    分别验证槽位、参数、外部幂等键、意图和状态的变化。
    """
    effect = Effect(slot="local", args_digest="a" * 64, intent_ref=UUID(int=4))
    key = effect_key(_TENANT, _ROOT, _STEP, effect)
    row = {
        "effect_key": key,
        "external_idempotency_key": key,
        "effect_status": "intent",
        "effect_slot": effect.slot,
        "intent_ref": str(effect.intent_ref),
        "canonical_args_hash": effect.args_digest,
    }
    assert _confirmed_intent(_TENANT, _ROOT, _STEP, row, key) == effect
    with pytest.raises(DomainError) as changed:
        _confirmed_intent(_TENANT, _ROOT, _STEP, {**row, field: replacement}, key)
    assert changed.value.code == ErrorCode.VERSION_CONFLICT


def test_lease_effect_and_output_roundtrip() -> None:
    """核验队列 JSON 和 Python 对象互转，时间与标识均有规范表示。

    有效时长及标识长度的上下界都合法，租约和回执不携带业务原文。
    """
    validate_lease("a", 1)
    validate_lease("a" * 128, 3600)
    lease = Lease(
        run_id=_ROOT,
        step_id=_STEP,
        attempt_id=UUID(int=4),
        attempt_no=1,
        fence=1,
        owner="worker-1@node:3",
        expires_at=_NOW.astimezone(timezone(timedelta(hours=8))),
    )
    assert lease.model_dump(mode="json")["expires_at"] == "2027-02-03T10:30:00Z"
    effect = Effect(slot="e" * 64, args_digest="a" * 64, intent_ref=UUID(int=5))
    output = Output(ref=UUID(int=6), digest="b" * 64)
    for model in (lease, effect, output):
        assert type(model).model_validate_json(model.model_dump_json()) == model
        assert type(model).model_validate(model.model_dump(mode="json")) == model


def test_effect_identity_is_stable_and_scoped() -> None:
    """同一逻辑操作换意图记录时保持固定键，其他维度变化都要区分。

    以独立固定向量锁定紧凑 JSON 格式，不能拼接有分隔符歧义的纯文本。
    """
    effect = Effect(slot="notify:owner", args_digest="a" * 64, intent_ref=UUID(int=4))
    expected = "1aa24bde1c0f518f20cd014c267aff1e0a499f5a638def3842a985b75f8a71ac"
    assert effect_key(_TENANT, _ROOT, _STEP, effect) == expected
    other_intent = effect.model_copy(update={"intent_ref": UUID(int=5)})
    assert effect_key(_TENANT, _ROOT, _STEP, other_intent) == expected
    other = UUID(int=9)
    keys = {
        expected,
        effect_key(other, _ROOT, _STEP, effect),
        effect_key(_TENANT, other, _STEP, effect),
        effect_key(_TENANT, _ROOT, other, effect),
        effect_key(_TENANT, _ROOT, _STEP, effect.model_copy(update={"slot": "notify:manager"})),
        effect_key(_TENANT, _ROOT, _STEP, effect.model_copy(update={"args_digest": "b" * 64})),
    }
    assert len(keys) == 6


def test_renewed_lease_uses_authoritative_expiry() -> None:
    """同一尝试成功续期后，旧快照中的到期时间不能覆盖数据库的新到期时间。

    比较以 UTC 绝对时间为准，并测试精确到期边界前一微秒仍可提交。
    """
    lease = Lease(
        run_id=_ROOT,
        step_id=_STEP,
        attempt_id=UUID(int=4),
        attempt_no=2,
        fence=7,
        owner="worker.a",
        expires_at=_NOW - timedelta(seconds=1),
    )
    renewed = (_NOW + timedelta(microseconds=1)).astimezone(timezone(timedelta(hours=-3)))
    check_fence(lease, lease.attempt_id, 7, "worker.a", renewed, _NOW)
    with pytest.raises(DomainError) as caught:
        check_fence(lease, lease.attempt_id, 7, "worker.a", renewed, renewed)
    assert caught.value.code == ErrorCode.STALE_FENCE


@pytest.mark.parametrize(
    ("intent", "cancel", "target"),
    [
        (False, False, StepStatus.RETRY_WAIT),
        (False, True, StepStatus.CANCELLED),
        (True, False, StepStatus.WAITING_RECONCILIATION),
        (True, True, StepStatus.WAITING_RECONCILIATION),
    ],
)
def test_recovery_obeys_transition_matrix(intent: bool, cancel: bool, target: StepStatus) -> None:
    """未决外部意图优先于取消，只有无需对账且未取消才允许进入退避。

    按运行时真实步骤状态机复核选择结果，防止直接派发或绕过对账。
    """
    assert recovery_target(has_intent=intent, cancel_requested=cancel) is target
    check_step(StepStatus.RUNNING, target)
    if target is StepStatus.RETRY_WAIT:
        check_step(target, StepStatus.READY)
    else:
        with pytest.raises(DomainError) as caught:
            check_step(target, StepStatus.READY)
        assert caught.value.code == ErrorCode.VERSION_CONFLICT
