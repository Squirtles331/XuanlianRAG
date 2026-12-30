"""M08 工业交付编排模板和正式成果准入。

M07 编译版本，M10 在混合模式中受控规划，M09 派发任务，M24 和 M25 在同一受权事务复核交付。
"""

from collections.abc import Callable
from typing import Any, Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy import Connection

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog, NodeTypeSpec
from industrial_ai.runtime.workflow_definition.compiler import CompiledIR, Compiler
from industrial_ai.runtime.workflow_definition.contracts import (
    Binding,
    Contract,
    Edge,
    Key,
    Node,
    WorkflowRevision,
    digest,
)
from industrial_ai.runtime.workflow_definition.release import Fingerprint
from industrial_ai.runtime.workflow_engine.driver import Proposal, resolve_service


class ServiceRef(Contract):
    """一个固定资源与独立额度引用。

    主体和目标授权由实时端口解析。
    """

    release_id: UUID
    budget_id: UUID


class DeliveryTemplate(Contract):
    """工业资产管理员提供的受控模板输入。

    专业分析并发执行，混合模式额外使用一个受限协同计划。
    """

    mode: Literal["fixed", "hybrid"]
    semantic_version: str
    specialists: tuple[ServiceRef, ...] = Field(min_length=2, max_length=4)
    writer: ServiceRef
    collaboration: ServiceRef | None = None
    review: ServiceRef
    policy_id: UUID
    format: Literal["md", "docx"]


def template(spec: DeliveryTemplate) -> WorkflowRevision:
    """由固定合同构造可提交的工作流修订，不填入企业标准或方法。

    编写步骤消费显式合并结果。审核与签核顺序强制保留，正式出件仍需 M24 实时门禁。
    """
    spec = DeliveryTemplate.model_validate(spec)
    if (spec.mode == "hybrid") != (spec.collaboration is not None):
        raise DomainError(ErrorCode.FLOW_INVALID, "编排模式与协同配置不一致")
    services = (*spec.specialists, spec.writer, spec.review) + (
        (spec.collaboration,) if spec.collaboration else ()
    )
    if len({s.release_id for s in services}) != len(services) or len(
        {s.budget_id for s in services}
    ) != len(services):
        raise DomainError(ErrorCode.PLAN_LIMIT, "任务目标或额度引用重复")
    nodes = []
    edges: list[Edge] = []

    def append(
        name: str,
        kind: str,
        parents: tuple[str, ...],
        *,
        refs: dict[str, str] | None = None,
        args: dict[str, str] | None = None,
        budget: UUID | None = None,
    ) -> None:
        """显式拼接编译器识别的有向边和受控输入。

        图中不读取脚本、模板执行器名称或凭据。
        """
        nodes.append(
            Node.model_validate(
                dict(
                    node_id=name,
                    type_key=kind,
                    type_version="1",
                    config=refs or {},
                    budget_ref=budget,
                    input_bindings={k: Binding(ref=v) for k, v in (args or {}).items()},
                )
            )
        )
        edges.extend(Edge(edge_id=f"{p}_{name}", source=p, target=name) for p in parents)

    append("entry", "start", ())
    append("fork", "parallel", ("entry",))
    branches = []
    for i, service in enumerate(spec.specialists):
        branch = f"specialist{i}"
        branches.append(branch)
        append(
            branch,
            "agent",
            ("fork",),
            refs={"agent_release_ref": str(service.release_id)},
            args={"goal": "input.goal"},
            budget=service.budget_id,
        )
    append("joined", "merge", tuple(branches), refs={"strategy": "ALL_REQUIRED_SUCCESS"})
    parent = "joined"
    writing = {"goal": "input.goal", "reports": "nodes.joined.output.results"}
    if spec.collaboration:
        append(
            "team",
            "collaboration",
            ("joined",),
            refs={"plan_profile_ref": str(spec.collaboration.release_id)},
            args={"goal": "input.goal"},
            budget=spec.collaboration.budget_id,
        )
        parent = "team"
        writing["team"] = "nodes.team.output.result"
    append(
        "author",
        "agent",
        (parent,),
        refs={"agent_release_ref": str(spec.writer.release_id)},
        args=writing,
        budget=spec.writer.budget_id,
    )
    doc = "nodes.author.output.material"
    append(
        "review",
        "review",
        ("author",),
        refs={"rules_ref": str(spec.review.release_id)},
        args={"material": doc, "facts": "nodes.author.output.facts"},
        budget=spec.review.budget_id,
    )
    append(
        "sign",
        "human_confirm",
        ("review",),
        refs={"policy_ref": str(spec.policy_id)},
        args={"subject": doc},
    )
    append(
        "deliver",
        "artifact",
        ("sign",),
        refs={"mode": "formal", "format": spec.format},
        args={"material": doc},
    )
    append("done", "end", ("deliver",), args={"artifact": "nodes.deliver.output.artifact"})

    def fields(name: str) -> dict[str, Any]:
        """只对外暴露一个非空字符串字段。

        正文和事实在内部通过受权引用流转。
        """
        return {
            "type": "object",
            "properties": {name: {"type": "string", "minLength": 1}},
            "additionalProperties": False,
            "required": [name],
        }

    goal_schema = fields("goal")
    if spec.collaboration is not None:
        # 混合图的分析分支与协同计划读取同一目标引用。尽早拒绝正文输入，
        # 避免消耗前序专业分析额度后才发现 N04 无法受理。
        goal_schema["properties"]["goal"].update(minLength=36, maxLength=36)
    return WorkflowRevision(
        semantic_version=spec.semantic_version,
        input_schema=goal_schema,
        output_schema=fields("artifact"),
        nodes=tuple(nodes),
        edges=tuple(edges),
    )


class Readiness(Contract):
    """节点注册和实际执行器接通情况。

    只有受信组合根探测通过的节点会出现在就绪集合。
    """

    available: tuple[Key, ...]
    disabled: tuple[Key, ...]
    disconnected: tuple[Key, ...]

    @property
    def complete(self) -> bool:
        """全量正式编排要求 20 项全部接通。

        不能以仅模板中的节点可执行代替全量就绪。
        """
        return set(self.available) == {f"N{i:02d}" for i in range(1, 21)} and not (
            self.disabled or self.disconnected
        )


def readiness(catalog: NodeCatalog, probe: Callable[[NodeTypeSpec], bool]) -> Readiness:
    """逐一核对注册和授权执行端，禁用项不做探测。

    探测仅允许读取绑定信息，不派发真实服务调用。
    """
    available: list[str] = []
    disabled: list[str] = []
    disconnected: list[str] = []
    for node in sorted(catalog.types(), key=lambda n: n.code):
        if not node.enabled:
            disabled.append(node.code)
        elif probe(node) is True:
            available.append(node.code)
        else:
            disconnected.append(node.code)
    return Readiness(
        available=tuple(available), disabled=tuple(disabled), disconnected=tuple(disconnected)
    )


def prepare_delivery(
    workflow_id: UUID,
    spec: DeliveryTemplate,
    compiler: Compiler,
    probe: Callable[[NodeTypeSpec], bool],
) -> CompiledIR:
    """生成可申请发布的正式交付编译件。

    真实发布仍由 M04 审批，不能利用模板省略任一节点接通约束。
    """
    if not readiness(compiler.catalog, probe).complete:
        raise DomainError(ErrorCode.NODE_DISABLED, "专业节点尚未全部接通")
    return compiler.compile(workflow_id, template(spec))


class Delivery(Contract):
    """由 M09 和 M23 提供的材料与审核证据定位。

    不接受用户提供的签核结论或代码内造出的审批凭证。
    """

    tenant_id: UUID
    project_id: UUID
    run_id: UUID
    step_id: UUID
    node_id: Key
    ir_digest: Fingerprint
    material_id: UUID
    material_digest: Fingerprint
    report_id: UUID
    proof_id: UUID
    proof_digest: Fingerprint
    format: Literal["md", "docx"]


class Handover(Contract):
    """M25 已完成登记的正式版本。

    交付凭证必须能追溯任务、独立审核、实际文件摘要与正式发布。
    """

    command_digest: Fingerprint
    decision_digest: Fingerprint
    publication_id: UUID
    artifact_id: UUID
    file_digest: Fingerprint
    mode: Literal["formal"]

    def outputs(self) -> dict[str, str]:
        """映射已登记的正式成果到 N19 输出端口。

        后继节点只能使用成果身份，原始文件仍须通过 M25 按权限下载。
        """
        if not self.artifact_id.int or not self.publication_id.int:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "正式出件回执缺少版本引用")
        return {"artifact": str(self.artifact_id)}


def deliver(
    conn: Connection,
    request: Delivery,
    *,
    authorize: Callable[[Connection, Delivery], CompiledIR],
    require: Callable[[Connection, Delivery], str],
    register: Callable[[Connection, Delivery, str, str], Handover],
) -> Handover:
    """同事务复查固定图、执行资格、真实签核及成果关联。

    authorize 必须读取 M09 固定运行和工作权，拒绝调试或过期任务。require 将精确材料、
    报告和签核定位交给 M24。后续 M25 还须自行复核审核、权限、对象和文件版本。
    """
    request = Delivery.model_validate(request)
    if not all(
        ref.int
        for ref in (
            request.tenant_id,
            request.project_id,
            request.run_id,
            request.step_id,
            request.material_id,
            request.report_id,
            request.proof_id,
        )
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "交付任务、材料或签核未绑定")
    ir = authorize(conn, request)
    node = next((n for n in ir.graph.nodes if n.node_id == request.node_id), None)
    if (
        ir.fingerprint() != request.ir_digest
        or ir.semantic_digest != ir.graph.semantic_digest()
        or not node
        or node.type_key != "artifact"
        or node.config != {"mode": "formal", "format": request.format}
        or not ir.permission_digests.get(node.node_id)
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "出件操作与运行版本不一致")
    signature = require(conn, request)
    if (
        not isinstance(signature, str)
        or len(signature) != 64
        or any(c not in "0123456789abcdef" for c in signature)
    ):
        raise DomainError(ErrorCode.REVIEW_BLOCKED, "缺少有效独立签核")
    # 签核复核与图授权都可能读取耗时的外部依据。登记前按原摘要再次
    # 核对两项，任何变化都要求重新申请。登记端仍需在同一事务锁定凭证。
    if authorize(conn, request).fingerprint() != request.ir_digest:
        raise DomainError(ErrorCode.ACL_DENIED, "交付图或执行授权已变化")
    if require(conn, request) != signature:
        raise DomainError(ErrorCode.REVIEW_BLOCKED, "交付签核已变化")
    key = digest([request.model_dump(mode="json"), signature])
    receipt = Handover.model_validate(register(conn, request, signature, key))
    # 登记可能已经成功，缺少正式版本或发布身份要走对账，不能再次创建成果。
    if (
        receipt.command_digest != key
        or receipt.decision_digest != signature
        or not receipt.artifact_id.int
        or not receipt.publication_id.int
    ):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "成果回执需对账")
    return receipt


def deliver_dispatch(
    conn: Connection,
    request: Delivery,
    *,
    catalog: NodeCatalog,
    read: Callable[[Connection, UUID, UUID], tuple[CompiledIR, Proposal, Delivery]],
    require: Callable[[Connection, Delivery], str],
    register: Callable[[Connection, Delivery, str, str], Handover],
) -> Handover:
    """消费 M09 已登记的正式出件派发，向工作流返回可提交的成果引用。

    read 以运行和步骤重新核对工作权，从 M09、M23 读取固定图、原派发及材料版本。
    require 由 M24 验证真实签核，register 由 M25 在同一事务登记带文件摘要的发布。
    """
    if not conn.in_transaction():
        raise DomainError(ErrorCode.STALE_FENCE, "正式交付缺少父运行事务")
    batch_key: str | None = None

    def authorize(connection: Connection, target: Delivery) -> CompiledIR:
        """每轮复查同一出件对象，拒绝审核期间切换材料或调度批次。

        工作流中的人工确认和审核节点不能替代中央签核端口。
        """
        nonlocal batch_key
        graph, batch, saved = read(connection, target.run_id, target.step_id)
        if Delivery.model_validate(saved) != target:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "材料版本或审核引用已变化")
        ir = CompiledIR.model_validate(graph)
        proposal = Proposal.model_validate(batch)
        _, item = resolve_service(catalog, ir, proposal, target.node_id, target.run_id, "artifact")
        current = proposal.key()
        if item.values != {"material": str(target.material_id)} or (
            batch_key is not None and current != batch_key
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "出件材料或父检查点与派发不符")
        batch_key = current
        return ir

    return deliver(conn, request, authorize=authorize, require=require, register=register)
