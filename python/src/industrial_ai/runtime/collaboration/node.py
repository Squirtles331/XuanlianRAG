"""固定工作流 N04 的局部协同执行器。

仅提出本节点内的委派或上交决策，不持有 M09 执行状态或改写外层图。
"""

from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.aggregate import Outcome, Summary, aggregate
from industrial_ai.runtime.collaboration.delegation import (
    Assignment,
    Delegator,
    assignment_effect,
    intersect,
    issued,
    lock_head,
)
from industrial_ai.runtime.collaboration.plans import Authority, Hash, PlanRevision
from industrial_ai.runtime.workflow_definition.contracts import Contract, Node, digest
from industrial_ai.runtime.workflow_definition.release import Bound


class NodePin(Contract):
    """由外层固定发布和当前 M09 节点发生号共同解析。

    调试资源必须来自独立命名空间与独立额度。
    """

    occurrence_id: UUID
    outer_release: UUID
    outer_ir: Hash
    node_digest: Hash
    authority_hash: Hash
    production_budget: UUID
    debug_namespace: UUID | None = None


class NodeDecision(Contract):
    """M08 和 M09 接收的控制决策。

    只有已完成的结论映射到 result 端口，其余分支不提供成功输出。
    """

    action: Literal["dispatch", "wait", "human", "complete", "cancel", "fail"]
    ready: tuple[UUID, ...] = ()
    summary: Summary | None = None

    def outputs(self) -> dict[str, object]:
        """只映射经过授权的汇总结论，不暴露子运行上下文。

        有冲突或缺少确认时不得成为成功输出。
        """
        if self.action != "complete" or self.summary is None or self.summary.requires_human:
            raise DomainError(ErrorCode.DELEGATION_DENIED, "协同结果尚不可用")
        return {"result": self.summary.model_dump(mode="json")}


def verify_node(
    auth: Authority, rev: PlanRevision, node: Node, inputs: dict[str, str], pin: NodePin
) -> None:
    """拒绝固定节点配置漂移和调试跨界。

    目标端口只接收指向授权对象的 UUID 字符串，禁止以自由文本覆盖计划。
    """
    if (
        node.type_key != "collaboration"
        or node.type_version != "1"
        or node.config != {"plan_profile_ref": str(auth.profile_id)}
        or node.budget_ref != auth.budget_ref
        or inputs != {"goal": str(rev.plan.goal_ref)}
        or not pin.outer_release.int
        or pin.occurrence_id != auth.occurrence_id
        or pin.node_digest != digest(node.model_dump(mode="json"))
        or pin.authority_hash != rev.authority_hash
        or rev.authority_hash != auth.fingerprint()
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "固定节点或输入引用不匹配")
    debug = auth.mode == "debug"
    if (
        debug != (pin.debug_namespace is not None)
        or debug == (auth.budget_ref == pin.production_budget)
        or (debug and auth.scope.tools)
    ):
        raise DomainError(ErrorCode.DELEGATION_DENIED, "调试资源未隔离")


type Projection = Outcome | Literal["waiting", "failed", "cancelled"]


def _verify_assignments(
    auth: Authority, rev: PlanRevision, assigned: dict[UUID, Assignment]
) -> None:
    """在读取子运行和调度前，复核每个已登记委派的来源和作用域。

    历史委派允许已结算，不以起始时的执行期限重新授予任何调用权。
    """
    items = {i.item_id: i for i in rev.plan.items}
    children = {auth.parent_run, auth.root_run}
    budgets = {auth.budget_ref}
    for key, binding in assigned.items():
        item = items.get(key)
        if (
            item is None
            or binding.item != item
            or not binding.child_run.int
            or binding.child_run in children
            or not binding.budget_ref.int
            or binding.budget_ref in budgets
            or binding.effect != assignment_effect(rev, key)
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "委派身份、意图或子账冲突")
        # 历史授权可以比原计划更窄，不能恢复对其他输入或工具的访问。
        scope = binding.authorized_scope
        candidate = auth.candidate(item.release_id)
        if (
            scope.objects != {item.input_ref}
            or intersect(auth.scope, candidate.scope, scope) != scope
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "委派授权超出计划")
        children.add(binding.child_run)
        budgets.add(binding.budget_ref)


def decide(
    auth: Authority,
    rev: PlanRevision,
    now: datetime,
    assigned: dict[UUID, Assignment],
    results: dict[UUID, Projection],
) -> NodeDecision:
    """依次核对波次屏障、子运行及结果合同，拒绝未知或迟到结果。

    当前并行组全部完成才能释放下一组；异常委派交回 M09 处置。
    """
    items = {i.item_id: i for i in rev.plan.items}
    if (
        auth.fingerprint() != rev.authority_hash
        or results.keys() != assigned.keys()
        or any(len(wave) > auth.max_parallel for wave in rev.waves)
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "子运行投影不完整")
    _verify_assignments(auth, rev, assigned)
    if now >= auth.deadline:
        return NodeDecision(action="fail")
    # 先核验整批投影身份，再决定取消。失败与取消同时到达时，不能因 UUID
    # 排序不同而进入人工补偿，随后继续消耗已取消的父任务预算。
    for item_id, assignment in assigned.items():
        result = results[item_id]
        if isinstance(result, Outcome):
            if (
                result.child_run != assignment.child_run
                or result.item_id != item_id
                or result.schema_hash != assignment.item.schema_hash
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "委派与已提交结果不匹配")
        elif result not in ("waiting", "failed", "cancelled"):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "子运行状态未知")
    if "cancelled" in results.values():
        return NodeDecision(action="cancel")
    emitted: list[Outcome] = []
    seen: set[UUID] = set()
    for wave in rev.waves:
        pending = False
        ready: list[UUID] = []
        for item_id in wave:
            item = items[item_id]
            seen.add(item_id)
            if item_id not in assigned:
                ready.append(item_id)
                continue
            result = results[item_id]
            if result == "failed":
                return NodeDecision(action="human" if item.critical else "fail")
            if result == "waiting":
                pending = True
                continue
            if not isinstance(result, Outcome):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "子运行结果不可用")
            emitted.append(result)
        if ready or pending:
            if assigned.keys() - seen:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "未满足前序屏障")
            if any(now >= items[k].deadline for k in wave if k in ready or results[k] == "waiting"):
                return NodeDecision(action="fail")
            return NodeDecision(action="dispatch" if ready else "wait", ready=tuple(ready))
    summary = aggregate(rev, tuple(emitted))
    return NodeDecision(action="human" if summary.requires_human else "complete", summary=summary)


class CollaborationNode:
    """单次调度出让等待，不循环占用工作进程。

    受信端口必须核对实际外层发布、IR、命名空间及全部输出引用的授权。
    """

    def __init__(
        self,
        delegator: Delegator,
        pin: Callable[[Connection, Authority, PlanRevision], NodePin],
        observe: Callable[[Connection, Authority, NodePin, Assignment], Projection],
    ) -> None:
        """连接固定发布解析和 M09 查询端口。

        observe 只允许返回当前已提交的结果或明确状态。
        """
        self.delegator = delegator
        self.pin = pin
        self.observe = observe

    def advance(
        self,
        conn: Connection,
        auth: Authority,
        rev: PlanRevision,
        node: Node,
        inputs: dict[str, str],
        *,
        outer: Bound | None = None,
    ) -> NodeDecision:
        """在父事务中调度首个就绪波次，等待下次 M09 唤醒。

        委派失败应整体回滚；重复调用基于已登记绑定恢复。
        """
        params = lock_head(self.delegator.plans, conn, auth, rev)
        pin = self.pin(conn, auth, rev)
        # 兼容独立的 M10 调度。来自工作流的派发必须与 M09 固定的清单和编译摘要一致。
        # 仅比较调度前后两次 pin 不足以排除从一开始就绑定到其他工作流的情况。
        if outer is not None and (
            pin.outer_release != outer.manifest_id or pin.outer_ir != outer.ir_digest
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "协同发布与外层工作流不一致")
        verify_node(auth, rev, node, inputs, pin)
        assigned = issued(conn, params)
        _verify_assignments(auth, rev, assigned)
        results = {k: self.observe(conn, auth, pin, a) for k, a in assigned.items()}
        # 权威投影加载可能等待其他服务，重新解析外层固定绑定后才允许派发或交付。
        # 同一节点发生号不得跨工作流发布、IR、调试命名空间或生产预算复用。
        if self.pin(conn, auth, rev) != pin:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "协同节点发布绑定已变化")
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        decision = decide(auth, rev, now, assigned, results)
        for key in decision.ready:
            self.delegator.assign(conn, auth, rev, key)
        if decision.ready and self.pin(conn, auth, rev) != pin:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "协同派发期间发布绑定已变化")
        return NodeDecision(action="wait") if decision.ready else decision
