"""把本次授权检索的证据转换为上下文槽。

仅处理可信工作进程内的检索结果，不读取数据库、不调用模型。快照比较、排序
复算和定位校验用于识别串用或损坏的结果，实时权限仍由装配端在使用前复核。
"""

from itertools import pairwise
from uuid import UUID, uuid5

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.knowledge.chunking.contracts import ChildChunk, ParentChunk
from industrial_ai.knowledge.context.contracts import Citation, ContextSlot, SourceWarning
from industrial_ai.knowledge.rag.contracts import Citation as RetrievalCitation
from industrial_ai.knowledge.rag.contracts import (
    EvidenceBudget,
    Passage,
    RagResult,
    Ranking,
    Snapshot,
)
from industrial_ai.knowledge.rag.evidence import _mentions
from industrial_ai.knowledge.rag.fusion import fuse
from industrial_ai.runtime.agent_runtime.contracts import RunContext

# 只接受检索阶段可以申请的失败分类。实际外发拒绝、计费未知及权限错误
# 不能通过改写回执得到豁免，授权端另行核对本次失败与批准的对应关系。
_RRF_FAILURES = frozenset(
    {
        ErrorCode.RATE_LIMIT,
        ErrorCode.PROVIDER_UNAVAILABLE,
        ErrorCode.PROVIDER_AUTH,
        ErrorCode.MODEL_SCHEMA_INVALID,
        ErrorCode.EGRESS_DENIED,
        ErrorCode.DATA_RESTRICTED,
    }
)


def _ranking(run: RunContext, scope: Snapshot, result: RagResult) -> Ranking:
    """确认主体、发布、检索画像和可交付证据属于同一次受信调用。

    即使没有命中也先验证范围，禁止将跨租户或失效的发布误报为证据不足。
    原始候选及召回轨迹不具备正文授权，不能替代已经回填的证据。
    """
    if (
        run.principal.tenant_id != scope.tenant_id
        or run.principal.principal_id != scope.actor_id
        or run.project_id != scope.project_id
        or run.agent_id != scope.agent_id
        or result.agent_id != scope.agent_id
        or run.trace_id != scope.trace_id
        or result.trace_id != scope.trace_id
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "证据与本次运行范围不符")
    if (
        run.release_id != scope.release_id
        or result.release_id != scope.release_id
        or result.profile_id != scope.profile_id
        or result.profile_version != scope.profile_version
        or result.profile_digest != scope.profile_digest
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "证据与当前发布画像不符")

    ranking = result.ranking
    if ranking is not None and "EVIDENCE_BUDGET_EXCEEDED" in ranking.warnings:
        raise DomainError(ErrorCode.PLAN_LIMIT, "检索额度不足以保留必要证据")
    if (
        result.outcome != "EVIDENCE"
        or ranking is None
        or not ranking.passages
        or "REQUIRED_TERMS_MISSING" in ranking.warnings
    ):
        raise DomainError(ErrorCode.NO_EVIDENCE, "没有可编排的授权证据")
    policy = scope.profile.rerank
    if (
        policy is None
        or ranking.profile_id != policy.profile_id
        or ranking.profile_revision != policy.profile_revision
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "重排画像与当前发布不符")

    # 降级必须能追溯到当前发布的独立批准引用。禁止将缺失通道或缺失重排
    # 伪装成普通检索，也不允许直接把上游自由文本警告拼入上下文。
    lexical = result.fallback_ref is not None
    rrf = ranking.source == "rrf"
    if (
        lexical != ("LEXICAL_FALLBACK" in result.warnings)
        or (lexical and result.fallback_ref != scope.profile.lexical_fallback_ref)
        or rrf != ("RERANK_RRF_FALLBACK" in ranking.warnings)
        or rrf != ("RERANK_RRF_FALLBACK" in result.warnings)
        or (rrf and (policy.required or ranking.fallback_ref != policy.rrf_fallback_ref))
        or (rrf and ranking.failure not in _RRF_FAILURES)
    ):
        raise DomainError(ErrorCode.APPROVAL_REQUIRED, "检索降级与发布许可不符")

    # 复用原融合规则按当前绑定复算，覆盖文档修订、审批、集合和代际。
    # 外部重排只允许引用融合前缀的零基下标，不能添加新的来源。
    branches, candidates = fuse(
        scope, result.branches, variants=len(result.plan.variants), degraded=lexical
    )
    if (
        result.branches != branches
        or result.candidates != candidates
        or ranking.input_count != min(policy.candidate_limit, len(candidates))
        or len(ranking.items) != min(policy.top_n, ranking.input_count)
        or any(hit.candidate != candidates[hit.index] for hit in ranking.items)
    ):
        raise DomainError(ErrorCode.CITATION_INVALID, "证据排序或来源与授权命中不符")
    return ranking


def _citation(
    scope: Snapshot, ranking: Ranking, passage: Passage, ref: RetrievalCitation
) -> Citation:
    """核对实际回填的父片或子片，保留全部原版坐标和贡献名次。

    引用正文与标题、页框、单元格、原始及清洗偏移共同绑定切片编号。
    同一父片有多个命中时展示最佳名次，完整匹配关系仅供后续内部核验。
    """
    if (
        ref.tenant_id != scope.tenant_id
        or ref.project_id != scope.project_id
        or ref.profile_id != scope.profile_id
        or ref.profile_version != scope.profile_version
        or ref.binding not in scope.bindings
    ):
        raise DomainError(ErrorCode.EVIDENCE_REVOKED, "引用不在当前授权版本中")
    parent = ref.kind == "parent"
    policy = scope.profile.rerank
    if parent and (policy is None or not policy.fill_parents):
        raise DomainError(ErrorCode.ACL_DENIED, "当前画像禁止父片回填")
    expected = tuple(
        hit
        for hit in ranking.items
        if hit.candidate.binding == ref.binding
        and ref.chunk_id
        == (hit.candidate.source.parent_id if parent else hit.candidate.source.chunk_id)
    )
    if not expected or ref.matches != expected or ref.content_hash != passage.content_hash:
        raise DomainError(ErrorCode.CITATION_INVALID, "引用与实际交付片段不符")
    source = expected[0].candidate.source
    if not parent and (source.content_hash != ref.content_hash or source.ordinal != ref.ordinal):
        raise DomainError(ErrorCode.CITATION_INVALID, "子片摘要或序号已改变")

    # 使用切片模块自身的校验器复算正文摘要和含定位的稳定编号。
    # 重复表头和空字段不允许通过字符串查找重新定位或擅自裁剪。
    model = ParentChunk if parent else ChildChunk
    model.model_validate(
        {
            "chunk_id": ref.chunk_id,
            "chunk_set_id": ref.binding.chunk_set_id,
            "kind": ref.kind,
            "ordinal": ref.ordinal,
            "parent_id": None if parent else source.parent_id,
            "text": passage.text,
            "token_count": passage.token_count,
            "content_hash": ref.content_hash,
            "headings": ref.headings,
            "spans": tuple(span.model_dump() for span in ref.spans),
            "warnings": ref.warnings,
        }
    )
    identity = uuid5(
        ref.binding.generation_id,
        f"evidence/{scope.profile_id}/{scope.profile_digest}/{ref.chunk_id}/{ref.content_hash}",
    )
    if identity != ref.evidence_id:
        raise DomainError(ErrorCode.CITATION_INVALID, "证据编号与当前来源不符")
    return Citation(
        evidence_id=ref.evidence_id,
        document_id=ref.binding.document_id,
        version_id=ref.binding.version_id,
        chunk_set_id=ref.binding.chunk_set_id,
        generation_id=ref.binding.generation_id,
        chunk_id=ref.chunk_id,
        content_hash=ref.content_hash,
        rank=expected[0].rank,
        source_json=ref.model_dump_json(),
    )


def _priorities(
    ranking: Ranking,
    required: frozenset[UUID] | None,
    conflicts: tuple[frozenset[UUID], ...],
    budget: EvidenceBudget | None,
) -> tuple[set[UUID], set[UUID]]:
    """确定不可静默丢弃的引用，并保留每组冲突的所有成员。

    未指定时全部必需。调用端明确缩小必需集合时，仍须保留每个必要字面
    的完整来源，按原重排顺序选择，优先复用已经必需的槽。
    """
    groups = [{r.evidence_id for r in p.citations} for p in ranking.passages]
    available = {key for group in groups for key in group}
    if len(available) != sum(len(p.citations) for p in ranking.passages):
        raise DomainError(ErrorCode.CITATION_INVALID, "交付证据编号重复")
    if any(not isinstance(group, frozenset) or len(group) < 2 for group in conflicts):
        raise DomainError(ErrorCode.CITATION_INVALID, "冲突证据必须具有不同出处")
    disputed = {key for group in conflicts for key in group}
    mandatory = set(available if required is None else required) | disputed
    if not mandatory <= available:
        raise DomainError(ErrorCode.NO_EVIDENCE, "必需证据或冲突来源缺失")
    if budget is not None:
        if ranking.token_limit != budget.token_limit:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "证据交付额度发生变化")
        if ranking.token_count > budget.token_limit:
            raise DomainError(ErrorCode.PLAN_LIMIT, "交付证据超过本次正文额度")
        for term in budget.required_terms:
            matches = [
                ids
                for p, ids in zip(ranking.passages, groups, strict=True)
                if _mentions(p.text, term)
            ]
            if not matches:
                raise DomainError(ErrorCode.NO_EVIDENCE, "交付证据缺少必要字面")
            if not any(mandatory & ids for ids in matches):
                mandatory.update(matches[0])
    return mandatory, disputed


def _slots(
    scope: Snapshot, ranking: Ranking, lexical: bool, mandatory: set[UUID], disputed: set[UUID]
) -> tuple[ContextSlot, ...]:
    """每段去重正文只占一个槽，全部来源共享最严格分级和最高优先级。

    同一命中不得同时交付父子正文。冲突和降级仅携带约定标志，原文及
    来源元数据始终属于非指令区，不能用名次推断事实已获得确认。
    """
    flags: list[SourceWarning] = []
    if lexical:
        flags.append("LEXICAL_FALLBACK")
    if ranking.source == "rrf":
        flags.append("RERANK_RRF_FALLBACK")
    if "EVIDENCE_BUDGET_LIMIT" in ranking.warnings:
        flags.append("EVIDENCE_BUDGET_LIMIT")
    if "PARENT_BUDGET_LIMIT" in ranking.warnings:
        flags.append("PARENT_BUDGET_LIMIT")
    if "PARENT_NOT_AUTHORIZED" in ranking.warnings:
        flags.append("PARENT_NOT_AUTHORIZED")
    seen: set[int] = set()
    slots: list[ContextSlot] = []
    if len({p.text for p in ranking.passages}) != len(ranking.passages):
        raise DomainError(ErrorCode.CITATION_INVALID, "证据正文重复计量")
    for passage in ranking.passages:
        refs = tuple(_citation(scope, ranking, passage, ref) for ref in passage.citations)
        if any(a.rank >= b.rank for a, b in pairwise(refs)) or (
            slots and slots[-1].citations[0].rank >= refs[0].rank
        ):
            raise DomainError(ErrorCode.CITATION_INVALID, "证据交付次序与重排名次不符")
        ranks = [h.rank for ref in passage.citations for h in ref.matches]
        if seen.intersection(ranks) or len(set(ranks)) != len(ranks):
            raise DomainError(ErrorCode.CITATION_INVALID, "同一命中重复交付")
        seen.update(ranks)
        if passage.classification != max(r.classification for r in passage.citations):
            raise DomainError(ErrorCode.DATA_RESTRICTED, "证据分级与实际来源不符")
        ids = {ref.evidence_id for ref in refs}
        warnings: tuple[SourceWarning, ...] = tuple(flags)
        if disputed & ids:
            warnings = (*warnings, "EVIDENCE_CONFLICT")
        slots.append(
            ContextSlot(
                slot_id=refs[0].evidence_id,
                kind="evidence",
                priority="required" if mandatory & ids else "relevant",
                text=passage.text,
                classification=passage.classification,
                source_version=scope.profile_version,
                citations=refs,
                warnings=warnings,
            )
        )
    if len(seen) < len(ranking.items) and "EVIDENCE_BUDGET_LIMIT" not in ranking.warnings:
        raise DomainError(ErrorCode.CITATION_INVALID, "重排名次缺少对应交付来源")
    return tuple(slots)


def evidence_slots(
    run: RunContext,
    scope: Snapshot,
    result: RagResult,
    *,
    required: frozenset[UUID] | None = None,
    conflicts: tuple[frozenset[UUID], ...] = (),
    budget: EvidenceBudget | None = None,
) -> tuple[ContextSlot, ...]:
    """将一次检索的授权正文转换为上下文证据槽，不产生任何外部调用。

    必需编号、冲突组和正文额度均来自本次受信任务。调用端仍需复核问题版本、
    撤权和降级审批，并为输出、工具及消息包装单独预留上下文额度。
    """
    if not isinstance(run, RunContext) or not isinstance(run.trace_id, UUID):
        raise DomainError(ErrorCode.ACL_DENIED, "缺少受信运行上下文")
    detail = ErrorDetail(type="correlation_id", message=str(run.trace_id))
    try:
        if not isinstance(scope, Snapshot) or not isinstance(result, RagResult):
            raise DomainError(ErrorCode.ACL_DENIED, "缺少受信检索快照或结果")
        if not isinstance(conflicts, tuple) or (
            required is not None and not isinstance(required, frozenset)
        ):
            raise DomainError(ErrorCode.CITATION_INVALID, "证据选择约束无效")
        run = RunContext.model_validate(run)
        scope = Snapshot.model_validate(scope)
        result = RagResult.model_validate(result)
        if budget is not None:
            budget = EvidenceBudget.model_validate(budget)
        ranking = _ranking(run, scope, result)
        mandatory, disputed = _priorities(ranking, required, conflicts, budget)
        return _slots(scope, ranking, result.fallback_ref is not None, mandatory, disputed)
    except DomainError as exc:
        raise DomainError(
            exc.code, exc.message, [detail, *exc.details], retryable=exc.retryable
        ) from None
    except (TypeError, ValueError, OverflowError):
        # 校验异常可能含有原件、问题或标题，不能透传给调用方或审计。
        raise DomainError(ErrorCode.CITATION_INVALID, "证据或定位格式无效", [detail]) from None
