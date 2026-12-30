"""有限协同声明转换为独立的 M07 工作流。

只接受固定发布引用、输入引用和有限依赖。计划中的数据不能注入外层图或可执行命令。
"""

from collections.abc import Callable
from datetime import datetime
from graphlib import CycleError, TopologicalSorter
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, ValidationError, model_validator

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.workflow_definition.compiler import CompiledIR
from industrial_ai.runtime.workflow_definition.contracts import (
    Binding,
    Contract,
    Edge,
    Limits,
    Node,
    WorkflowRevision,
    digest,
)

Hash = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
Amount = Annotated[int, Field(strict=True, ge=0, le=10**15)]
type Purpose = Annotated[str, Field(strict=True, pattern=r"^[\w.-]{1,64}$")]


class Scope(Contract):
    """租户、主体、用途和授权对象共同构成调度边界。

    权限集合只由授权服务产生，空集合没有隐式通配意义。
    """

    tenant_id: UUID
    project_id: UUID
    principal_id: UUID
    purpose: Purpose
    objects: frozenset[UUID] = Field(max_length=256)
    tools: frozenset[UUID] = Field(default=frozenset(), max_length=128)
    customers: frozenset[UUID] = Field(default=frozenset(), max_length=128)


class Candidate(Contract):
    """已发布的候选智能体及其完整能力和子调用闭包。

    输出合同使用已发布摘要锁定，不能由规划模型改写。
    """

    release_id: UUID
    agent_id: UUID
    schema_hash: Hash
    budget: Amount
    scope: Scope
    deadline: AwareDatetime
    child_paths: tuple[tuple[UUID, ...], ...] = Field(default=(), max_length=64)


class Authority(Contract):
    """由主运行的已发布 N04 节点与 M09 检查点组合产生。

    预算为经 M02 统一折算的最小整数单位，硬上限应在构造时与父级取严。
    """

    root_run: UUID
    parent_run: UUID
    occurrence_id: UUID
    trace_id: UUID
    master_release: UUID
    profile_id: UUID
    scope: Scope
    ancestry: tuple[UUID, ...] = Field(min_length=1, max_length=3)
    candidates: tuple[Candidate, ...] = Field(min_length=1, max_length=64)
    budget_ref: UUID
    budget: Amount
    deadline: AwareDatetime
    max_children: int = Field(default=12, ge=1, le=12, strict=True)
    max_parallel: int = Field(default=4, ge=1, le=4, strict=True)
    max_depth: int = Field(default=3, ge=1, le=3, strict=True)
    max_replans: int = Field(default=2, ge=0, le=2, strict=True)
    mode: Literal["production", "debug"] = "production"

    @model_validator(mode="after")
    def unique(self) -> Self:
        """发布白名单必须能唯一确定目标。

        祖先树使用智能体号防止切换版本绕过递归检测。
        """
        if len(set(self.ancestry)) != len(self.ancestry) or len(
            {c.release_id for c in self.candidates}
        ) != len(self.candidates):
            raise ValueError("祖先或候选重复")
        return self

    def candidate(self, release_id: UUID) -> Candidate:
        """取本次节点允许的目标。

        不允许按名称查询其他版本。
        """
        for candidate in self.candidates:
            if candidate.release_id == release_id:
                return candidate
        raise DomainError(ErrorCode.DELEGATION_DENIED, "未授权候选")

    def allows_path(self, candidate: Candidate) -> bool:
        """检查候选的完整调用闭包是否符合祖先和硬深度约束。

        首次编译和异常处置选取备选项必须使用相同判定。
        """
        for tail in candidate.child_paths or ((),):
            chain = (*self.ancestry, candidate.agent_id, *tail)
            if len(chain) > self.max_depth or len(set(chain)) != len(chain):
                return False
        return True

    def fingerprint(self) -> str:
        """稳定序列化授权集合，不将单次 HTTP 追踪号作为运行身份。

        不同租户、发布、任务、作用域和审批预算均不可串用。
        """
        data = self.model_dump(mode="json", exclude={"trace_id"})
        for s in [data["scope"], *(c["scope"] for c in data["candidates"])]:
            for key in ("objects", "tools", "customers"):
                s[key].sort()
        return digest(data)


class Item(Contract):
    """受限的子任务声明，业务目标只持有已批准的对象引用。

    不接受自由文本、执行器或负责人身份。
    """

    item_id: UUID
    release_id: UUID
    input_ref: UUID
    input_hash: Hash
    schema_hash: Hash
    depends: tuple[UUID, ...] = Field(default=(), max_length=11)
    budget: Amount
    deadline: AwareDatetime
    critical: bool = Field(default=True, strict=True)


class CollaborationPlan(Contract):
    """由同一外层节点持有的计划声明。

    每次修订有独立的决定引用。
    """

    plan_id: UUID
    decision_ref: UUID
    goal_ref: UUID
    revision: int = Field(strict=True, ge=1, le=3)
    items: tuple[Item, ...] = Field(min_length=1, max_length=12)


class PlanRevision(Contract):
    """绑定外层授权及子图编译指纹。

    对应运行状态由 M09 提供，计划只描述依赖和受控输入。
    """

    plan: CollaborationPlan
    authority_hash: Hash
    ir_hash: Hash
    waves: tuple[tuple[UUID, ...], ...]

    @model_validator(mode="after")
    def check_waves(self) -> Self:
        """验证持久化波次逐项覆盖计划，依赖必须处于更早的完整波次。

        调度和重规划均消费同一份修订，不能信任独立传入的分组结果。
        """
        items = {item.item_id: item for item in self.plan.items}
        completed: set[UUID] = set()
        for wave in self.waves:
            if not 1 <= len(wave) <= 4 or len(set(wave)) != len(wave):
                raise ValueError("协同波次为空、重复或过宽")
            # 只有完整上一波次可以满足依赖，不能边检查同层边宣布完成。
            for key in wave:
                if (
                    key not in items
                    or key in completed
                    or not completed.issuperset(items[key].depends)
                ):
                    raise ValueError("协同波次与计划依赖不一致")
            completed.update(wave)
        if len(completed) != len(self.plan.items):
            raise ValueError("协同波次没有覆盖全部任务")
        return self

    @property
    def checksum(self) -> str:
        """固定计划、编译结果与授权边界。

        调度必须核对已登记指纹。
        """
        return digest(self.model_dump(mode="json"))


def stages(
    plan: CollaborationPlan, limits: Authority, now: datetime
) -> tuple[tuple[UUID, ...], ...]:
    """按依赖分层，将超出授权并发度的同层任务分批串联。

    只加屏障，不改变数据依赖。递归和未声明引用先于编译拒绝。
    """
    return _stages(plan, limits, now, frozenset())


def _stages(
    plan: CollaborationPlan, limits: Authority, now: datetime, settled: frozenset[UUID]
) -> tuple[tuple[UUID, ...], ...]:
    """按当前授权校验完整图，保护已结算的历史期限。

    只有重规划器核准的完整前缀可以保留已经过去的原执行截止时间。
    """
    # 分层也可被单独调用，复制更新产生的实例必须重新校验父级硬限制。
    limits = Authority.model_validate(limits)
    plan = CollaborationPlan.model_validate(plan)
    items = {i.item_id: i for i in plan.items}
    if (
        len(items) != len(plan.items)
        or len(items) > limits.max_children
        or plan.revision > limits.max_replans + 1
        or sum(i.budget for i in plan.items) > limits.budget
    ):
        raise DomainError(ErrorCode.PLAN_LIMIT, "计划超出授权限额")
    if plan.goal_ref not in limits.scope.objects:
        raise DomainError(ErrorCode.DELEGATION_DENIED, "目标不可委派")
    for item in items.values():
        c = limits.candidate(item.release_id)
        if item.budget > c.budget:
            raise DomainError(ErrorCode.PLAN_LIMIT, "子预算超出授权")
        if (
            now >= limits.deadline
            or item.deadline > min(limits.deadline, c.deadline)
            or (item.item_id not in settled and now >= item.deadline)
        ):
            raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "委派期限无效")
        if not limits.allows_path(c):
            raise DomainError(ErrorCode.DELEGATION_DENIED, "调用深度或递归不合法")
        if (
            c.schema_hash != item.schema_hash
            or item.input_ref not in limits.scope.objects & c.scope.objects
            or any(
                getattr(c.scope, k) != getattr(limits.scope, k)
                for k in ("tenant_id", "project_id", "principal_id", "purpose")
            )
        ):
            raise DomainError(ErrorCode.DELEGATION_DENIED, "委派边界不一致")
        if not set(item.depends) <= items.keys() or len(set(item.depends)) != len(item.depends):
            raise DomainError(ErrorCode.FLOW_INVALID, "依赖不存在或重复")
    sorter = TopologicalSorter({k: i.depends for k, i in items.items()})
    try:
        sorter.prepare()
    except CycleError:
        raise DomainError(ErrorCode.FLOW_INVALID, "协同依赖成环") from None
    result: list[tuple[UUID, ...]] = []
    width = limits.max_parallel
    while sorter.is_active():
        ready = sorted(sorter.get_ready())
        result.extend(tuple(ready[i : i + width]) for i in range(0, len(ready), width))
        sorter.done(*ready)
    return tuple(result)


def compile_plan(
    plan: CollaborationPlan,
    auth: Authority,
    now: datetime,
    compile_ir: Callable[[UUID, WorkflowRevision], CompiledIR],
) -> PlanRevision:
    """只生成 N01、N03、N13、N14、N02 的局部子图，交给 M07 真实编译。

    每个子任务使用独立的受控输入引用，输出由 M10 从 M09 已提交结果聚合。
    编译器仍需核对 N03 的发布、预算和调用闭包。
    """
    return _compile_plan(plan, auth, now, compile_ir, frozenset())


def _compile_plan(
    plan: CollaborationPlan,
    auth: Authority,
    now: datetime,
    compile_ir: Callable[[UUID, WorkflowRevision], CompiledIR],
    settled: frozenset[UUID],
) -> PlanRevision:
    """编译初始图或经过安全检查点验证的修订。

    任何历史项都要保留原有输入、授权、图依赖和预算占用。
    """
    plan = CollaborationPlan.model_validate(plan)
    auth = Authority.model_validate(auth)
    waves = _stages(plan, auth, now, settled)
    lookup = {i.item_id: i for i in plan.items}
    nodes = [Node(type_key="start", type_version="1", node_id="start")]
    edges: list[Edge] = []
    previous = "start"

    def edge(left: str, right: str) -> None:
        """稳定编号只在当前局部图有效。

        所有控制边由受限计划导出，不能引用外层节点。
        """
        edges.append(Edge(edge_id=f"e{len(edges)}", source=left, target=right))

    for index, wave in enumerate(waves):
        multi = len(wave) > 1
        if multi:
            fork = f"fork{index}"
            nodes.append(Node(node_id=fork, type_key="parallel", type_version="1"))
            edge(previous, fork)
            previous = fork
            nodes.append(
                Node(
                    node_id=f"join{index}",
                    type_key="merge",
                    type_version="1",
                    config={"strategy": "ALL_REQUIRED_SUCCESS"},
                )
            )
        for key in wave:
            item = lookup[key]
            name = "i" + key.hex
            nodes.append(
                Node(
                    node_id=name,
                    type_key="agent",
                    type_version="1",
                    config={"agent_release_ref": str(item.release_id)},
                    budget_ref=auth.budget_ref,
                    input_bindings={"task": Binding(ref="input." + name)},
                )
            )
            edge(previous, name)
            if multi:
                edge(name, f"join{index}")
            else:
                previous = name
        if multi:
            previous = f"join{index}"
    nodes.append(Node(node_id="end", type_key="end", type_version="1"))
    edge(previous, "end")
    inputs = {"i" + i.hex: {"type": "string"} for i in sorted(lookup)}
    graph = WorkflowRevision(
        semantic_version=f"1.0.{plan.revision}",
        nodes=tuple(nodes),
        edges=tuple(edges),
        limits=Limits(max_parallel=auth.max_parallel, max_depth=auth.max_depth),
        input_schema={
            "type": "object",
            "properties": inputs,
            "required": list(inputs),
            "additionalProperties": False,
        },
        output_schema={"type": "object", "properties": {}, "additionalProperties": False},
    )
    # 编译端可接触节点配置中的可变容器，必须在交出对象前固定计划语义。
    # 返回时另算真实图摘要，并核对每个调用节点均绑定了编译授权。
    expected = graph.semantic_digest()
    try:
        ir = CompiledIR.model_validate(compile_ir(plan.plan_id, graph))
    except ValidationError:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "协同编译件结构无效") from None
    if (
        ir.workflow_id != plan.plan_id
        or ir.semantic_digest != expected
        or ir.graph.semantic_digest() != expected
        or ir.permission_digests.keys() != inputs.keys()
        or not all(ir.permission_digests.values())
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "协同编译结果与计划不符")
    return PlanRevision(
        plan=plan, authority_hash=auth.fingerprint(), ir_hash=ir.fingerprint(), waves=waves
    )
