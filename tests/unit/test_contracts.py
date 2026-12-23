"""WP-008 公共契约测试：信封/错误/时钟/Result（TC-008-POS/NEG）。

归属: tests/unit/test_contracts.py；见 specs/02 与 specs/contracts。
"""

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.clock import FrozenClock, SystemClock
from industrial_ai.contracts.envelope import CommandEnvelope, Scope, TypedResult
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.contracts.ids import is_uuid, new_id, new_trace_id
from industrial_ai.domain.shared.result import Result

# 本文件全部用例属 UNIT 轨（离线，禁公网）。
pytestmark = pytest.mark.unit


def test_new_id_and_trace_uniqueness() -> None:
    """POS：ID 与 trace 唯一且格式合法。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert new_id() != new_id()
    assert is_uuid(str(new_id()))
    assert len(new_trace_id()) == 32
    assert is_uuid(new_trace_id())


def test_envelope_roundtrip_and_forbid_extra() -> None:
    """POS/NEG：信封往返一致；额外字段被拒绝（契约封闭）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    env = CommandEnvelope(
        command_id=new_trace_id(),
        principal_ref="svc:gateway",
        trace_id=new_trace_id(),
        scope=Scope(tenant_id="t-1"),
        payload_hash="0" * 64,
    )
    data = env.model_dump()
    assert CommandEnvelope.model_validate(data).command_id == env.command_id
    data["unknown_field"] = "x"
    with pytest.raises(ValidationError):
        CommandEnvelope.model_validate(data)


def test_typed_result_success_and_failure_classification() -> None:
    """POS：成功/失败构造与默认可重试分类正确。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    ok = TypedResult.success(output_ref="ref://out/1")
    assert ok.ok and ok.output_ref == "ref://out/1"
    rate = TypedResult.failure(ErrorCode.RATE_LIMIT, "触发限流")
    assert rate.retryable is True  # 限流默认可重试
    denied = TypedResult.failure(ErrorCode.ACL_DENIED, "无权限")
    assert denied.retryable is False  # 权限错误禁止自动重试


def test_domain_error_problem_structure_stable() -> None:
    """POS/NEG：problem 结构稳定且不含堆栈/原文。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    err = DomainError(
        ErrorCode.VERSION_CONFLICT,
        "版本冲突",
        details=[{"type": "expected_revision", "message": "3"}],
    )
    problem = err.to_problem()
    assert problem["code"] == "VERSION_CONFLICT"
    assert problem["retryable"] is False
    assert "traceback" not in problem
    assert all(set(d) == {"type", "message"} for d in problem["details"])


def test_result_explicit_failure_cannot_be_ignored() -> None:
    """NEG：失败 Result 上 unwrap 必须抛出携带的领域错误，禁止静默。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    failure = Result.failure(ErrorCode.NO_EVIDENCE, "证据不足")
    with pytest.raises(DomainError) as exc:
        failure.unwrap()
    assert exc.value.code == ErrorCode.NO_EVIDENCE
    success: Result[str] = Result.success("payload")
    assert success.unwrap() == "payload"


def test_clock_utc_and_frozen_control() -> None:
    """POS：系统时钟 UTC；冻结时钟支持确定性推进。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    now = SystemClock().now()
    assert now.tzinfo is not None and now.utcoffset().total_seconds() == 0
    frozen = FrozenClock(SystemClock().now())
    before = frozen.now()
    frozen.advance(30)
    assert (frozen.now() - before).total_seconds() == 30
