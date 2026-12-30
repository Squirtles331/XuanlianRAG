"""M08 已登记的 N04 服务派发与 M10 分波委派之间的受控适配。

M09 在同一事务内复查工作权并提供原派发与固定编译件。调度等待时
只返回控制决定，后续唤醒读取原始派发，不直接调用子智能体。
"""

from collections.abc import Callable

from sqlalchemy import Connection

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.node import CollaborationNode, NodeDecision
from industrial_ai.runtime.collaboration.plans import Authority, PlanRevision
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.compiler import CompiledIR
from industrial_ai.runtime.workflow_definition.contracts import Node, digest
from industrial_ai.runtime.workflow_engine.driver import Proposal, collaboration_goal

type ReadDispatch = Callable[
    [Connection, Authority, PlanRevision, str], tuple[CompiledIR, Proposal]
]


def resolve_collaboration(
    catalog: NodeCatalog,
    ir: CompiledIR,
    proposal: Proposal,
    node_id: str,
    auth: Authority,
    rev: PlanRevision,
) -> tuple[Node, dict[str, str]]:
    """把 M09 固定的单次服务派发解析为协同节点与目标引用。

    运行、发布、输入和权限须同时对应同一次动作。并行批次允许其他节点
    存在，但一个节点不能既是专业派发又有本地提交结果或子调用。
    """
    decision = proposal.decision
    graph = ir.graph
    nodes = [n for n in graph.nodes if n.node_id == node_id]
    ready = [item for item in decision.ready if item.node_id == node_id]
    calls = [call for call in proposal.services if call.node_id == node_id]
    if (
        len(nodes) != 1
        or nodes[0].type_key != "collaboration"
        or len(ready) != 1
        or len(calls) != 1
        or node_id in proposal.local
        or node_id in decision.skip
        or node_id in decision.cancel
        or any(c.node_id == node_id for c in proposal.calls)
        or proposal.resumed is not None
        or decision.action != "advance"
        or decision.run_id != auth.parent_run
        or decision.ir_digest != proposal.pin.ir_digest
        or decision.ir_digest != ir.fingerprint()
        or graph.semantic_digest() != ir.semantic_digest
        or catalog.definitions(graph) != ir.node_digests
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "协同派发与当前固定图不一致")
    node, item, service = nodes[0], ready[0], calls[0]
    spec = catalog.inspect(node, enabled=True)
    goal = collaboration_goal(item.values)
    if (
        service.executor_key != spec.executor_key
        or service.executor_version != spec.executor_version
        or service.permission_digest != ir.permission_digests.get(node_id)
        or service.permission_digest != item.evidence_digest
        or service.input_digest != digest(item.values)
        or goal != rev.plan.goal_ref
        or rev.authority_hash != auth.fingerprint()
        or node.budget_ref != auth.budget_ref
        or node.config.get("plan_profile_ref") != str(auth.profile_id)
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "协同服务、输入或许可与计划不符")
    if goal not in auth.scope.objects:
        raise DomainError(ErrorCode.DELEGATION_DENIED, "当前范围未授权协同目标")
    return node, {"goal": str(goal)}


def advance_collaboration(
    conn: Connection,
    auth: Authority,
    rev: PlanRevision | str,
    node_id: str,
    *,
    catalog: NodeCatalog,
    executor: CollaborationNode,
    read: ReadDispatch,
) -> NodeDecision:
    """在父运行的原事务内读取受信派发并推进一次协同波次。

    rev 可以是计划修订或来自 M09 已提交检查点的计划摘要。重启后按摘要恢复。
    read 必须按 M09 当前主体、父租约、发生号与取消状态复查准入，返回
    受权 M07 固定图和原批次。失败时由调用方回滚，不在本端补发或重试。
    """
    if not conn.in_transaction():
        raise DomainError(ErrorCode.STALE_FENCE, "协同派发缺少父运行事务")
    auth = Authority.model_validate(auth)
    rev = (
        executor.delegator.plans.restore(conn, auth, rev)
        if isinstance(rev, str)
        else PlanRevision.model_validate(rev)
    )
    graph, batch = read(conn, auth, rev, node_id)
    ir = CompiledIR.model_validate(graph)
    proposal = Proposal.model_validate(batch)
    node, inputs = resolve_collaboration(catalog, ir, proposal, node_id, auth, rev)
    return executor.advance(conn, auth, rev, node, inputs, outer=proposal.pin)
