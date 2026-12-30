"""重排已核准的融合候选并按证据额度回填。

模型网关只接收排序所需的子片。父片由独立读取端口在选出前列之后核实，
外部响应无权自报子片编号、来源或审批结果。
"""

from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite
from time import monotonic_ns

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.rag.contracts import (
    EvidenceBudget,
    EvidenceCandidate,
    RankedHit,
    Ranking,
    Snapshot,
)
from industrial_ai.knowledge.rag.evidence import Options, assemble


@dataclass(frozen=True, slots=True)
class Response:
    """模型适配器的已结算分值，或明确允许申请降级的失败分类。

    权限、治理、租约和未知回执异常须由适配器直接抛出，不能封装成可选失败。
    """

    scores: tuple[tuple[int, float], ...] = ()
    failure: ErrorCode | None = None


type Candidates = tuple[EvidenceCandidate, ...]
type External = Callable[[Snapshot, Candidates, int], Response]
type Load = Callable[[Snapshot, tuple[RankedHit, ...], ErrorCode | None], tuple[Options, ...]]


def _ordered(
    candidates: Candidates,
    top_n: int,
    scores: tuple[tuple[int, float], ...],
) -> tuple[RankedHit, ...]:
    """按供应商返回的名次映射零基输入下标，绝不按标题或相似内容猜配。

    部分成功、重复、负数、布尔值、越界或非有限分值均不能进入引用。
    相同分数保持供应商顺序，原始融合分及其完整贡献仍与该子片绑定。
    """
    if not isinstance(scores, tuple) or len(scores) != top_n:
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "重排回执数量错误")
    seen: set[int] = set()
    result = []
    for rank, row in enumerate(scores, 1):
        if not isinstance(row, tuple) or len(row) != 2:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "重排回执结构错误")
        index, score = row
        if (
            type(index) is not int
            or not 0 <= index < len(candidates)
            or index in seen
            or type(score) is not float
            or not isfinite(score)
        ):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "重排下标或分值错误")
        seen.add(index)
        result.append(RankedHit(candidate=candidates[index], index=index, rank=rank, score=score))
    return tuple(result)


@dataclass(frozen=True, slots=True, repr=False)
class Ranker:
    """将本次证据预算、受信重排与回填端口绑定到同一运行。

    原始问题已由装配端按当前任务固定。此处仅传递融合结果的有序前缀。
    """

    budget: EvidenceBudget
    external: External
    load: Load
    checkpoint: Callable[[], None]

    def rank(self, scope: Snapshot, candidates: Candidates) -> Ranking:
        """最多重排四十项并回填前十项，保留失败分类、来源和各阶段耗时。

        仅针对已批准的非关键任务使用原融合次序。读取端口在读取任何
        降级证据之前核验审批，交付前仍须再次复查实时权限。
        """
        policy = scope.profile.rerank
        if policy is None or not 1 <= len(candidates) <= scope.profile.merge_limit:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "缺少固定重排配置或有效输入")
        allowed = {b.generation_id: b for b in scope.bindings}
        if len({c.source.chunk_id for c in candidates}) != len(candidates) or any(
            c.rank != i
            or allowed.get(c.source.generation_id) != c.binding
            or c.binding.chunk_set_id != c.source.chunk_set_id
            for i, c in enumerate(candidates, 1)
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "重排候选与授权范围或名次不符")
        inputs = candidates[: policy.candidate_limit]
        top_n = min(policy.top_n, len(inputs))
        self.checkpoint()
        start = monotonic_ns()
        response = self.external(scope, inputs, top_n)
        self.checkpoint()
        scores = response.scores
        failure = response.failure
        warnings: list[str] = []
        if failure is not None:
            # 未外发的分级限制或预先禁用，与实际模型治理拒绝由端口区分。
            # 这里永远不接管外发后的计费恢复，也不尝试切换供应商。
            if scores or failure not in {
                ErrorCode.RATE_LIMIT,
                ErrorCode.PROVIDER_UNAVAILABLE,
                ErrorCode.PROVIDER_AUTH,
                ErrorCode.MODEL_SCHEMA_INVALID,
                ErrorCode.EGRESS_DENIED,
                ErrorCode.DATA_RESTRICTED,
            }:
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "重排失败类别或回执异常")
            if policy.required or policy.rrf_fallback_ref is None:
                raise DomainError(failure, "当前业务必须完成重排", retryable=False)
            scores = tuple((i, c.score) for i, c in enumerate(inputs[:top_n]))
            warnings.extend(("RERANK_RRF_FALLBACK", failure.value))
        ranked = _ordered(inputs, top_n, scores)
        reranked = monotonic_ns()
        alternatives = self.load(scope, ranked, failure)
        self.checkpoint()
        passages, issues = assemble(scope, ranked, alternatives, self.budget)
        self.checkpoint()
        return Ranking(
            profile_id=policy.profile_id,
            profile_revision=policy.profile_revision,
            input_count=len(inputs),
            source="rrf" if failure else "reranker",
            items=ranked,
            failure=failure,
            fallback_ref=policy.rrf_fallback_ref if failure else None,
            rerank_ms=(reranked - start) // 1_000_000,
            backfill_ms=(monotonic_ns() - reranked) // 1_000_000,
            token_limit=self.budget.token_limit,
            token_count=sum(p.token_count for p in passages),
            passages=passages,
            warnings=(*warnings, *issues),
        )
