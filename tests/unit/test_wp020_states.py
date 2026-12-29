"""TC-020-POS 和 TC-020-NEG 的完整运行、步骤及尝试状态转换断言。

独立按 S00 决策表列出期望边，不从产品状态图或终态集合推导期望值。
对每个状态验证全部目标，包括自环、终态复活与未知副作用自动重试。
"""

from collections.abc import Callable
from enum import StrEnum

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.contracts import (
    TERMINAL,
    AttemptStatus,
    RunStatus,
    StepStatus,
    check_attempt,
    check_run,
    check_step,
)

pytestmark = pytest.mark.unit

# 分别固定协议对外取值和允许的出边。空字符串代表无出边，遗漏或新增状态也要失败。
_RUN = {
    "created": "queued cancelled",
    "queued": "running cancel_requested cancelled",
    "running": (
        "waiting_child waiting_human paused cancel_requested waiting_reconciliation "
        "succeeded partial_succeeded failed cancelled"
    ),
    "waiting_child": "queued running cancel_requested",
    "waiting_human": "queued running cancel_requested",
    "paused": "queued running cancel_requested",
    "cancel_requested": "cancelled failed",
    "waiting_reconciliation": "succeeded failed cancelled",
    "succeeded": "",
    "partial_succeeded": "",
    "failed": "",
    "cancelled": "",
}
_STEP = {
    "pending": "ready",
    "ready": "dispatched cancelled skipped",
    "dispatched": "running cancelled",
    "running": (
        "waiting_child waiting_human retry_wait waiting_reconciliation succeeded failed cancelled"
    ),
    "waiting_child": "ready cancelled",
    "waiting_human": "ready cancelled",
    "retry_wait": "ready cancelled",
    "waiting_reconciliation": "succeeded failed cancelled",
    "succeeded": "",
    "failed": "",
    "skipped": "",
    "cancelled": "",
}
_ATTEMPT = {
    "claimed": "running",
    "running": "committed failed expired unknown cancelled",
    "committed": "",
    "failed": "",
    "expired": "",
    "unknown": "",
    "cancelled": "",
}


def _check_row[T: StrEnum](
    enum: type[T], check: Callable[[T, T], None], table: dict[str, str], source: str
) -> None:
    """独立检查一个来源状态的全部合法与非法目标。

    逐项要求冲突可分类、不可重试，避免把其他异常误当成拒绝通过。
    """
    assert {item.value for item in enum} == table.keys()
    allowed = table[source].split()
    assert set(allowed) <= table.keys()
    for target in enum:
        if target.value in allowed:
            assert check(enum(source), target) is None
        else:
            with pytest.raises(DomainError) as caught:
                check(enum(source), target)
            assert caught.value.code == ErrorCode.VERSION_CONFLICT
            assert caught.value.retryable is False


@pytest.mark.parametrize("source", _RUN)
def test_run_edges(source: str) -> None:
    """核对全部 144 个运行状态对，且四种终态不可再次派发。

    对账只能以明确结论转入终态，取消请求并不表示已经取消。
    """
    _check_row(RunStatus, check_run, _RUN, source)
    assert {s.value for s in TERMINAL} == {"succeeded", "partial_succeeded", "failed", "cancelled"}


@pytest.mark.parametrize("source", _STEP)
def test_step_edges(source: str) -> None:
    """核对全部 144 个步骤状态对，跳过仅能出现在尚未派发的分支。

    人工、子任务或退避等待后的恢复必须先回到可调度状态。
    """
    _check_row(StepStatus, check_step, _STEP, source)


@pytest.mark.parametrize("source", _ATTEMPT)
def test_attempt_edges(source: str) -> None:
    """核对全部 49 个尝试状态对，过期或结果未知的尝试不能重新提交。

    任何新的执行工作都必须由调度器通过新的尝试和栅栏承担。
    """
    _check_row(AttemptStatus, check_attempt, _ATTEMPT, source)


@pytest.mark.parametrize(
    ("check", "before", "after"),
    [
        (check_run, StepStatus.RUNNING, RunStatus.SUCCEEDED),
        (check_run, RunStatus.QUEUED, "running"),
        (check_step, AttemptStatus.RUNNING, StepStatus.FAILED),
        (check_step, StepStatus.RUNNING, RunStatus.SUCCEEDED),
        (check_attempt, "claimed", AttemptStatus.RUNNING),
        (check_attempt, AttemptStatus.RUNNING, StepStatus.FAILED),
    ],
)
def test_matching_strings_cannot_cross_state_machines(
    check: Callable, before: str, after: str
) -> None:
    """相同文本不能让裸字符串或另一种状态机的枚举冒充合法转换。

    输入未解析为正确枚举时必须显式拒绝，不能凭字符串相等推进状态。
    """
    with pytest.raises(DomainError) as caught:
        check(before, after)
    assert caught.value.code == ErrorCode.VERSION_CONFLICT
