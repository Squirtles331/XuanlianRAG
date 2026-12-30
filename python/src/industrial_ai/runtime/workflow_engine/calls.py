"""M08 专业节点向 M09 提交的单次命令及非阻塞恢复。

工作线程登记一次后立即交还控制权。等待、父子关联、模型意图、人工决定和
费用回执全部由受信运行端持有，本模块只校对命令与权威投影的一致性。
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.contracts import Checkpoint, RunStatus
from industrial_ai.runtime.task_engine.leases import Effect, Lease, Output, effect_key
from industrial_ai.runtime.workflow_definition.compiler import CompiledIR
from industrial_ai.runtime.workflow_definition.contracts import Contract, Key, Node, Version, digest
from industrial_ai.runtime.workflow_engine.contracts import NodeInputSnapshot

LINK_REFS = {
    "agent": "agent_release_ref",
    "subworkflow": "workflow_release_ref",
    "llm": "model_ref",
    "human_confirm": "policy_ref",
}


class Frame(Contract):
    """本次调用的运行工作权，由 M09 已授权的检查点派生。

    调用链按根至父顺序记录当前工作流或智能体的资源身份。
    """

    tenant_id: UUID
    project_id: UUID
    principal_id: UUID
    trace_id: UUID
    root_run_id: UUID
    lease: Lease
    checkpoint: Checkpoint
    revision: Version
    deadline: AwareDatetime
    identities: tuple[UUID, ...] = Field(min_length=1, max_length=8)
    child_limit: int = Field(default=12, ge=1, le=12, strict=True)


class LinkCommand(Contract):
    """登记引用和固定依赖，不保存全文。

    kind 决定投递到智能体、子流程、M03 或 M09 人工待办专用端口。
    """

    kind: Literal["agent", "subworkflow", "llm", "human_confirm"]
    node_id: Key
    target_ref: UUID
    parent_run_id: UUID
    step_id: UUID
    input: Output
    effect: Effect
    effect_key: str
    approval_digest: str
    deadline: AwareDatetime


class LinkView(Contract):
    """来自 M09 的父子或待办关联投影。

    只有已提交的明确成功才能携带后续可用的输出引用。
    """

    link_id: UUID
    parent_run_id: UUID
    step_id: UUID
    effect_key: str
    target_ref: UUID
    status: RunStatus
    receipt: Output | None = None
    budget_receipt_id: UUID | None = None
    approved: bool | None = Field(default=None, strict=True)


class Resume(Contract):
    """调度提示，不能作为子任务终态或审批证明。

    返回等待后必须释放租约并由权威事件重新唤醒。
    """

    action: Literal["wait", "resume", "fail", "cancel", "reconcile"]
    link_id: UUID
    receipt: Output | None = None
    error: ErrorCode | None = None


def prepare(
    ir: CompiledIR,
    frame: Frame,
    prepared: NodeInputSnapshot,
    *,
    payload: Output,
    intent_ref: UUID,
    authorize: Callable[[Frame, Node, Output], UUID],
) -> LinkCommand:
    """绑定图、工作权、预算、输入和目标，生成可重放的逻辑命令。

    authorize 必须重新核验授权、发布、层级额度及接收者，返回固定的受权资源身份。
    子运行按资源身份去环，切换发布版本也不能绕过祖先检查。
    """
    frame = Frame.model_validate(frame)
    prepared = NodeInputSnapshot.model_validate(prepared)
    payload = Output.model_validate(payload)
    # 零 UUID 不是已登记的身份、对象或动作，不能进入授权或预算预留。
    refs = (
        frame.tenant_id,
        frame.project_id,
        frame.principal_id,
        frame.root_run_id,
        frame.lease.run_id,
        frame.lease.step_id,
        frame.lease.attempt_id,
        frame.checkpoint.release_id,
        frame.checkpoint.input_ref,
        *frame.identities,
        payload.ref,
        intent_ref,
    )
    if not all(isinstance(ref, UUID) and ref.int for ref in refs):
        raise DomainError(ErrorCode.STALE_FENCE, "调用身份、输入或意图未绑定")
    if frame.checkpoint.ir_digest != ir.fingerprint() or frame.identities[-1] != ir.workflow_id:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "工作流检查点不匹配")
    if datetime.now(UTC) >= min(frame.lease.expires_at, frame.deadline):
        raise DomainError(ErrorCode.STALE_FENCE, "工作权已失效")
    node = next((n for n in ir.graph.nodes if n.node_id == prepared.node_id), None)
    if node is None or node.type_key not in LINK_REFS:
        raise DomainError(ErrorCode.NODE_DISABLED, "当前节点没有外部调用合同")
    approval = ir.permission_digests.get(node.node_id)
    if (
        not approval
        or prepared.evidence_digest != approval
        or digest(prepared.values) != payload.digest
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "调用输入或发布授权已变化")
    target = UUID(str(node.config[LINK_REFS[node.type_key]]))
    identity = authorize(frame.model_copy(deep=True), node.model_copy(deep=True), payload)
    # 授权可能等待权限库或预算核对。阻止已过期的租约在回调返回后发起新动作。
    if datetime.now(UTC) >= min(frame.lease.expires_at, frame.deadline):
        raise DomainError(ErrorCode.STALE_FENCE, "授权返回时工作权已失效")
    if not isinstance(identity, UUID) or not identity.int:
        raise DomainError(ErrorCode.ACL_DENIED, "调用目标未获授权")
    if node.type_key in {"agent", "subworkflow"} and (
        identity in frame.identities
        or len(set(frame.identities)) != len(frame.identities)
        or len(frame.identities) >= ir.graph.limits.max_depth
        or len(frame.checkpoint.pending_children) >= frame.child_limit
    ):
        raise DomainError(ErrorCode.PLAN_LIMIT, "已达到递归或委派上限")
    if node.type_key != "human_confirm" and node.budget_ref is None:
        raise DomainError(ErrorCode.BUDGET_PENDING, "调用缺少预算")
    # 工作尝试、租约及重新读取产生的意图引用不参与去重，防止恢复时重复收费。
    args = digest(
        [
            frame.checkpoint.ir_digest,
            str(frame.checkpoint.release_id),
            node.node_id,
            str(identity),
            str(target),
            payload.digest,
            approval,
        ]
    )
    effect = Effect(slot="workflow", args_digest=args, intent_ref=intent_ref)
    return LinkCommand.model_validate(
        {
            "kind": node.type_key,
            "node_id": node.node_id,
            "target_ref": target,
            "parent_run_id": frame.lease.run_id,
            "step_id": frame.lease.step_id,
            "input": payload,
            "effect": effect,
            "effect_key": effect_key(
                frame.tenant_id, frame.root_run_id, frame.lease.step_id, effect
            ),
            "approval_digest": approval,
            "deadline": frame.deadline,
        }
    )


def follow(
    command: LinkCommand,
    *,
    parent_status: RunStatus,
    read: Callable[[LinkCommand], LinkView],
    expected_link: UUID | None = None,
) -> Resume:
    """一次调用只读取一次已授权关联，初次由 M09 创建或重放同键动作。

    后续唤醒须传入检查点的关联标识。取消只请求 M09 传播，未知外部效果
    优先对账。人工拒绝、过期、部分成功及缺少费用回执均不能当成成功。
    """
    command = LinkCommand.model_validate(command)
    if parent_status not in (
        RunStatus.RUNNING,
        RunStatus.WAITING_CHILD,
        RunStatus.WAITING_HUMAN,
        RunStatus.CANCEL_REQUESTED,
    ):
        raise DomainError(ErrorCode.STALE_FENCE, "父运行不可继续")
    if expected_link is None and (
        parent_status != RunStatus.RUNNING or command.deadline <= datetime.now(UTC)
    ):
        raise DomainError(ErrorCode.STALE_FENCE, "不能新建已过期或取消的调用")
    # 等待类型由父运行持久化。错误路由不能先访问另一个子任务或审批端口再补救。
    if parent_status in (RunStatus.WAITING_CHILD, RunStatus.WAITING_HUMAN) and (
        (parent_status == RunStatus.WAITING_HUMAN) != (command.kind == "human_confirm")
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "等待状态与节点调用类型不一致")
    linked = LinkView.model_validate(read(command.model_copy(deep=True)))
    if (
        not linked.link_id.int
        or linked.parent_run_id != command.parent_run_id
        or linked.step_id != command.step_id
        or linked.effect_key != command.effect_key
        or linked.target_ref != command.target_ref
        or linked.link_id == linked.parent_run_id
        or (expected_link is not None and linked.link_id != expected_link)
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "关联回执与命令不一致")
    ref = linked.link_id
    if linked.status == RunStatus.WAITING_RECONCILIATION:
        return Resume(action="reconcile", link_id=ref, error=ErrorCode.EFFECT_UNKNOWN)
    if parent_status == RunStatus.CANCEL_REQUESTED:
        return Resume(action="cancel", link_id=ref)
    if command.deadline <= datetime.now(UTC):
        return Resume(action="fail", link_id=ref, error=ErrorCode.DEADLINE_EXCEEDED)
    if linked.status in (RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.PARTIAL_SUCCEEDED):
        return Resume(action="fail", link_id=ref, error=ErrorCode.FLOW_INVALID)
    if linked.status != RunStatus.SUCCEEDED:
        return Resume(action="wait", link_id=ref)
    if command.kind == "human_confirm" and linked.approved is not True:
        return Resume(action="fail", link_id=ref, error=ErrorCode.APPROVAL_REQUIRED)
    if command.kind == "llm" and (
        linked.budget_receipt_id is None or not linked.budget_receipt_id.int
    ):
        return Resume(action="reconcile", link_id=ref, error=ErrorCode.BUDGET_PENDING)
    if linked.receipt is None or not linked.receipt.ref.int:
        return Resume(action="reconcile", link_id=ref, error=ErrorCode.RECOVERY_REQUIRED)
    return Resume(action="resume", link_id=ref, receipt=linked.receipt)
