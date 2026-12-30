"""建设规划、五类材料提纲与草稿审核衔接。

分期路线仅表达依赖、假设和候选方案。不能把预期改善或预算假设
转成事实。生成草稿不触发正式发布，任何章节变化仍需重新审核。
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from graphlib import CycleError, TopologicalSorter
from typing import TYPE_CHECKING, Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Connection

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.cards import Label, MaterialKind, ReadCard, Template, load_card
from industrial_ai.industry.assets.contracts import Data, Digest, Key, Version, digest
from industrial_ai.industry.assets.diagnosis import Diagnosis, Scope
from industrial_ai.industry.assets.service import AssetCatalog
from industrial_ai.platform.security.contracts import Action

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


class Initiative(Data):
    """分期建设项、优先级及其依据。

    预算假设与预期收益独立保留，不向编写引擎的事实字段注入估计值。
    """

    key: Key
    goal: Label
    gap: Label
    evidence: tuple[UUID, ...] = Field(min_length=1, max_length=64)
    phase: int = Field(ge=1, le=128, strict=True)
    dependencies: tuple[Key, ...] = Field(max_length=64)
    priority: int = Field(ge=1, le=128, strict=True)
    priority_basis: Label
    improvement_hypothesis: Label
    budget_hypothesis: Label | None
    prerequisites: Label
    risk: Label
    owner: UUID


class Roadmap(Data):
    """由受权诊断版本及固定事实快照支持的候选路线。

    建设项的负责人须由咨询端核实，不根据用户提交的姓名确认。
    """

    diagnosis_digest: Digest
    snapshot_digest: Digest
    tasks: tuple[Initiative, ...] = Field(min_length=1, max_length=128)

    def sequence(self) -> tuple[Key, ...]:
        """验证依赖闭包、阶段顺序与环，再按阶段、优先级和键稳定排序。

        每次只完成一个就绪项，避免同一批里有后期任务时抢在前期依赖之前。
        """
        by_key = {x.key: x for x in self.tasks}
        if len(by_key) != len(self.tasks):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "建设项键重复")
        graph: TopologicalSorter[str] = TopologicalSorter()
        for task in self.tasks:
            if (
                len(set(task.dependencies)) != len(task.dependencies)
                or len(set(task.evidence)) != len(task.evidence)
                or any(d not in by_key or by_key[d].phase > task.phase for d in task.dependencies)
            ):
                raise DomainError(ErrorCode.FLOW_INVALID, "规划依赖或证据无效")
            graph.add(task.key, *task.dependencies)
        try:
            graph.prepare()
        except CycleError:
            raise DomainError(ErrorCode.FLOW_INVALID, "规划存在循环依赖") from None
        waiting: set[str] = set()
        ordered: list[str] = []
        while graph.is_active():
            waiting.update(graph.get_ready())
            key = min(waiting, key=lambda k: (by_key[k].phase, by_key[k].priority, k))
            waiting.remove(key)
            ordered.append(key)
            graph.done(key)
        return tuple(ordered)


class Blueprint(Data):
    """受审模板对章节标题、所需事实的明确映射。

    与模板一起由配置端核对版本和授权，不根据标题自行匹配。
    """

    key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
    title: Label = Field(max_length=256)
    required: tuple[Key, ...] = Field(max_length=128)


class WritingRequest(Data):
    """绑定同一项目下已批准模板、快照和任务。

    规划材料必须关联受权路线，诊断报告必须关联确认过的诊断。
    """

    run_id: UUID
    material_id: UUID
    industry: Key
    kind: MaterialKind
    template_revision: UUID
    template_digest: Digest
    snapshot_id: UUID
    snapshot_digest: Digest
    requested_format: Literal["md", "docx"]
    diagnosis_digest: Digest | None = None
    roadmap: Roadmap | None = None

    @model_validator(mode="after")
    def links(self) -> Self:
        """检查诊断、路线和材料所用事实快照一致。

        真实审批和可用状态仍由受信端口确认。
        """
        if self.kind == "diagnosis" and not self.diagnosis_digest:
            raise ValueError("诊断报告缺少诊断依据")
        if self.kind in ("construction", "transformation") and not self.roadmap:
            raise ValueError("建设或转型材料缺少路线")
        if self.roadmap and (
            self.roadmap.snapshot_digest != self.snapshot_digest
            or self.roadmap.diagnosis_digest != self.diagnosis_digest
        ):
            raise ValueError("诊断、路线与快照不一致")
        return self


def _outline(
    data: WritingRequest, template: Template, chapters: tuple[Blueprint, ...]
) -> dict[str, Any]:
    """仅把受审章节和明确版本的事实键转换为 M23 提纲。

    不把规划假设或未确认的诊断断言转为事实，真实内容由快照端读取。
    """
    if (
        template.demonstration
        or template.material_type != data.kind
        or data.industry not in template.industries
        or data.kind not in template.scenarios
        or data.requested_format not in template.formats
        or digest(template.model_dump(mode="json")) != data.template_digest
    ):
        raise DomainError(ErrorCode.APPROVAL_REQUIRED, "材料模板不匹配或未批准")
    if (
        tuple(ch.key for ch in chapters) != template.sections
        or any(len(set(ch.required)) != len(ch.required) for ch in chapters)
        or {key for ch in chapters for key in ch.required} != set(template.required_facts)
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "提纲与授权模板不一致")
    return {
        "template": {"ref": data.template_revision, "digest_hex": data.template_digest},
        "snapshot": {"ref": data.snapshot_id, "digest_hex": data.snapshot_digest},
        "sections": [ch.model_dump() for ch in chapters],
    }


@dataclass(frozen=True, slots=True)
class Planning:
    """绑定 M21 目录和已确认的诊断、规划及章节授权。

    authorize 需要核验本次运行、项目、咨询确认、诊断、证据、责任人、
    事实快照和布局来源。不能接受客户端对授权状态的声明。
    """

    catalog: AssetCatalog
    read: ReadCard
    authorize: Callable[
        [Connection, "PgAccess", WritingRequest, Template, tuple[str, ...]], tuple[Blueprint, ...]
    ]

    def with_diagnosis(self, diagnosis: Diagnosis, scope: Scope, decision: UUID) -> Self:
        """将已确认的诊断依据绑定到规划、材料准备与送审时的每次重算。

        仅接受当前请求的目录与授权身份。保留既有模板、章节和规划授权，
        不将外部提供的摘要直接当作已获确认的诊断。
        """
        if diagnosis.catalog is not self.catalog:
            raise DomainError(ErrorCode.ACL_DENIED, "诊断和规划必须使用同一授权目录")
        pinned = Scope.model_validate(scope)

        def checked(
            conn: Connection,
            access: "PgAccess",
            data: WritingRequest,
            template: Template,
            sequence: tuple[str, ...],
        ) -> tuple[Blueprint, ...]:
            """匹配快照编号、摘要和行业，并在章节授权后重新验证签核。

            不跨事务复用旧的确认结果，即使分数相同也须重核全部诊断依据。
            """
            if (
                data.diagnosis_digest is None
                or data.industry != pinned.industry
                or data.snapshot_id != pinned.snapshot_id
                or data.snapshot_digest != pinned.snapshot_digest
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "规划与诊断的事实依据不一致")
            chapters = self.authorize(conn, access, data, template, sequence)
            diagnosis.confirmed(pinned, data.diagnosis_digest, decision, conn=conn)
            return chapters

        return replace(self, authorize=checked)

    def plan(self, data: WritingRequest) -> dict[str, Any]:
        """在目录授权事务中准备固定模板的章节计划。

        提交到 M23 前需再校验同一组依赖及创建人身份。
        """
        data = WritingRequest.model_validate(data)
        sequence = data.roadmap.sequence() if data.roadmap else ()
        c = self.catalog
        with c.transaction("planning.outline", data.material_id, Action.WRITE) as conn:
            card = load_card(conn, c, data.template_revision, self.read)
            if not isinstance(card, Template):
                raise DomainError(ErrorCode.APPROVAL_REQUIRED, "缺少批准模板")
            chapters = self.authorize(conn, c.access, data, card.model_copy(deep=True), sequence)
            # 章节授权和依赖核对可能跨越资产撤签。不能凭初次读取的模板继续起草。
            if load_card(conn, c, data.template_revision, self.read) != card:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "章节授权期间模板发生变化")
            return _outline(data, card, tuple(Blueprint.model_validate(x) for x in chapters))


@dataclass(frozen=True, slots=True)
class Materials[O: BaseModel, F, M: BaseModel, R: BaseModel, T]:
    """面向 M23/M24 的受信适配器。

    调用时固定项目及当前请求的编辑人。写入独立对象、创建初稿、提交
    审核分别使用自己的幂等编号，不覆盖任何已有章节。
    """

    planning: Planning
    outline: Callable[[dict[str, Any]], O]
    draft: Callable[[UUID, UUID, O, Callable[[str], F | None]], M]
    resolve: Callable[[WritingRequest, str], F | None]
    put: Callable[[WritingRequest, M, UUID], R]
    create: Callable[[R, UUID], int]
    current: Callable[[UUID], M]
    matches: Callable[[WritingRequest, M], bool]
    record: Callable[[M, UUID], T]

    def prepare(self, data: WritingRequest, command_id: UUID) -> int:
        """从确认快照产生初稿，交 M23 持有材料版本。

        put 绑定内容摘要、命令与完整规划依据，重放只允许同一内容。
        M23 在本次提交事务中复核所有来源，撤销后即使对象已存也不能生效。
        """
        data = WritingRequest.model_validate(data)
        actor = self.planning.catalog.access.principal.principal_id
        outline = self.outline(self.planning.plan(data))
        document = self.draft(data.material_id, actor, outline, lambda key: self.resolve(data, key))
        # M23 为独立版本权威。对象写入具有外部副作用，先拒绝错绑的材料和
        # 已失效的模板快照，避免产生永久无法提交的草稿对象。
        fields = document.model_dump()
        if (
            fields.get("material_id") != data.material_id
            or type(fields.get("revision")) is not int
            or fields.get("revision") != 1
            or fields.get("outline") != outline.model_dump()
            or outline != self.outline(self.planning.plan(data))
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "初稿或规划依据已变化")
        ref = self.put(data, document, command_id)
        return self.create(ref, command_id)

    def submit_review(self, data: WritingRequest, expected: Version, report_id: UUID) -> T:
        """把当前版本交给中央审核，绝不自行签核。

        人工编辑、并发换版、规划或模板变化后，旧审核请求必须失效。
        """
        data = WritingRequest.model_validate(data)
        current = self.current(data.material_id)
        fields = current.model_dump()
        if (
            type(expected) is not int
            or expected < 1
            or type(fields.get("revision")) is not int
            or fields.get("material_id") != data.material_id
            or fields.get("revision") != expected
            or self.matches(data, current) is not True
            or fields.get("outline") != self.outline(self.planning.plan(data)).model_dump()
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "当前材料或依据已变化")
        # 获取依据和模板时可能发生人工改稿。复核全部章节及锁信息，
        # 即使错误的存储端复用了修订号也不能送审被替换的内容。
        latest = self.current(data.material_id)
        # 读取当前版本时送审资格也可能失效。复核资格后再比对一遍正文，
        # 防止资格端口工作期间同一对象被原地更新。
        if (
            latest.model_dump() != fields
            or self.matches(data, latest) is not True
            or latest.model_dump() != fields
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "送审期间材料已变化")
        return self.record(latest, report_id)
