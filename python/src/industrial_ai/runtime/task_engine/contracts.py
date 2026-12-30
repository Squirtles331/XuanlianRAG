"""M09 任务命令、运行检查点与状态转换规则。

本模块只核对数据和转换是否合法。权限、当前版本、租约与执行结果均由任务服务
在 PostgreSQL 事务中核验，调用这些函数不能单独推进运行。
"""

import hashlib
import json
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.persistence.models import RunStatus, StepStatus
from industrial_ai.infrastructure.persistence.uow import RunStateCAS

__all__ = [
    "TERMINAL",
    "AttemptStatus",
    "Checkpoint",
    "ControlRun",
    "CreateTask",
    "RunStatus",
    "StepStatus",
    "check_attempt",
    "check_run",
    "check_step",
]

# Run 的终态与转移表同源。新增或调整状态时，不能出现服务与持久化层各自裁决。
TERMINAL = frozenset(status for status, targets in RunStateCAS.ALLOWED.items() if not targets)


class AttemptStatus(StrEnum):
    """一次领取的状态，取值与 step_attempt.status 持久化约定一致。

    UNKNOWN 表示外部结果不确定。不得复活此次尝试，后续由步骤进入对账流程。
    """

    CLAIMED = "claimed"
    RUNNING = "running"
    COMMITTED = "committed"
    FAILED = "failed"
    EXPIRED = "expired"
    UNKNOWN = "unknown"
    CANCELLED = "cancelled"


# 只有尚未执行的 READY 步骤可因分支未选中而跳过。等待子任务、人工或退避
# 到期只能先回 READY 重新领取，把旧租约下的后续提交留给服务层拒绝。
_STEP_TARGETS = {
    StepStatus.PENDING: frozenset({StepStatus.READY}),
    StepStatus.READY: frozenset({StepStatus.DISPATCHED, StepStatus.CANCELLED, StepStatus.SKIPPED}),
    StepStatus.DISPATCHED: frozenset({StepStatus.RUNNING, StepStatus.CANCELLED}),
    StepStatus.RUNNING: frozenset(
        {
            StepStatus.WAITING_CHILD,
            StepStatus.WAITING_HUMAN,
            StepStatus.RETRY_WAIT,
            StepStatus.WAITING_RECONCILIATION,
            StepStatus.SUCCEEDED,
            StepStatus.FAILED,
            StepStatus.CANCELLED,
        }
    ),
    StepStatus.WAITING_CHILD: frozenset({StepStatus.READY, StepStatus.CANCELLED}),
    StepStatus.WAITING_HUMAN: frozenset({StepStatus.READY, StepStatus.CANCELLED}),
    StepStatus.RETRY_WAIT: frozenset({StepStatus.READY, StepStatus.CANCELLED}),
    # 对账只能在取得明确结论后终结，绝不能直接回到调度队列。
    StepStatus.WAITING_RECONCILIATION: frozenset(
        {StepStatus.SUCCEEDED, StepStatus.FAILED, StepStatus.CANCELLED}
    ),
}
_ATTEMPT_TARGETS = {
    AttemptStatus.CLAIMED: frozenset({AttemptStatus.RUNNING}),
    AttemptStatus.RUNNING: frozenset(
        {
            AttemptStatus.COMMITTED,
            AttemptStatus.FAILED,
            AttemptStatus.EXPIRED,
            AttemptStatus.UNKNOWN,
            AttemptStatus.CANCELLED,
        }
    ),
}


def check_run(before: RunStatus, after: RunStatus) -> None:
    """按已有的 Run CAS 决策表核验一次转换。

    终态、重复状态和非法路径均返回不可重试的版本冲突，不能代替事务内的 CAS。
    """
    # 不同 StrEnum 和裸字符串可按同一文本相等，必须先核对各自所属状态机。
    if (
        type(before) is not RunStatus
        or type(after) is not RunStatus
        or after not in RunStateCAS.ALLOWED[before]
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "运行状态转换不合法")


def check_step(before: StepStatus, after: StepStatus) -> None:
    """核验逻辑步骤的状态边，拒绝跳过领取、终态复活或未知副作用自动重试。

    通过仅表示存在合法状态边，实际分支、等待原因及对账依据仍由服务核实。
    """
    if (
        type(before) is not StepStatus
        or type(after) is not StepStatus
        or after not in _STEP_TARGETS.get(before, frozenset())
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "步骤状态转换不合法")


def check_attempt(before: AttemptStatus, after: AttemptStatus) -> None:
    """核验一次工作领取的推进，任何已终结的尝试均不再可写。

    过期后允许重试的工作必须创建新尝试，并使用更新后的栅栏令牌。
    """
    if (
        type(before) is not AttemptStatus
        or type(after) is not AttemptStatus
        or after not in _ATTEMPT_TARGETS.get(before, frozenset())
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "尝试状态转换不合法")


def _time_input(value: object) -> datetime | str:
    """接受带时区的 datetime 或 ISO 8601 文本，拒绝时间戳自动推断。

    秒和毫秒的歧义会改变截止时间。文本精度限制到 PostgreSQL 可保存的微秒。
    """
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})",
        value,
    ):
        return value
    raise ValueError("需提供包含时区且精度不超过微秒的时间")


def _utc(value: datetime) -> datetime:
    """将同一时刻统一编码为 UTC，保持数据库回读和幂等摘要一致。

    不能把时区偏移引发的日期溢出当成服务端故障。
    """
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("时间超出 UTC 有效范围") from exc


def _text(value: str) -> str:
    """拒绝空白边界和控制字符，保留原始标识的精确形式。

    不隐式修剪用途或节点键，避免两个不同输入归并为同一个权限或执行范围。
    """
    if not value.isprintable() or value.strip() != value:
        raise ValueError("用途或标识包含无效字符")
    return value


_Time = Annotated[AwareDatetime, BeforeValidator(_time_input), AfterValidator(_utc)]
_Digest = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
_Key = Annotated[
    str,
    Field(strict=True, min_length=1, max_length=128, pattern=r"^[\w.:-]+$"),
    AfterValidator(_text),
]
_Revision = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]


class _TaskData(BaseModel):
    """仅接收任务协议声明的字段，禁止调用方携带可信身份或执行状态。

    对已构造对象再次校验，错误字符串隐藏输入，以免记录未通过校验的原文。
    """

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True, revalidate_instances="always"
    )


class CreateTask(_TaskData):
    """为上游已解析的智能体及固定发布版本创建一次任务请求。

    输入仅有引用和内容摘要。权限检查、版本可用性、截止时间活检和幂等键归属
    均由应用服务依据当前主体、时钟及权威记录确定。
    """

    agent_id: UUID
    release_id: UUID
    purpose: Annotated[str, Field(strict=True, min_length=1, max_length=64), AfterValidator(_text)]
    input_ref: UUID
    input_digest: _Digest
    deadline: _Time


class ControlRun(_TaskData):
    """暂停、恢复、取消或申请重试时必须携带调用方看到的版本。

    具体动作由可信路由选择，禁止通过请求体直接指定目标状态或栅栏。
    终态重试创建新运行，不使旧运行重新进入队列。
    """

    expected_revision: _Revision


class Checkpoint(_TaskData):
    """可重放的执行检查点，保留版本、对象定位和恢复所需的结构化信息。

    单智能体任务用已固定的修订摘要作为 IR 摘要。分支只保存节点键和出口键，
    变量只存版本，子任务只存运行标识。费用未知时不生成虚构的预算回执。
    """

    release_id: UUID
    ir_digest: _Digest
    input_ref: UUID
    input_digest: _Digest
    output_ref: UUID | None = None
    output_digest: _Digest | None = None
    branch_decisions: dict[_Key, _Key] = Field(default_factory=dict, max_length=100)
    variable_versions: dict[_Key, _Revision] = Field(default_factory=dict, max_length=1000)
    pending_children: tuple[UUID, ...] = Field(default=(), max_length=12)
    retry_at: _Time | None = None
    budget_receipt_id: UUID | None = None

    @field_validator("pending_children")
    @classmethod
    def unique_children(cls, values: tuple[UUID, ...]) -> tuple[UUID, ...]:
        """等待集合按运行标识去歧义，禁止重复计数造成错误唤醒。

        对等价集合稳定排序，不用子任务完成或数据库读出顺序决定摘要。
        """
        if len(set(values)) != len(values):
            raise ValueError("待完成的子任务引用重复")
        return tuple(sorted(values))

    @model_validator(mode="after")
    def output_pair(self) -> Self:
        """输出引用与摘要同时存在或同时缺省。

        恢复时只有一半信息会导致不能验证原始输出，必须在落库前拒绝。
        """
        if (self.output_ref is None) != (self.output_digest is None):
            raise ValueError("输出引用与摘要必须成对出现")
        return self

    def digest(self) -> str:
        """按规范化的检查点内容计算 SHA-256，固定输入、输出和所有恢复决策。

        字典并不会随模型冻结而变成只读对象。摘要前重验快照，避免后续修改
        绕过类型、引用或范围约束，确保同一快照在反序列化后可以再次比对。
        """
        snapshot = type(self).model_validate(self)
        encoded = json.dumps(
            snapshot.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
