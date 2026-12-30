"""固定工作流的一次无阻塞推进。

每次都从 M09 重新读取已授权检查点，M08 只返回同一版本下可以原子提交的提议。
"""

from collections.abc import Callable
from typing import Any
from uuid import UUID

from pydantic import Field

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.agent_runtime.schema import validate_payload
from industrial_ai.runtime.task_engine.contracts import RunStatus, StepStatus
from industrial_ai.runtime.task_engine.leases import Output
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog, NodeTypeSpec
from industrial_ai.runtime.workflow_definition.compiler import CompiledIR
from industrial_ai.runtime.workflow_definition.contracts import (
    Contract,
    Edge,
    Key,
    Node,
    Version,
    digest,
)
from industrial_ai.runtime.workflow_definition.expressions import compatible, value_type
from industrial_ai.runtime.workflow_definition.release import Bound, Fingerprint
from industrial_ai.runtime.workflow_engine.calls import (
    LINK_REFS,
    Frame,
    LinkCommand,
    LinkView,
    Resume,
    follow,
    prepare,
)
from industrial_ai.runtime.workflow_engine.contracts import (
    ExecutionDecision,
    NodeInputSnapshot,
    Snapshot,
)
from industrial_ai.runtime.workflow_engine.decisions import _bindings, _collect, decide, project


class RunView(Contract):
    """运行服务交付的权威视图。

    由运行和任务表联合构建，绝不从 HTTP 反序列化。
    """

    workflow_id: UUID
    pin: Bound
    snapshot: Snapshot


class Intent(Contract):
    """M09 预留的节点工作权与输入引用。

    预留不投递外部动作，必须与调度提交共用同一幂等域。
    """

    frame: Frame
    payload: Output
    intent_ref: UUID


class Pending(Contract):
    """已由 M09 持久化的唯一关联。

    事件只可唤醒，不能替代关联回执。
    """

    link_id: UUID
    command: LinkCommand


class ServiceCall(Contract):
    """受审业务节点的派发请求。

    M09 校验输入和预算后再投递到固定执行器，M08 不执行任何外部写入。
    """

    node_id: Key
    executor_key: str
    executor_version: str
    input_digest: Fingerprint
    permission_digest: Fingerprint


class Proposal(Contract):
    """交给 M09 的检查点转换提议。

    本地结果、跳过节点、分支和赋值预期版本必须原子落地。
    """

    pin: Bound
    decision: ExecutionDecision
    local: dict[Key, dict[str, Any]] = Field(default_factory=dict, repr=False)
    calls: tuple[LinkCommand, ...] = ()
    services: tuple[ServiceCall, ...] = ()
    resumed: Resume | None = None
    resumed_node: Key | None = None

    def key(self) -> str:
        """为同一个检查点版本的同一个逻辑动作生成唯一标识。

        临时输入对象引用和租约不影响去重，版本冲突仍需 M09 拒绝。
        """
        return digest(
            [
                str(self.decision.run_id),
                self.decision.expected_revision,
                self.pin.model_dump(mode="json"),
                self.resumed_node,
                str(self.resumed.link_id) if self.resumed else None,
            ]
        )


def resolve_service(
    catalog: NodeCatalog,
    ir: CompiledIR,
    proposal: Proposal,
    node_id: str,
    run_id: UUID,
    expected_kind: str,
) -> tuple[Node, NodeInputSnapshot]:
    """将专业节点派发与已登记的 M09 批次、固定图和执行器一一对应。

    同一服务不能在一个批次中同时拥有执行结果、子调用或跳过决定。
    节点的业务输入和当前权限仍由对应领域服务单独核对。
    """
    decision = proposal.decision
    graph = ir.graph
    nodes = [n for n in graph.nodes if n.node_id == node_id]
    ready = [item for item in decision.ready if item.node_id == node_id]
    calls = [call for call in proposal.services if call.node_id == node_id]
    if (
        len(nodes) != 1
        or nodes[0].type_key != expected_kind
        or len(ready) != 1
        or len(calls) != 1
        or node_id in proposal.local
        or node_id in decision.skip
        or node_id in decision.cancel
        or any(c.node_id == node_id for c in proposal.calls)
        or proposal.resumed is not None
        or decision.action != "advance"
        or decision.run_id != run_id
        or not proposal.pin.manifest_id.int
        or not proposal.pin.revision_id.int
        or decision.ir_digest != proposal.pin.ir_digest
        or decision.ir_digest != ir.fingerprint()
        or graph.semantic_digest() != ir.semantic_digest
        or catalog.definitions(graph) != ir.node_digests
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "专业节点派发与当前固定图不一致")
    node, item, service = nodes[0], ready[0], calls[0]
    spec = catalog.inspect(node, enabled=True)
    if (
        service.executor_key != spec.executor_key
        or service.executor_version != spec.executor_version
        or service.permission_digest != ir.permission_digests.get(node_id)
        or service.permission_digest != item.evidence_digest
        or service.input_digest != digest(item.values)
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "执行器、输入或许可与服务派发不符")
    return node, item


class Applied(Contract):
    """已由运行权威确认的检查点提交回执。

    提交成功或已去重的重放必须指向同一次转换。
    """

    run_id: UUID
    key: str
    revision: Version


def _check_pending_input(ir: CompiledIR, view: Snapshot, node: Node, command: LinkCommand) -> None:
    """重放纯输入绑定，防止已登记的调用被其他版本或未命中的分支替换。

    等待中的父运行不会进入常规就绪计算。仅依据同一检查点的成功前驱重建
    输入摘要，不重新预留节点、不调用执行器，也不把关联记录中的值写回快照。
    """
    nodes = {item.node_id: item for item in ir.graph.nodes}
    outgoing: dict[str, list[Edge]] = {key: [] for key in nodes}
    incoming = []
    for edge in ir.graph.edges:
        outgoing[edge.source].append(edge)
        if edge.target == node.node_id:
            incoming.append(edge)
    # 当前四种具有回执的节点只有一个控制输入。未来多前驱节点需单独定义归并策略。
    if len(incoming) != 1:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "等待节点的控制路径无效")
    source = view.steps.get(incoming[0].source)
    if (
        source is None
        or source.status != StepStatus.SUCCEEDED
        or source.edge_id not in (None, incoming[0].edge_id)
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "等待节点不属于已选路径")
    scope = _collect(ir, view, nodes, outgoing, validate_payload)
    if digest(_bindings(node, scope)) != command.input.digest:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "待办输入与检查点不一致")


def collaboration_goal(values: dict[str, Any]) -> UUID:
    """N04 的目标端口只承载已授权业务对象的规范引用。

    入口 Schema 仅能限制字符串的长度。派发前拒绝自由文本、空标识和隐藏附加字段，
    真实目标是否属于计划与授权范围，仍在协同端口按本次工作权检查。
    """
    raw = values.get("goal")
    try:
        ref = UUID(raw) if type(raw) is str and len(raw) == 36 else None
    except ValueError:
        ref = None
    if set(values) == {"goal"} and ref is not None and ref.int and str(ref) == raw:
        return ref
    raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "协同目标须为受权对象引用")


class WorkflowDriver:
    """一个实例仅持有服务端口，不保存任何业务状态。

    权限校验、并发控制、任务派发、等待关联及副作用回执由 M09 负责。
    """

    def __init__(
        self,
        catalog: NodeCatalog,
        *,
        load: Callable[[UUID], RunView],
        resolve: Callable[[UUID, Bound], CompiledIR],
        submit: Callable[[Proposal], Applied],
        reserve: Callable[[RunView, NodeInputSnapshot], Intent] | None = None,
        authorize: Callable[[Frame, Node, Output], UUID] | None = None,
        mapper: Callable[[UUID, dict[str, Any]], dict[str, Any]] | None = None,
        probe: Callable[[NodeTypeSpec], bool] | None = None,
    ):
        """装配受权端口，未具备的执行能力拒绝运行。

        resolve 应固定使用 WorkflowPublisher.resolve(..., pinned=True)。
        """
        self._catalog = catalog
        self._load = load
        self._resolve = resolve
        self._submit = submit
        self._reserve = reserve
        self._authorize = authorize
        self._mapper = mapper
        self._probe = probe

    def _read(self, run_id: UUID) -> tuple[RunView, CompiledIR, ExecutionDecision]:
        """在每次推进和恢复时重查发布、权限、图和节点可用性。

        检查点引用旧图时不能通过改读当前版本继续推进。
        """
        view = RunView.model_validate(self._load(run_id))
        snapshot = view.snapshot
        if snapshot.run_id != run_id or snapshot.ir_digest != view.pin.ir_digest:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "运行固定版本与请求不符")
        ir = CompiledIR.model_validate(self._resolve(view.workflow_id, view.pin))
        if ir.workflow_id != view.workflow_id or ir.node_digests != self._catalog.definitions(
            ir.graph
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "工作流部署发生变化")
        for node in ir.graph.nodes:
            self._catalog.inspect(node, enabled=True)
        return view, ir, decide(ir, snapshot, check=validate_payload)

    def _apply(self, proposal: Proposal) -> Applied:
        """只接受当前命令和对应运行的提交结果。

        超时、迟到和结果未知不由 M08 自行推断成功或重新派发。
        """
        ack = Applied.model_validate(self._submit(proposal.model_copy(deep=True)))
        if (
            ack.run_id != proposal.decision.run_id
            or ack.key != proposal.key()
            or ack.revision <= proposal.decision.expected_revision
        ):
            raise DomainError(ErrorCode.STALE_FENCE, "提交回执与检查点不匹配")
        return ack

    def advance(self, run_id: UUID) -> Applied | None:
        """提交最多一个调度批次，等待期间直接交还工作线程。

        纯节点先计算不产生副作用的结果，调用节点仅登记待发送的意图。
        """
        view, ir, decision = self._read(run_id)
        if decision.action == "wait":
            return None
        nodes = {n.node_id: n for n in ir.graph.nodes}
        local = {}
        calls = []
        parent: Frame | None = None
        intents: set[UUID] = set()
        steps: set[UUID] = set()
        services = []
        for item in decision.ready:
            node = nodes[item.node_id]
            if node.type_key in {"agent", "subworkflow", "llm", "human_confirm"}:
                if not self._reserve or not self._authorize:
                    raise DomainError(ErrorCode.NODE_DISABLED, "缺少运行端口")
                intent = Intent.model_validate(
                    self._reserve(view.model_copy(deep=True), item.model_copy(deep=True))
                )
                frame = intent.frame
                if (
                    frame.lease.run_id != run_id
                    or frame.revision != view.snapshot.revision
                    or frame.checkpoint.release_id != view.pin.manifest_id
                    or frame.checkpoint.input_digest != digest(view.snapshot.inputs)
                ):
                    raise DomainError(ErrorCode.STALE_FENCE, "调用工作权过期或来源不一致")
                # 同批预留可有独立租约和期限，但父身份、祖先与原始输入必须相同。
                # 在授权该路调用前拒绝混用，避免把其他租户的预算并入当前提交。
                if parent is not None and (
                    frame.tenant_id != parent.tenant_id
                    or frame.project_id != parent.project_id
                    or frame.principal_id != parent.principal_id
                    or frame.root_run_id != parent.root_run_id
                    or frame.identities != parent.identities
                    or frame.checkpoint.input_ref != parent.checkpoint.input_ref
                ):
                    raise DomainError(ErrorCode.STALE_FENCE, "并发预留不属于同一父运行")
                if intent.intent_ref in intents or frame.lease.step_id in steps:
                    raise DomainError(ErrorCode.STALE_FENCE, "并发预留不能复用工作权或意图")
                parent = frame
                intents.add(intent.intent_ref)
                steps.add(frame.lease.step_id)
                calls.append(
                    prepare(
                        ir,
                        frame,
                        item,
                        payload=intent.payload,
                        intent_ref=intent.intent_ref,
                        authorize=self._authorize,
                    )
                )
                continue
            if node.type_key in {
                "collaboration",
                "retrieval",
                "parser",
                "fact_extract",
                "metric",
                "skill",
                "tool",
                "review",
                "artifact",
            }:
                spec = self._catalog.inspect(node, enabled=True)
                if node.type_key == "collaboration":
                    collaboration_goal(item.values)
                if not item.evidence_digest or not self._probe or self._probe(spec) is not True:
                    raise DomainError(ErrorCode.NODE_DISABLED, "业务执行器未接通")
                services.append(
                    ServiceCall(
                        node_id=node.node_id,
                        executor_key=spec.executor_key,
                        executor_version=spec.executor_version,
                        input_digest=digest(item.values),
                        permission_digest=item.evidence_digest,
                    )
                )
                continue
            output = project(node, item, self._catalog, mapper=self._mapper)
            expected = ir.output_types[node.node_id]
            if node.type_key in {"start", "end"}:
                validate_payload(
                    output,
                    ir.graph.input_schema if node.type_key == "start" else ir.graph.output_schema,
                )
            elif output.keys() != expected.keys() or any(
                not compatible(expected[k], value_type(v)) for k, v in output.items()
            ):
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "结果与工作流输出合同不符")
            local[node.node_id] = output
        return self._apply(
            Proposal(
                pin=view.pin,
                decision=decision,
                local=local,
                calls=tuple(calls),
                services=tuple(services),
            )
        )

    def wake(
        self,
        run_id: UUID,
        node_id: str,
        *,
        pending: Callable[[RunView, str], Pending],
        read: Callable[[LinkCommand], LinkView],
    ) -> Applied | None:
        """由 M09 唤醒待办或子任务时只读一次权威关联。

        重复通知命中终态即退出，不依赖事件携带的输出、布尔值或子任务版本。
        """
        view, ir, decision = self._read(run_id)
        step = view.snapshot.steps.get(node_id)
        if step is None or step.status not in {StepStatus.WAITING_CHILD, StepStatus.WAITING_HUMAN}:
            return None
        # 迟到通知不能读取已暂停或终止的任务。未知回执优先交还 M09 对账，
        # 无需先查找可能已被收回的人工待办或子工作流关联。
        status = view.snapshot.status
        if status not in {
            RunStatus.RUNNING,
            RunStatus.WAITING_CHILD,
            RunStatus.WAITING_HUMAN,
            RunStatus.CANCEL_REQUESTED,
            RunStatus.WAITING_RECONCILIATION,
        }:
            return None
        if decision.action == "reconcile":
            return self._apply(Proposal(pin=view.pin, decision=decision))
        if status == RunStatus.WAITING_RECONCILIATION:
            return None
        if status in {RunStatus.WAITING_CHILD, RunStatus.WAITING_HUMAN} and (
            (status == RunStatus.WAITING_HUMAN) != (step.status == StepStatus.WAITING_HUMAN)
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "父运行与节点等待类型不一致")
        stored = Pending.model_validate(pending(view.model_copy(deep=True), node_id))
        command = stored.command
        node = next((n for n in ir.graph.nodes if n.node_id == node_id), None)
        if (
            node is None
            or node.type_key != command.kind
            or UUID(str(node.config[LINK_REFS[command.kind]])) != command.target_ref
            or command.node_id != node_id
            or command.parent_run_id != run_id
            or command.effect.slot != "workflow"
            or command.approval_digest != ir.permission_digests.get(node_id)
            or (step.status == StepStatus.WAITING_HUMAN) != (node.type_key == "human_confirm")
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "唤醒与当前待处理动作不一致")
        if status != RunStatus.CANCEL_REQUESTED:
            _check_pending_input(ir, view.snapshot, node, command)
        resume = follow(
            command, parent_status=view.snapshot.status, read=read, expected_link=stored.link_id
        )
        if resume.action == "wait":
            return None
        # 一个唤醒事务只能处理已登记的待办。其他就绪节点留待下一次推进。
        action = "cancel" if resume.action == "cancel" else "wait"
        only = ExecutionDecision.model_validate(
            {
                "run_id": run_id,
                "ir_digest": ir.fingerprint(),
                "expected_revision": view.snapshot.revision,
                "action": action,
            }
        )
        return self._apply(
            Proposal(pin=view.pin, decision=only, resumed=resume, resumed_node=node_id)
        )
