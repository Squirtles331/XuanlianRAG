"""M08 在 M09 之外不保存实例、尝试或回执状态。

决策绑定当前运行、IR、检查点版本和变量版本，重复计算不能自行生效。
"""

from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.runtime.task_engine.contracts import RunStatus, StepStatus
from industrial_ai.runtime.workflow_definition.contracts import Contract, Key, Version


class MergePolicy(StrEnum):
    """注册合并策略。

    非必需失败必须通过结果和警告显式暴露。
    """

    REQUIRED = "ALL_REQUIRED_SUCCESS"
    TERMINAL = "ALL_TERMINAL"
    PARTIAL = "OPTIONAL_PARTIAL"
    FIRST = "FIRST_VALID"


class StepView(Contract):
    """M09 已提交的步骤快照。

    只有完成节点才可以携带输出和确定的条件选择。
    """

    status: StepStatus
    output: dict[str, Any] | None = Field(default=None, repr=False)
    edge_id: Key | None = None
    completion_order: int | None = Field(default=None, strict=True, ge=1)


class VariableValue(Contract):
    """已由 M09 提交的单写变量版本。

    数据原文只存在于受信执行上下文。
    """

    version: Version
    value: Any = Field(repr=False)


class Snapshot(Contract):
    """根据已授权的 M09 检查点和引用对象读取的投影。

    每次计算必须重新获取，不能把计划中尚未提交的值当作事实。
    """

    run_id: UUID
    revision: Version
    ir_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: RunStatus
    inputs: dict[str, Any] = Field(repr=False)
    steps: dict[Key, StepView] = Field(default_factory=dict, max_length=256, repr=False)
    variables: dict[Key, VariableValue] = Field(default_factory=dict, max_length=256, repr=False)


class NodeInputSnapshot(Contract):
    """授权后准备的单个节点输入。

    只投影显式绑定的值，避免把完整变量表传给外部能力。
    """

    node_id: Key
    values: dict[str, Any] = Field(repr=False)
    evidence_digest: str | None = None
    selected_edge: Key | None = None
    write_variable: Key | None = None
    expected_variable_version: int | None = Field(default=None, strict=True, ge=0)


class ExecutionDecision(Contract):
    """当前版本的调度请求，由 M09 转换为合法的状态转换。

    就绪、跳过、取消建议必须与检查点版本一并核准，不得直接覆盖步骤。
    """

    run_id: UUID
    expected_revision: Version
    ir_digest: str
    action: Literal["advance", "wait", "cancel", "reconcile", "fail", "complete"]
    ready: tuple[NodeInputSnapshot, ...] = Field(default=(), repr=False)
    skip: tuple[Key, ...] = ()
    cancel: tuple[Key, ...] = ()
    warnings: tuple[str, ...] = ()
    error: ErrorCode | None = None
    failed_node: Key | None = None
