"""冻结的 P0 节点描述和部署侧执行器注册。

节点的键、版本和风险由目录决定。注册仅传递已审核的具体处理器，
不支持客户端上传脚本、任意模块路径和动态发现。
"""

import inspect
from collections.abc import Callable, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.runtime.workflow_definition.contracts import (
    Contract,
    Node,
    ValueType,
    WorkflowRevision,
    digest,
)

type Handler = Callable[[Mapping[str, Any]], Mapping[str, Any]]
type Effect = Literal["pure", "read", "candidate_write"]
type FieldType = Literal["ref", "name", "mode", "format", "strategy", "variable", "flag"]


class NodeTypeSpec(Contract):
    """固定节点类型协议，描述控制边基数和业务值结构。

    输入输出对象字段表示业务绑定，控制边的 in 与 out 只控制执行先后。
    """

    code: str
    key: str
    version: Literal["1"] = "1"
    schema_version: Literal["1.0"] = "1.0"
    config_schema: dict[str, Any]
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    incoming: tuple[int, int]
    outgoing: tuple[int, int]
    executor_key: str
    executor_version: Literal["1"] = "1"
    required_capabilities: tuple[str, ...]
    effect: Effect
    idempotency_policy: Literal["none", "effect_key"]
    timeout_ceiling_ms: int
    retry_ceiling: int
    budget_policy: Literal["required", "inherited"]
    debug_policy: Literal["isolated", "validate_only"]
    recovery_policy: Literal["recompute", "reconcile"]
    compatibility: tuple[str, ...] = ("1.0",)
    tests: tuple[str, ...] = ("TC-025-CONTRACT-1", "M07-EDGE")
    enabled: bool


@dataclass(frozen=True, slots=True)
class Registration:
    """组合根显式绑定受审的执行器和具体版本。

    目录只核对兼容性，审批及发布授权由 M04 和 M01 实时检查。
    """

    key: str
    version: str
    executor_key: str
    executor_version: str
    handler: Handler


_OPTIONS = {
    "mode": ("draft", "formal"),
    "format": ("md", "docx"),
    "strategy": ("ALL_REQUIRED_SUCCESS", "ALL_TERMINAL", "OPTIONAL_PARTIAL", "FIRST_VALID"),
}


def _object(properties: dict[str, Any], *, dynamic: bool = False) -> dict[str, Any]:
    """生成封闭的业务对象协议。

    动态绑定仅在具有明确发布协议的节点或工作流入口出口使用。
    """
    return {
        "type": "object",
        "properties": properties,
        "required": sorted(properties),
        "additionalProperties": dynamic,
    }


def _spec(
    code: str,
    key: str,
    effect: Effect,
    owner: str,
    config: dict[str, FieldType] | None = None,
    inputs: dict[str, ValueType] | None = None,
    outputs: dict[str, ValueType] | None = None,
    *,
    dynamic: bool = False,
    requires_budget: bool = False,
) -> NodeTypeSpec:
    """从固定字段集合生成三类 Schema 和执行上限。

    专业节点默认禁用，外部和持久化操作没有自动重发权限。
    """
    properties: dict[str, Any] = {}
    for name, kind in (config or {}).items():
        if kind == "ref":
            properties[name] = {"type": "string", "format": "uuid"}
        elif kind == "flag":
            properties[name] = {"type": "boolean"}
        elif kind in _OPTIONS:
            properties[name] = {"type": "string", "enum": list(_OPTIONS[kind])}
        else:
            properties[name] = {"type": "string", "pattern": r"^[A-Za-z][A-Za-z0-9_]{0,63}$"}
    return NodeTypeSpec(
        code=code,
        key=key,
        effect=effect,
        config_schema=_object(properties),
        input_schema=_object(
            {k: {"type": v} for k, v in (inputs or {}).items()},
            dynamic=dynamic or key in {"end", "merge", "assignment", "transform"},
        ),
        output_schema=_object(
            {k: {"type": v} for k, v in (outputs or {}).items()},
            dynamic=dynamic or key in {"start", "transform", "assignment"},
        ),
        incoming=(0, 0) if key == "start" else ((2, 256) if key == "merge" else (1, 1)),
        outgoing=(0, 0)
        if key == "end"
        else ((2, 16) if key in {"parallel", "condition"} else (1, 1)),
        executor_key=f"{owner}.{key}",
        required_capabilities=(owner,),
        idempotency_policy="none" if effect == "pure" else "effect_key",
        timeout_ceiling_ms=3600000 if key == "human_confirm" else 300000,
        retry_ceiling=3 if effect == "pure" else 0,
        budget_policy="required" if requires_budget else "inherited",
        debug_policy="validate_only" if key == "artifact" else "isolated",
        recovery_policy="recompute" if effect == "pure" else "reconcile",
        enabled=False,
    )


def _definitions() -> tuple[NodeTypeSpec, ...]:
    """按 N01 到 N20 输出固定版本，登记业务参数和风险边界。

    引用字段只能选择已发布的 UUID，不能混入服务地址、工具命令或策略实现。
    """
    return (
        _spec("N01", "start", "pure", "M08"),
        _spec("N02", "end", "pure", "M08"),
        _spec(
            "N03",
            "agent",
            "read",
            "M06",
            {"agent_release_ref": "ref"},
            dynamic=True,
            requires_budget=True,
        ),
        _spec(
            "N04",
            "collaboration",
            "read",
            "M10",
            {"plan_profile_ref": "ref"},
            {"goal": "string"},
            {"result": "object"},
            requires_budget=True,
        ),
        _spec(
            "N05",
            "llm",
            "read",
            "M03",
            {"prompt_ref": "ref", "model_ref": "ref"},
            {"slots": "object"},
            dynamic=True,
            requires_budget=True,
        ),
        _spec(
            "N06",
            "retrieval",
            "read",
            "M16",
            {"profile_ref": "ref", "knowledge_ref": "ref"},
            {"query": "string"},
            {"evidence": "array"},
            requires_budget=True,
        ),
        _spec(
            "N07",
            "parser",
            "read",
            "M12",
            inputs={"document_version": "string"},
            outputs={"document_ir": "string"},
        ),
        _spec(
            "N08",
            "fact_extract",
            "candidate_write",
            "M22",
            {"dictionary_ref": "ref"},
            {"evidence": "array"},
            {"candidates": "array"},
            requires_budget=True,
        ),
        _spec(
            "N09",
            "metric",
            "candidate_write",
            "M22",
            {"formula_ref": "ref"},
            {"facts": "array"},
            {"candidate": "object"},
        ),
        _spec(
            "N10", "skill", "read", "M19", {"skill_ref": "ref"}, dynamic=True, requires_budget=True
        ),
        _spec(
            "N11",
            "tool",
            "candidate_write",
            "M20",
            {"tool_ref": "ref"},
            dynamic=True,
            requires_budget=True,
        ),
        _spec("N12", "condition", "pure", "M08"),
        _spec("N13", "parallel", "pure", "M08"),
        _spec(
            "N14", "merge", "pure", "M08", {"strategy": "strategy"}, outputs={"results": "array"}
        ),
        _spec("N15", "assignment", "candidate_write", "M08", {"variable": "variable"}),
        _spec("N16", "transform", "pure", "M08", {"mapper_ref": "ref"}),
        _spec(
            "N17",
            "human_confirm",
            "candidate_write",
            "M09",
            {"policy_ref": "ref"},
            {"subject": "string"},
            {"decision": "object"},
        ),
        _spec(
            "N18",
            "review",
            "read",
            "M24",
            {"rules_ref": "ref"},
            {"material": "string", "facts": "array"},
            {"findings": "array"},
            requires_budget=True,
        ),
        _spec(
            "N19",
            "artifact",
            "candidate_write",
            "M25",
            {"mode": "mode", "format": "format"},
            {"material": "string"},
            {"artifact": "string"},
        ),
        _spec(
            "N20",
            "subworkflow",
            "read",
            "M08",
            {"workflow_release_ref": "ref"},
            dynamic=True,
            requires_budget=True,
        ),
    )


def _boundary(values: Mapping[str, Any]) -> Mapping[str, Any]:
    """入口与出口只投影已经按业务 Schema 校验的绑定值。

    复制容器，后续修改不能更改历史节点输出。
    """
    return deepcopy(dict(values))


def _config(node: Node, spec: NodeTypeSpec) -> bool:
    """限定配置为当前类型的完整字段和经过约束的标量。

    校验后才允许将目标键交给授权解析端，不执行任何配置文本。
    """
    properties = spec.config_schema["properties"]
    if node.config.keys() != properties.keys():
        return False
    for name, field in properties.items():
        value = node.config[name]
        if field["type"] == "boolean":
            if type(value) is not bool:
                return False
        elif not isinstance(value, str):
            return False
        elif field.get("format") == "uuid":
            try:
                ref = UUID(value)
            except ValueError:
                return False
            if not ref.int or str(ref) != value:
                return False
        elif "enum" in field:
            if value not in field["enum"]:
                return False
        elif name == "variable" and (
            not value.isascii()
            or not value.isidentifier()
            or value.startswith("_")
            or len(value) > 64
        ):
            return False
    return True


class NodeCatalog:
    """进程启动时冻结的目录，执行器可用性不接受 DSL 覆盖。

    只启用绑定了受审实现的节点，未接通的专业能力仍能出现在设计目录中。
    """

    def __init__(self, registrations: Iterable[Registration] = ()) -> None:
        """绑定服务端提供的实际处理器并拒绝覆盖内置入口出口。

        注册时只检查身份和版本，不调用处理器。
        """
        self._types = {s.key: s for s in _definitions()}
        self._handlers: dict[str, Handler] = {"start": _boundary, "end": _boundary}
        for registration in registrations:
            spec = self._types.get(registration.key)
            # M08 只接受一次同步调用产生的业务映射。登记时不执行处理器，
            # 同时检查函数和可调用对象，防止协程或惰性迭代器混进已启用目录。
            handler = registration.handler
            if (
                spec is None
                or spec.key in self._handlers
                or not callable(handler)
                or any(
                    inspect.iscoroutinefunction(fn)
                    or inspect.isgeneratorfunction(fn)
                    or inspect.isasyncgenfunction(fn)
                    for fn in (handler, type(handler).__call__)
                )
                or registration.version != spec.version
                or registration.executor_key != spec.executor_key
                or registration.executor_version != spec.executor_version
            ):
                raise DomainError(ErrorCode.FLOW_INVALID, "节点执行器未登记或版本冲突")
            self._handlers[spec.key] = registration.handler

    def types(self) -> tuple[NodeTypeSpec, ...]:
        """提供可安全序列化的目录快照。

        不返回处理函数或可变的登记对象。
        """
        return tuple(
            s.model_copy(update={"enabled": s.key in self._handlers}, deep=True)
            for s in self._types.values()
        )

    def inspect(self, node: Node, *, enabled: bool) -> NodeTypeSpec:
        """校验节点、配置、限额和版本，精确定位失败的节点。

        草稿允许登记暂时不可用的专业节点，编译和执行时必须启用。
        """
        # 恢复端可能经 model_copy 构造副本，冻结模型不会自动验证这些更新。
        # 先检查类型及上下限，避免错误字段进入目录索引或绕开执行器限额。
        try:
            node = Node.model_validate(node)
        except ValidationError:
            nid = getattr(node, "node_id", None)
            details = []
            if isinstance(nid, str) and nid.isascii() and nid.isidentifier() and len(nid) <= 64:
                details.append(ErrorDetail(type="node_id", message=nid))
            raise DomainError(ErrorCode.FLOW_INVALID, "节点声明无效", details) from None
        spec = self._types.get(node.type_key)
        location = [ErrorDetail(type="node_id", message=node.node_id)]
        if spec is None or spec.version != node.type_version:
            raise DomainError(ErrorCode.FLOW_INVALID, "节点类型或版本不受支持", location)
        if (
            not _config(node, spec)
            or node.retries > spec.retry_ceiling
            or node.timeout_ms > spec.timeout_ceiling_ms
        ):
            raise DomainError(ErrorCode.FLOW_INVALID, "节点配置或限额不合法", location)
        active = spec.key in self._handlers
        if enabled and not active:
            raise DomainError(ErrorCode.NODE_DISABLED, "节点未启用", location)
        return spec.model_copy(update={"enabled": active}, deep=True)

    def handler(self, node: Node) -> Handler:
        """供调度方按固定版本取得处理器。

        运行授权和工作权仍须 M09 在调用前复查。
        """
        return self._handlers[self.inspect(node, enabled=True).key]

    def definitions(self, graph: WorkflowRevision) -> dict[str, str]:
        """计算当前草稿引用的节点合同版本摘要。

        启用状态是当前部署属性，不能改变历史语义指纹。
        """
        used = {}
        for node in graph.nodes:
            spec = self.inspect(node, enabled=False)
            used[spec.key] = digest(spec.model_dump(mode="json", exclude={"enabled"}))
        return used
