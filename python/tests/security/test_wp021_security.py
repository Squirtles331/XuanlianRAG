"""WP-021 旧栅栏、错主体、未决副作用和拒绝异常输入的安全测试。

模拟只针对传入的契约数据，不以这些断言代替真实工作进程与持久化恢复验证。
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.leases import (
    Effect,
    Lease,
    Output,
    check_fence,
    effect_key,
    recovery_target,
    validate_lease,
)

pytestmark = pytest.mark.security
_NOW = datetime(2027, 2, 3, 10, 30, tzinfo=UTC)
_LEASE = Lease(
    run_id=UUID(int=1),
    step_id=UUID(int=2),
    attempt_id=UUID(int=3),
    attempt_no=1,
    fence=1,
    owner="worker.a",
    expires_at=_NOW + timedelta(minutes=5),
)
_EFFECT = Effect(slot="file.write", args_digest="a" * 64, intent_ref=UUID(int=4))
_OUTPUT = Output(ref=UUID(int=5), digest="b" * 64)


@pytest.mark.parametrize(
    "override",
    [
        {"attempt_id": UUID(int=6)},
        {"attempt_id": str(_LEASE.attempt_id)},
        {"fence": 2},
        {"fence": True},
        {"fence": 1.0},
        {"owner": "worker.b"},
        {"owner": None},
        {"expires_at": _NOW},
        {"expires_at": _NOW - timedelta(microseconds=1)},
        {"expires_at": _NOW.replace(tzinfo=None)},
        {"expires_at": None},
        {"now": _NOW.replace(tzinfo=None)},
        {"now": _NOW.isoformat()},
        {"lease": _LEASE.model_copy(update={"fence": True})},
        {"lease": _LEASE.model_copy(update={"expires_at": _NOW.replace(tzinfo=None)})},
    ],
)
def test_stale_or_invalid_fence_cannot_commit(override: dict) -> None:
    """篡改或滞后的凭据不能通过当前尝试校验，即便快照声明仍有效。

    缺少权威时刻也必须失败，且错误不得泄露当前工作进程名或尝试标识。
    """
    params = {
        "lease": _LEASE,
        "attempt_id": _LEASE.attempt_id,
        "fence": _LEASE.fence,
        "owner": _LEASE.owner,
        "expires_at": _LEASE.expires_at,
        "now": _NOW,
        **override,
    }
    with pytest.raises(DomainError) as error:
        check_fence(**params)
    assert error.value.code == ErrorCode.STALE_FENCE
    assert error.value.retryable is False
    assert "worker." not in str(error.value)
    assert str(_LEASE.attempt_id) not in str(error.value)


@pytest.mark.parametrize("seconds", [True, 0, -1, 3601, "1", 1.0, None])
def test_lease_seconds_are_strict(seconds: object) -> None:
    """时长不得为零、负数、超限整数或通过宽松类型转换得到的数字。

    领取与续租均使用相同错误分类，不允许失败后自动发起请求。
    """
    with pytest.raises(DomainError) as error:
        validate_lease("worker", seconds)
    assert error.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert not error.value.retryable


@pytest.mark.parametrize("owner", ["", " x", "x\n", "x\x00", "../worker", "x" * 129, b"worker"])
def test_owner_validation_matches_lease_dto(owner: object) -> None:
    """队列反序列化和服务调用都必须检查持有人，不能通过任一路径注入自由文本。

    错误仅表明标识不合规，不输出用户输入。
    """
    with pytest.raises(DomainError) as error:
        validate_lease(owner, 30)
    assert error.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    with pytest.raises(ValidationError):
        Lease.model_validate({**_LEASE.model_dump(), "owner": owner})


@pytest.mark.parametrize(
    ("model", "field", "value"),
    [
        (_LEASE, "attempt_no", 0),
        (_LEASE, "attempt_no", True),
        (_LEASE, "fence", -1),
        (_LEASE, "fence", "1"),
        (_LEASE, "fence", 2**63),
        (_LEASE, "expires_at", 1710000000),
        (_LEASE, "attempt_id", _LEASE.attempt_id.hex),
        (_LEASE, "attempt_id", "00000000-0000-0000-0000-00000000000A"),
        (_LEASE, "run_id", _LEASE.run_id.bytes),
        (_EFFECT, "slot", "invoke()"),
        (_EFFECT, "slot", "x" * 65),
        (_EFFECT, "args_digest", "A" * 64),
        (_EFFECT, "intent_ref", "外部动作原文"),
        (_OUTPUT, "digest", "a" * 63),
        (_OUTPUT, "digest", "g" * 64),
        (_OUTPUT, "ref", None),
    ],
)
def test_invalid_or_unvalidated_copies_are_rejected(
    model: Lease | Effect | Output, field: str, value: object
) -> None:
    """检查强制字段的上下界及真实类型，防止利用未验证的复制对象绕过校验。

    对象无论来自 JSON、数据库还是内部构造，都必须通过同一验证逻辑。
    """
    with pytest.raises(ValidationError):
        type(model).model_validate(model.model_copy(update={field: value}))


@pytest.mark.parametrize("model", [_LEASE, _EFFECT, _OUTPUT])
def test_models_are_closed_and_frozen(model: Lease | Effect | Output) -> None:
    """拒绝额外原文和状态字段，不允许在验签或落库前改写原对象。

    对象字段本身均为不可变值，不接受自由结构作为写入载荷。
    """
    with pytest.raises(ValidationError, match="extra_forbidden"):
        type(model).model_validate({**model.model_dump(), "raw": "不能携带原文"})
    with pytest.raises(ValidationError, match="frozen_instance"):
        setattr(model, next(iter(type(model).model_fields)), None)


def test_bad_effect_or_scope_cannot_generate_receipt_key() -> None:
    """真实去重函数对错类型范围和非法的复制后槽位也必须拒绝。

    不得将调用方提供的文本直接放入副作用标识。
    """
    tenant, root, step = UUID(int=7), _LEASE.run_id, _LEASE.step_id
    with pytest.raises(DomainError) as error:
        effect_key(str(tenant), root, step, _EFFECT)
    assert error.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    with pytest.raises(DomainError) as error:
        effect_key(tenant, root, step, _EFFECT.model_copy(update={"slot": "free text"}))
    assert error.value.code == ErrorCode.MODEL_SCHEMA_INVALID


@pytest.mark.parametrize("unknown", [None, 0, "false"])
def test_missing_intent_or_cancel_status_cannot_trigger_retry(unknown: object) -> None:
    """恢复依据必须明确，缺失未决标记不能被解释为没有副作用。

    对账依据不完整时停止决策，禁止对错误值做隐式真假转换。
    """
    for intent, cancel in ((unknown, False), (False, unknown)):
        with pytest.raises(DomainError) as error:
            recovery_target(intent, cancel)
        assert error.value.code == ErrorCode.MODEL_SCHEMA_INVALID
