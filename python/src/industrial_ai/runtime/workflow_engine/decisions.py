"""按 M09 当前快照计算确定性前沿、分支、合并、赋值和映射。

所有输入均来自调用方已经重新授权的对象。模块不触发 RPC，不改写计费、
运行、变量或任务表。状态传播每次只前进一步，接收方必须持有工作权并复查 CAS。
"""

from collections.abc import Callable, Mapping
from copy import deepcopy
from typing import Any
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.contracts import RunStatus, StepStatus
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog, Registration
from industrial_ai.runtime.workflow_definition.compiler import CompiledIR
from industrial_ai.runtime.workflow_definition.contracts import Edge, Node, canonical
from industrial_ai.runtime.workflow_definition.expressions import (
    MISSING,
    compatible,
    expression,
    lookup,
    value_type,
)
from industrial_ai.runtime.workflow_engine.contracts import (
    ExecutionDecision,
    MergePolicy,
    NodeInputSnapshot,
    Snapshot,
    StepView,
)

type CheckPayload = Callable[[dict[str, Any], dict[str, Any]], None]
_DONE = frozenset(
    {StepStatus.SUCCEEDED, StepStatus.FAILED, StepStatus.CANCELLED, StepStatus.SKIPPED}
)
_BUSY = frozenset(
    {
        StepStatus.READY,
        StepStatus.DISPATCHED,
        StepStatus.RUNNING,
        StepStatus.WAITING_CHILD,
        StepStatus.WAITING_HUMAN,
        StepStatus.RETRY_WAIT,
    }
)
_CONTROL = {"condition", "parallel", "assignment", "merge"}


def _control(values: Mapping[str, Any]) -> Mapping[str, Any]:
    """输出只携带已求值的合并结果、赋值提案或空的控制响应。

    条件边选择和变量版本在独立字段中由 M09 持久化。
    """
    return deepcopy(dict(values))


def control_nodes() -> tuple[Registration, ...]:
    """向组合根提供四种已实现的确定性控制节点。

    受审变换器需单独提供，不能从节点配置装载处理代码。
    """
    return tuple(
        Registration(s.key, s.version, s.executor_key, s.executor_version, _control)
        for s in NodeCatalog().types()
        if s.key in _CONTROL
    )


def _read(ref: str, optional: bool) -> str:
    """执行阶段禁止改走缺少快照的静态推断。

    实际读取只能根据变量命名空间执行。
    """
    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "缺少表达式运行快照")


def _select(edges: list[Edge], scope: dict[str, Any]) -> str:
    """顺序执行条件并选择首个命中，最后一条是显式缺省边。

    不依赖字典顺序和并发完成时间。
    """
    for edge in edges:
        if edge.condition is None or expression(edge.condition, _read, scope):
            return edge.edge_id
    raise DomainError(ErrorCode.FLOW_INVALID, "条件节点没有可选边")


def _collect(
    ir: CompiledIR,
    view: Snapshot,
    nodes: dict[str, Node],
    edges: dict[str, list[Edge]],
    check: CheckPayload,
) -> dict[str, Any]:
    """仅将持久的成功步骤投影进引用空间，拒绝不完整或不同版本的输出。

    单写变量必须与赋值步骤同一事务提交，禁止先写变量后恢复步骤的半提交。
    """
    check(view.inputs, ir.graph.input_schema)
    run_vars = {}
    written = set()
    outputs: dict[str, dict[str, Any]] = {}
    if not view.steps.keys() <= nodes.keys():
        raise DomainError(ErrorCode.VERSION_CONFLICT, "检查点含额外节点")
    for variable in ir.graph.variables:
        if not variable.mutable:
            run_vars[variable.name] = lookup(str(variable.source), {"input": view.inputs})
    scope = {"input": view.inputs, "nodes": outputs, "vars": run_vars}
    for name in ir.order:
        current = view.steps.get(name)
        if current is None:
            continue
        node = nodes[name]
        if current.status != StepStatus.SUCCEEDED:
            if current.output is not None or current.edge_id is not None:
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "非成功步骤含输出")
            continue
        result = current.output
        if result is None:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "成功步骤缺少输出对象")
        expected = ir.output_types[name]
        if node.type_key == "start":
            check(result, ir.graph.input_schema)
            if canonical(result) != canonical(view.inputs):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "入口输出与实际输入不符")
        elif node.type_key == "end":
            check(result, ir.graph.output_schema)
        elif result.keys() != expected.keys() or any(
            not compatible(expected[k], value_type(v)) for k, v in result.items()
        ):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "步骤输出端口与编译合同不符")
        if node.type_key == "assignment":
            var = str(node.config["variable"])
            value = view.variables.get(var)
            if (
                value is None
                or canonical(value.value) != canonical(result["value"])
                or value_type(value.value) != value_type(result["value"])
            ):
                raise DomainError(ErrorCode.VARIABLE_CONFLICT, "变量与赋值回执不符")
            run_vars[var] = value.value
            written.add(var)
        choice = _select(edges[name], scope) if node.type_key == "condition" else None
        if current.edge_id != choice:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "分支与已提交结果不一致")
        outputs[name] = {"output": result}
    if view.variables.keys() != written:
        raise DomainError(ErrorCode.VARIABLE_CONFLICT, "运行变量没有对应写入回执")
    return scope


def _bindings(node: Node, scope: dict[str, Any]) -> dict[str, Any]:
    """只解析已经编译的显式绑定，默认值仅在来源缺失时使用。

    不把业务空值、空字符串或零当作缺失。
    """
    if node.type_key == "start":
        return deepcopy(scope["input"])
    output = {}
    for key, binding in node.input_bindings.items():
        value = lookup(binding.ref, scope)
        if value is MISSING:
            if binding.use_default:
                value = binding.default
            elif binding.optional and node.type_key == "merge":
                continue
            else:
                raise DomainError(ErrorCode.FLOW_INVALID, "必需节点输入缺失")
        output[key] = deepcopy(value)
    return output


def _join(
    node: Node, parents: dict[str, StepView], nodes: dict[str, Node], scope: dict[str, Any]
) -> tuple[str, dict[str, Any], tuple[str, ...]]:
    """终态合并只观察命中的边。必需分支失败时不得以部分成功放行。

    FIRST_VALID 只对编译时已显式声明的非关键分支生效，以 M09 事件顺序仲裁，
    已发生的费用和回执即使发出取消建议也始终由 M09 保存。
    """
    if not parents or all(p.status == StepStatus.SKIPPED for p in parents.values()):
        return "skip", {}, ()
    strategy = MergePolicy(str(node.config["strategy"]))
    unfinished = tuple(sorted(k for k, v in parents.items() if v.status not in _DONE))
    failed = [
        k for k, v in parents.items() if v.status in (StepStatus.FAILED, StepStatus.CANCELLED)
    ]
    if strategy == MergePolicy.FIRST:
        winners = [k for k, v in parents.items() if v.status == StepStatus.SUCCEEDED]
        if not winners:
            return ("wait" if unfinished else "fail"), {}, ()
        # 序号属于 M09 事件，缺失或重复时不能按节点名字虚构先后顺序。
        orders = {parents[k].completion_order for k in winners}
        if None in orders or len(orders) != len(winners):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "分支完成事件序号缺失或冲突")
        winner = min(winners, key=lambda k: parents[k].completion_order or 0)
        parents = {winner: parents[winner]}
    elif unfinished:
        return "wait", {}, ()
    elif (
        failed
        and strategy != MergePolicy.TERMINAL
        and (
            strategy == MergePolicy.REQUIRED
            or any(nodes[k].error_policy != "optional" for k in failed)
            or len(failed) == len(parents)
        )
    ):
        return "fail", {}, ()
    mapped = _bindings(node, scope)
    results = []
    for key, source in sorted(parents.items()):
        record: dict[str, Any] = {"branch": key, "status": source.status.value}
        if source.status == StepStatus.SUCCEEDED:
            if not node.input_bindings:
                record["value"] = deepcopy(source.output)
            elif key in mapped:
                record["value"] = mapped[key]
        results.append(record)
    return "ready", {"results": results}, unfinished


def decide(ir: CompiledIR, snapshot: Snapshot, *, check: CheckPayload) -> ExecutionDecision:
    """产生绑定固定快照版本的一批互不写同一变量的建议。

    M09 应在每次提交时重验 IR、权限和租约。等待审批、子流程和对账期间
    不重复派发业务动作，不在工作进程等待外部终态。
    """
    try:
        ir = CompiledIR.model_validate(ir)
        view = Snapshot.model_validate(snapshot)
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "检查点或编译结果受损") from None
    if ir.fingerprint() != view.ir_digest or ir.graph.semantic_digest() != ir.semantic_digest:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "工作流与检查点不匹配")

    def result(action: str, **kwargs: Any) -> ExecutionDecision:
        """结果绑定检查点版本，重放时由 M09 判断是否仍适用。

        只携带本次建议，不声明已提交任何修改。
        """
        return ExecutionDecision.model_validate(
            {
                "run_id": view.run_id,
                "ir_digest": view.ir_digest,
                "expected_revision": view.revision,
                "action": action,
                **kwargs,
            }
        )

    if any(s.status == StepStatus.WAITING_RECONCILIATION for s in view.steps.values()):
        return result("reconcile")
    if view.status == RunStatus.CANCEL_REQUESTED:
        return result(
            "cancel",
            cancel=tuple(k for k in ir.order if k in view.steps and view.steps[k].status in _BUSY),
        )
    if view.status != RunStatus.RUNNING:
        return result("wait")

    nodes = {n.node_id: n for n in ir.graph.nodes}
    outgoing: dict[str, list[Edge]] = {k: [] for k in ir.order}
    incoming: dict[str, list[Edge]] = {k: [] for k in ir.order}
    for edge in ir.graph.edges:
        outgoing[edge.source].append(edge)
        incoming[edge.target].append(edge)
    scope = _collect(ir, view, nodes, outgoing, check)
    empty = StepView(status=StepStatus.PENDING)
    capacity = ir.graph.limits.max_parallel - sum(s.status in _BUSY for s in view.steps.values())
    ready: list[NodeInputSnapshot] = []
    skip = []
    cancel: list[str] = []
    warnings = set()
    for key in ir.order:
        node = nodes[key]
        current = view.steps.get(key, empty)
        parents = {}
        for edge in incoming[key]:
            parent = view.steps.get(edge.source, empty)
            if parent.status == StepStatus.SKIPPED or (
                parent.edge_id and edge.edge_id != parent.edge_id
            ):
                # 非命中边也要保留在全终态汇合的审计结果中，且不得携带源节点值。
                if node.type_key == "merge" and node.config["strategy"] == MergePolicy.TERMINAL:
                    parents[edge.source] = StepView(status=StepStatus.SKIPPED)
                continue
            parents[edge.source] = parent
        if node.type_key == "merge":
            mode, payload, losers = _join(node, parents, nodes, scope)
            if any(p.status in {StepStatus.FAILED, StepStatus.CANCELLED} for p in parents.values()):
                warnings.add("BRANCH_UNSUCCESSFUL")
        elif not parents and node.type_key != "start":
            mode, payload, losers = "skip", {}, ()
        elif any(s.status not in _DONE for s in parents.values()):
            mode, payload, losers = "wait", {}, ()
        elif any(s.status != StepStatus.SUCCEEDED for s in parents.values()):
            mode, payload, losers = "fail", {}, ()
        else:
            mode, payload, losers = "ready", {}, ()
        if current.status != StepStatus.PENDING:
            if (current.status == StepStatus.SKIPPED and mode != "skip") or (
                current.status != StepStatus.SKIPPED and mode != "ready"
            ):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "步骤与前驱状态不一致")
            # 持久化回执虽已通过端口类型检查，仍可能来自其他输入或未命中的分支。
            # 只重算内置确定性投影，绝不在恢复检查时重新调用变换器、模型或专业节点。
            if current.status == StepStatus.SUCCEEDED and node.type_key in {
                "assignment",
                "merge",
                "end",
            }:
                projected = payload if node.type_key == "merge" else _bindings(node, scope)
                if canonical(current.output) != canonical(projected):
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "步骤回执与已选分支输入不符")
            if not outgoing[key] and current.status in _DONE:
                if current.status != StepStatus.SUCCEEDED:
                    return result("fail", failed_node=key, error=ErrorCode.FLOW_INVALID)
                if any(s.status in _BUSY for s in view.steps.values()):
                    return result("wait")
                return result("complete", warnings=tuple(sorted(warnings)))
            continue
        if mode == "wait":
            continue
        if mode == "fail":
            return result("fail", failed_node=key, error=ErrorCode.FLOW_INVALID)
        if mode == "skip":
            skip.append(key)
            continue
        if len(ready) >= capacity:
            continue
        if node.type_key != "merge":
            payload = _bindings(node, scope)
        if node.type_key == "end":
            check(payload, ir.graph.output_schema)
        cancel.extend(losers)
        choice = _select(outgoing[key], scope) if node.type_key == "condition" else None
        assignment = node.type_key == "assignment"
        ready.append(
            NodeInputSnapshot(
                node_id=key,
                values=payload,
                evidence_digest=ir.permission_digests.get(key),
                selected_edge=choice,
                write_variable=str(node.config["variable"]) if assignment else None,
                expected_variable_version=0 if assignment else None,
            )
        )
    return result(
        "advance" if ready or skip else "wait",
        ready=tuple(ready),
        skip=tuple(skip),
        cancel=tuple(cancel),
        warnings=tuple(sorted(warnings)),
    )


def project(
    node: Node,
    prepared: NodeInputSnapshot,
    catalog: NodeCatalog,
    *,
    mapper: Callable[[UUID, dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """提交给 M09 前生成本地纯节点输出，赋值只返回待 CAS 的提案。

    变换器必须由可信组合根按固定资源解析且通过实时权限复核。
    专业动作不能通过本函数执行。
    """
    if prepared.node_id != node.node_id:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "输入与节点不符")
    if node.type_key == "transform":
        if not mapper or not prepared.evidence_digest:
            raise DomainError(ErrorCode.NODE_DISABLED, "变换器未授权")
        catalog.inspect(node, enabled=True)
        return mapper(UUID(str(node.config["mapper_ref"])), deepcopy(prepared.values))
    if node.type_key not in _CONTROL | {"start", "end"}:
        raise DomainError(ErrorCode.NODE_DISABLED, "专业节点需要专用受审端口")
    return dict(catalog.handler(node)(prepared.values))
