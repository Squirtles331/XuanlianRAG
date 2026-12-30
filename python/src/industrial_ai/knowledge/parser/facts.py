"""把资料分析的已核对引文交给事实引擎，再为人工快照审批准备版本清单。

只提供受信服务之间的转换。这里不从接口接收证据登记表、候选状态或签核结论。
"""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from industrial_ai.contracts.document import DocumentIR
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.fact.contracts import (
    Claim,
    Evidence,
    FactCandidate,
    FactDecision,
    Receipt,
)
from industrial_ai.engines.fact.metrics import snapshot_digest
from industrial_ai.engines.fact.service import FactService
from industrial_ai.engines.fact.snapshots import Freeze
from industrial_ai.engines.fact.snapshots import Selection as SnapshotItem
from industrial_ai.knowledge.context.answers import CheckedDraft, EvidenceSet
from industrial_ai.knowledge.context.contracts import ContextSlot
from industrial_ai.knowledge.parser.analysis import Analysis, Selection, Source
from industrial_ai.platform.security.contracts import Action


@dataclass(frozen=True, slots=True, repr=False)
class Extraction:
    """从同一个已提交分析结果读取的结构化建议及本批入选证据。

    claims 与本批引文核对结果按断言序号对应。读取端须绑定 M09 运行、
    输出摘要和实际使用的上下文批次，禁止从客户端补交正文或坐标。
    """

    claims: tuple[Claim, ...]
    evidence: EvidenceSet
    checked: CheckedDraft

    def select(self, source: Source, index: int) -> Selection[Claim, Evidence]:
        """按精确断言序号解析 M17 的连续引文，生成 M22 原版证据引用。

        相同编号在同一断言中出现多个片段时无法用单一证据号无损表示，
        必须由上游重新给出独立登记的片段，不能随意保留其中一个。
        """
        if type(index) is not int or not 0 <= index < len(self.claims) <= 512:
            raise DomainError(ErrorCode.PLAN_LIMIT, "提取序号越界")
        available = {}
        for raw in self.evidence.slots:
            slot = ContextSlot.model_validate(raw)
            if slot.kind != "evidence":
                raise DomainError(ErrorCode.CITATION_INVALID, "证据集合混入非证据槽位")
            for citation in slot.citations:
                if citation.evidence_id in available:
                    raise DomainError(ErrorCode.CITATION_INVALID, "批次证据编号重复")
                available[citation.evidence_id] = (citation, slot.text)
        registered: dict[UUID, Evidence] = {}
        for quote in self.checked.quotes:
            if quote.claim_index != index:
                continue
            ref = quote.citation
            key = ref.evidence_id
            if (
                key in registered
                or key not in source.evidence_ids
                or available.get(key) != (ref, quote.text)
                or ref.document_id != source.document_id
                or ref.version_id != source.version_id
            ):
                raise DomainError(ErrorCode.CITATION_INVALID, "引文不属于本次资料分析")
            item = Evidence(
                evidence_id=key,
                document_id=ref.document_id,
                version_id=ref.version_id,
                chunk_id=ref.chunk_id,
                content_hash=ref.content_hash,
                start=quote.start,
                end=quote.end,
            )
            # M17 的 text 是完整片段，不能把局部引文再次当作全文计算位置。
            # M22 持久化时仍会从受权证据读取端回查当前版本，再次核实数字与单位。
            item.quote(quote.text)
            registered[key] = item
        if not 1 <= len(registered) <= 16:
            raise DomainError(ErrorCode.CITATION_INVALID, "提取建议缺少有效的登记证据")
        return Selection(Claim.model_validate(self.claims[index]), tuple(registered), registered)


type FactAnalysis = Analysis[Claim, Evidence, FactCandidate, FactDecision, Receipt]


def bind_analysis(
    facts: FactService,
    published: Callable[[UUID], tuple[Source, DocumentIR]],
    read: Callable[[Source], Extraction],
    linked: Callable[[Source, UUID, FactDecision], bool],
) -> FactAnalysis:
    """把请求级事实服务装配到资料分析，候选登记和人工决策仍由 M22 执行。

    published 与 read 从该次运行的固定版本读取，linked 独立核对候选与运行关系。
    不通过文档相同或内容相似推断业务归属。
    """
    if not all(map(callable, (published, read, linked))):
        raise DomainError(ErrorCode.NODE_DISABLED, "资料分析缺少可信读取端")
    return Analysis(
        tenant=facts.access.principal.tenant_id,
        project=facts.project,
        published=published,
        selected=lambda source, index: read(source).select(source, index),
        extract=FactCandidate.extract,
        propose=facts.propose,
        linked=linked,
        decide=facts.decide,
    )


@dataclass(frozen=True, slots=True)
class SnapshotReview:
    """待专家签核的事实版本与完整摘要。

    不暴露审批人身份、凭据或原文。此对象无确认或冻结权限。
    """

    items: tuple[SnapshotItem, ...]
    digest: str

    def request(self, decision_id: UUID) -> Freeze:
        """把外部已完成的审批号与原版本集合组合成冻结请求。

        SnapshotService.freeze 仍会重新核实签核、版本、冲突和证据。
        """
        return Freeze(items=self.items, decision_id=decision_id)


def prepare_snapshot(facts: FactService, receipts: tuple[Receipt, ...]) -> SnapshotReview:
    """从人工确认回执生成稳定的快照签核摘要。

    不能接受待确认、已撤销、过期或被替换的旧版本。主库授权和完整证据复核
    与计算摘要在同一事务内完成，所用顺序与正式冻结一致。
    """
    if not 1 <= len(receipts) <= 256:
        raise DomainError(ErrorCode.PLAN_LIMIT, "事实快照数量无效")
    ordered = sorted((Receipt.model_validate(item) for item in receipts), key=lambda x: x.fact_id)
    if len({item.fact_id for item in ordered}) != len(ordered) or any(
        item.status != "confirmed" or not item.revision for item in ordered
    ):
        raise DomainError(ErrorCode.REVIEW_BLOCKED, "快照仅接受互不重复的已确认事实")
    with facts.transaction("fact.snapshot.prepare", facts.project, Action.READ) as conn:
        current = tuple(facts.current(conn, item.fact_id, item.revision) for item in ordered)
        if any(x.candidate_id != y.candidate_id for x, y in zip(ordered, current, strict=True)):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "确认回执与事实候选不符")
        return SnapshotReview(
            items=tuple(SnapshotItem(fact_id=x.fact_id, revision=x.revision) for x in current),
            digest=snapshot_digest(current),
        )
