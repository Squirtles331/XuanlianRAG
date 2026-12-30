"""基于有向无环图、支配集合和受信资源清单的 M07 静态编译器。

编译只生成固定图和可追溯错误，不开始任务。动态引用必须由调用方
在同一授权快照中解析，不能通过客户端提供的版本声明提升权限。
"""

from collections.abc import Callable
from graphlib import CycleError, TopologicalSorter
from typing import NoReturn
from uuid import UUID

from pydantic import Field

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog, NodeTypeSpec
from industrial_ai.runtime.workflow_definition.contracts import (
    Contract,
    Edge,
    Key,
    Limits,
    Node,
    ValueType,
    WorkflowRevision,
    digest,
)
from industrial_ai.runtime.workflow_definition.expressions import (
    compatible,
    expression,
    path,
    value_type,
)


class Permission(Contract):
    """受信资源端口返回的本次节点授权快照，禁止从编译请求体接收。

    approval_digest 绑定精确依赖、委派、目标、预算和授权版本。涉及子运行时，
    child_paths 必须包含经 M04 展开的所有智能体及子工作流调用路径。
    """

    node_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    approval_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    inputs: dict[Key, ValueType] = Field(default_factory=dict)
    outputs: dict[Key, ValueType] = Field(default_factory=dict)
    child_paths: tuple[tuple[UUID, ...], ...] = Field(default=(), max_length=256)
    formal_gate: bool = Field(default=False, strict=True)


class CompiledIR(Contract):
    """按规范顺序保存可重算的编译结果。

    IR 不包含画布、凭据或执行器对象，消费者每次均需核对外部固定摘要。
    """

    compiler_version: str = "1.0"
    workflow_id: UUID
    graph: WorkflowRevision = Field(repr=False)
    semantic_digest: str
    order: tuple[Key, ...]
    dependencies: dict[Key, tuple[Key, ...]]
    node_digests: dict[Key, str]
    permission_digests: dict[Key, str]
    output_types: dict[Key, dict[str, str]]

    def fingerprint(self) -> str:
        """覆盖编译器版本、源图、拓扑和所有受信快照。

        外部清单必须固定返回的指纹，不能相信调用者自报的摘要。
        """
        return digest(self.model_dump(mode="json"))


class Issue(Contract):
    """向设计器展示的可定位编译错误。

    只传递图内的合法标识和固定诊断文案。
    """

    code: ErrorCode
    node_id: str | None = None
    edge_id: str | None = None
    port: str | None = None
    path: str | None = None
    message: str


class InvalidFlow(DomainError):
    """携带结构化诊断的位置错误。

    权限拒绝只显示节点位置，隐藏未授权资源的真实标识。
    """

    def __init__(self, issue: Issue) -> None:
        """附加受限位置供通用错误处理使用。

        不附加表达式内容或任何业务正文。
        """
        self.issue = issue
        details = [
            ErrorDetail(type=k, message=v)
            for k, v in issue.model_dump().items()
            if k not in {"code", "message"} and v is not None
        ]
        super().__init__(issue.code, issue.message, details, retryable=False)


def _fail(
    message: str,
    node: str | None = None,
    edge: str | None = None,
    port: str | None = None,
    field: str | None = None,
    code: ErrorCode = ErrorCode.FLOW_INVALID,
) -> NoReturn:
    """构造首个确定性失败位置。

    不输出半成品 IR，避免调用者误用。
    """
    raise InvalidFlow(
        Issue(message=message, node_id=node, edge_id=edge, port=port, path=field, code=code)
    )


def _order(before: dict[str, set[str]]) -> tuple[str, ...]:
    """使用标准库检环，并按节点标识固定同一就绪层的顺序。

    调度方不应将拓扑列表解释为一条强制串行的运行记录。
    """
    sorter = TopologicalSorter({k: tuple(sorted(v)) for k, v in sorted(before.items())})
    try:
        sorter.prepare()
    except CycleError as exc:
        _fail("图含有环", exc.args[1][0])
    result = []
    while sorter.is_active():
        layer = sorted(sorter.get_ready())
        result.extend(layer)
        sorter.done(*layer)
    return tuple(result)


class Compiler:
    """实例按受信环境上限和权限解析端口构造。

    编译器保留纯结构节点的本地判断权，专业节点没有实时授权时全部拒绝。
    """

    def __init__(
        self,
        catalog: NodeCatalog,
        *,
        limits: Limits | None = None,
        resolve: Callable[[UUID, Node], Permission] | None = None,
    ) -> None:
        """选择部署约束及受信依赖解析端。

        实际解析必须查验节点所需资源、预算及子图闭包，不能从图中直接读取授权。
        """
        self.catalog = catalog
        self._limits = Limits.model_validate(limits or Limits())
        self._resolve = resolve

    def _policy(
        self, workflow_id: UUID, node: Node, spec: NodeTypeSpec, limits: Limits
    ) -> Permission | None:
        """将所有资源型节点绑定到当前发布、能力审批和业务合同。

        即使图中没有审核节点，正式成果也必须绑定中央审核门禁。
        """
        nid = node.node_id
        if spec.budget_policy == "required" and node.budget_ref is None:
            _fail("缺少节点预算", nid, field="budget_ref", code=ErrorCode.BUDGET_PENDING)
        if node.type_key in {"start", "end", "condition", "parallel", "merge", "assignment"}:
            if node.budget_ref is not None:
                _fail("内置节点不得指定外部预算", nid)
            return None
        if not self._resolve:
            _fail("未接入节点授权", nid, code=ErrorCode.ACL_DENIED)
        try:
            granted = Permission.model_validate(
                self._resolve(workflow_id, node.model_copy(deep=True))
            )
        except (TypeError, ValueError):
            _fail("依赖授权无效", nid, code=ErrorCode.ACL_DENIED)
        except DomainError as exc:
            if exc.retryable:
                raise
            _fail("依赖授权不可用", nid, code=exc.code)
        if granted.node_digest != digest(node.model_dump(mode="json")):
            _fail("授权与节点配置不一致", nid, code=ErrorCode.VERSION_CONFLICT)
        if (
            node.type_key == "artifact"
            and node.config["mode"] == "formal"
            and not granted.formal_gate
        ):
            _fail("正式成果缺少中央审核", nid, code=ErrorCode.REVIEW_BLOCKED)
        if node.type_key in {"subworkflow", "agent", "collaboration"} and not granted.child_paths:
            _fail("缺少子调用路径证明", nid)
        for chain in granted.child_paths:
            if (
                not chain
                or any(not resource.int for resource in chain)
                or len(chain) >= limits.max_depth
                or len(set(chain)) != len(chain)
                or workflow_id in chain
            ):
                _fail("子流程深度或递归不合法", nid, field="config")
        return granted

    def compile(self, workflow_id: UUID, revision: WorkflowRevision) -> CompiledIR:
        """生成有界的不可变快照，按拓扑顺序检查所有赋值和读取。

        每条边都必须使业务节点从唯一入口可达并可到达唯一出口。
        在无环图中该条件可由唯一入度零、出度零和所有端口基数共同保证。
        """
        if not isinstance(workflow_id, UUID) or not workflow_id.int:
            _fail("工作流身份未绑定", field="workflow_id")
        raw = WorkflowRevision.model_validate(revision)
        graph = WorkflowRevision.model_validate(raw.semantic())
        limits = graph.limits
        if (
            limits.max_nodes > self._limits.max_nodes
            or limits.max_depth > self._limits.max_depth
            or limits.max_parallel > self._limits.max_parallel
        ):
            _fail("工作流不能放宽部署限制", field="limits", code=ErrorCode.PLAN_LIMIT)
        nodes = {n.node_id: n for n in graph.nodes}
        for kind in ("start", "end"):
            if sum(n.type_key == kind for n in graph.nodes) != 1:
                _fail("入口与出口必须各有一个", field="nodes")
        specs = {}
        for node in graph.nodes:
            try:
                specs[node.node_id] = self.catalog.inspect(node, enabled=True)
            except DomainError as exc:
                _fail("节点协议、版本或启用状态无效", node.node_id, field="type_key", code=exc.code)

        incoming: dict[str, list[Edge]] = {k: [] for k in nodes}
        outgoing: dict[str, list[Edge]] = {k: [] for k in nodes}
        for edge in graph.edges:
            if edge.source not in nodes or edge.target not in nodes:
                _fail("连线引用未知节点", edge=edge.edge_id)
            if edge.source_port != "out" or edge.target_port != "in":
                _fail("控制边端口错误", edge.source, edge.edge_id, edge.source_port)
            incoming[edge.target].append(edge)
            outgoing[edge.source].append(edge)
        before = {k: {e.source for e in edges} for k, edges in incoming.items()}
        order = _order(before)
        for key in order:
            node = nodes[key]
            spec = specs[key]
            outs = outgoing[key]
            for group, bounds, port in (
                (incoming[key], spec.incoming, "in"),
                (outs, spec.outgoing, "out"),
            ):
                if not bounds[0] <= len(group) <= bounds[1]:
                    _fail("节点不可达或控制边基数不满足协议", key, port=port)
            if len(before[key]) != len(incoming[key]):
                _fail("同一前驱不能重复计入汇合", key, port="in")
            if node.type_key == "condition":
                if (
                    len({e.order for e in outs}) != len(outs)
                    or outs[-1].condition is not None
                    or any(e.condition is None for e in outs[:-1])
                ):
                    _fail("条件边必须独立排序并在最后提供唯一缺省边", key, port="out")
            elif any(e.condition is not None for e in outs):
                _fail("只有条件节点允许条件表达式", key, port="out")
            if node.type_key == "parallel" and len(outs) > limits.max_parallel:
                _fail("并行分支超过局部上限", key)
            if node.error_policy == "optional" and (
                node.type_key not in {"transform", "retrieval", "llm"}
                or len(outs) != 1
                or nodes[outs[0].target].type_key != "merge"
            ):
                _fail("只有非关键分支末端可以选择容错", key)
            if node.type_key == "merge":
                strategy = node.config["strategy"]
                optional = [nodes[k].error_policy == "optional" for k in before[key]]
                if (
                    (strategy == "FIRST_VALID" and not all(optional))
                    or (strategy == "OPTIONAL_PARTIAL" and not any(optional))
                    or (
                        strategy != "OPTIONAL_PARTIAL"
                        and strategy != "FIRST_VALID"
                        and any(optional)
                    )
                ):
                    _fail("合并策略与分支容错声明不一致", key)

        # 交集给出所有路径保证已执行的节点。并集只证明拓扑在先，
        # 不能把未选分支的值自动提升为必需来源。
        dom: dict[str, set[str]] = {}
        ancestors: dict[str, set[str]] = {}
        for key in order:
            parents = before[key]
            dom[key] = set.intersection(*(dom[p] | {p} for p in parents)) if parents else set()
            ancestors[key] = set.union(*(ancestors[p] | {p} for p in parents)) if parents else set()

        variables = {v.name: v for v in graph.variables}
        inputs = graph.input_schema.get("properties", {})
        writers: dict[str, str] = {}
        for variable in graph.variables:
            if variable.mutable and variable.source is None:
                continue
            if variable.mutable or not variable.source or not variable.source.startswith("input."):
                _fail("变量只允许绑定输入或声明为单写变量", field="variables")
            field = variable.source[6:]
            if (
                field not in graph.input_schema.get("required", [])
                or inputs[field]["type"] != variable.type
            ):
                _fail("输入别名必须引用已声明的必填同型字段", field="variables")
        for node in graph.nodes:
            if node.type_key == "assignment":
                name = str(node.config["variable"])
                if name not in variables or not variables[name].mutable or name in writers:
                    _fail(
                        "赋值目标未声明、只读或存在多写冲突",
                        node.node_id,
                        code=ErrorCode.VARIABLE_CONFLICT,
                    )
                writers[name] = node.node_id

        outputs: dict[str, dict[str, str]] = {}
        permissions = {}
        for key in order:
            node = nodes[key]
            spec = specs[key]
            grant = self._policy(workflow_id, node, spec, limits)
            if grant:
                permissions[key] = grant.approval_digest
            required = {k: v["type"] for k, v in spec.input_schema["properties"].items()}
            produced = {k: v["type"] for k, v in spec.output_schema["properties"].items()}
            if node.type_key == "start":
                produced = {k: v["type"] for k, v in inputs.items()}
            if node.type_key == "end":
                required = {
                    k: v["type"] for k, v in graph.output_schema.get("properties", {}).items()
                }
            if node.type_key == "assignment":
                required = {"value": variables[str(node.config["variable"])].type}
                produced = {"value": required["value"]}
            if grant:
                # 清单可补足动态端口，但不能扩大固定节点的封闭协议。
                # 分别按输入、输出的目录声明检查，避免放宽一侧时连带另一侧。
                for ports, approved, schema in (
                    (required, grant.inputs, spec.input_schema),
                    (produced, grant.outputs, spec.output_schema),
                ):
                    for name, typ in sorted(approved.items()):
                        if name not in ports and schema.get("additionalProperties") is not True:
                            _fail("固定节点不允许追加端口", key, port=name)
                        if name in ports and ports[name] != typ:
                            _fail("已发布的端口类型与目录不符", key, port=name)
                    ports.update(approved)
            if node.output_ports and node.output_ports != produced:
                _fail("输出端口声明与合同不一致", key, field="output_ports")
            if node.type_key == "merge":
                if not node.input_bindings.keys() <= before[key]:
                    _fail("合并输入必须以直接分支为键", key)
            elif required.keys() != node.input_bindings.keys():
                _fail("输入端口与协议不一致", key, field="input_bindings")

            def resolve(ref: str, optional: bool, *, at: str = key) -> str:
                """按当前节点所在路径校验来源和可选性。

                向后引用、同节点引用和无支配关系的必需引用都拒绝。
                """
                parts = path(ref)
                producer: str | None = None
                kind: str
                if parts[0] == "input":
                    schema = inputs.get(parts[1])
                    if not schema or (
                        not optional and parts[1] not in graph.input_schema.get("required", [])
                    ):
                        raise DomainError(ErrorCode.FLOW_INVALID, "输入不可用")
                    if len(parts) == 3:
                        if schema["type"] != "array" or (
                            not optional and int(parts[2]) >= schema.get("minItems", 0)
                        ):
                            raise DomainError(ErrorCode.FLOW_INVALID, "下标不能保证有效")
                        return str(schema["items"]["type"])
                    return str(schema["type"])
                if parts[0] == "vars":
                    if len(parts) != 2 or parts[1] not in variables:
                        raise DomainError(ErrorCode.FLOW_INVALID, "运行变量未声明")
                    declaration = variables[parts[1]]
                    if not declaration.mutable:
                        return declaration.type
                    producer = writers.get(parts[1])
                    kind = declaration.type
                else:
                    producer = parts[1]
                    if (
                        len(parts) != 4
                        or producer not in outputs
                        or parts[3] not in outputs[producer]
                    ):
                        raise DomainError(ErrorCode.FLOW_INVALID, "输出未定义")
                    if nodes[producer].type_key == "start":
                        return resolve("input." + parts[3], optional, at=at)
                    kind = outputs[producer][parts[3]]
                if (
                    producer is None
                    or producer not in ancestors[at]
                    or (
                        not optional
                        and (producer not in dom[at] or nodes[producer].error_policy == "optional")
                    )
                ):
                    raise DomainError(ErrorCode.FLOW_INVALID, "引用未支配当前节点")
                return kind

            for port, binding in node.input_bindings.items():
                try:
                    kind = resolve(binding.ref, binding.optional)
                    # 合并结果以分支为证据来源，不能用另一分支的输出或赋值冒名。
                    # 两路共用的上游数据仍可引用，判断范围限于本分支及其祖先。
                    if node.type_key == "merge":
                        source = path(binding.ref)
                        producer = None
                        if source[0] == "nodes":
                            producer = source[1]
                        elif source[0] == "vars":
                            producer = writers.get(source[1])
                        if (
                            producer is not None
                            and producer != port
                            and producer not in ancestors[port]
                        ):
                            _fail("合并数据来源与分支不一致", key, port=port)
                    if (
                        (port in required and not compatible(required[port], kind))
                        or (
                            binding.optional
                            and not binding.use_default
                            and node.type_key != "merge"
                        )
                        or (
                            binding.use_default
                            and not compatible(kind, value_type(binding.default))
                        )
                    ):
                        _fail("绑定类型或缺失策略不正确", key, port=port, field="input_bindings")
                except DomainError:
                    _fail("引用的类型、来源或可选性错误", key, port=port, field="input_bindings")
            for edge in outgoing[key]:
                if edge.condition is not None:
                    try:
                        expression(edge.condition, resolve)
                    except DomainError:
                        _fail("条件表达式类型或来源错误", key, edge.edge_id, field="condition")
            outputs[key] = produced
        return CompiledIR(
            workflow_id=workflow_id,
            graph=graph,
            semantic_digest=graph.semantic_digest(),
            order=order,
            dependencies={key: tuple(sorted(parents)) for key, parents in before.items()},
            node_digests=self.catalog.definitions(graph),
            permission_digests=permissions,
            output_types=outputs,
        )
