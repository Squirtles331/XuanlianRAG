"""按已授权的固定画像执行原问和改写的混合召回。

稠密和主库分支使用独立工作单元，不共享数据库连接。结果只包含候选及可核对的
排序链，不能把相似度解释为已核实的事实，也不直接生成回答。
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from time import monotonic_ns
from uuid import UUID

from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.knowledge.rag.contracts import (
    Branch,
    RagResult,
    Ranking,
    Snapshot,
    Source,
    Variant,
)
from industrial_ai.knowledge.rag.fusion import fuse
from industrial_ai.knowledge.rag.planning import plan, terms
from industrial_ai.knowledge.rag.ranking import Ranker


def elapsed(start: int) -> int:
    """使用单调时钟统计真实调用耗时。

    并发分支耗时分别保留，不能直接相加当作用户等待时间。
    """
    return (monotonic_ns() - start) // 1_000_000


@dataclass(frozen=True, slots=True)
class DenseRecall:
    """稠密分支的一次完整结果，或已分类的可降级服务故障。

    未获准的外发、主库错误、未知计费和范围冲突通过领域错误直接阻断。
    故障时整路作废，避免只保留较早查询产生的排序偏差。
    """

    branches: tuple[Branch, ...]
    embedding_ms: int | None
    unavailable: ErrorCode | None = None


type Lexical = Callable[[Snapshot, tuple[Variant, ...]], tuple[Branch, ...]]
type Dense = Callable[[Snapshot, tuple[Variant, ...]], DenseRecall]
type Verify = Callable[[Snapshot, tuple[Source, ...], bool, Ranking | None], None]


class HybridRetriever:
    """一次可信问题的检索入口，发布、授权及真实索引能力由服务端绑定。

    调用者不能自行指定租户、空间或代际。固定问题及可选的受信改写
    不会被解释为指令或策略字段。
    """

    def __init__(
        self,
        *,
        trace_id: UUID,
        query: str,
        proposals: tuple[str, ...],
        resolve: Callable[[], Snapshot],
        lexical: Lexical,
        dense: Dense,
        verify: Verify,
        checkpoint: Callable[[], None],
        ranker: Ranker | None = None,
    ) -> None:
        """绑定一份问题输入和当前运行的能力。

        不从全局缓存复用其他智能体或主体的画像、向量和召回结果。
        """
        self._trace_id = trace_id
        self._query = query
        self._proposals = proposals
        self._resolve = resolve
        self._lexical = lexical
        self._dense = dense
        self._verify = verify
        self._check = checkpoint
        self._ranker = ranker

    def _recall(
        self,
        scope: Snapshot,
        queries: tuple[Variant, ...],
    ) -> tuple[tuple[Branch, ...], DenseRecall | None]:
        """单路模式只调用画像明确选择的能力，混合模式有界并发两类检索。

        模型动作只由主工作线程领取一次。主库失败必须原样终止，
        即使另一分支有可用结果也不能绕过实时权限。
        """
        if scope.profile.mode == "lexical":
            return self._lexical(scope, queries), None
        if scope.profile.mode == "dense":
            return (), self._dense(scope, queries)
        # 仅将只读主库召回交给独立线程。退出时等待其完成或回滚，
        # 不把请求中的事务或未消费的 Future 留给下一次检索。
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="rag-lexical") as pool:
            future = pool.submit(self._lexical, scope, queries)
            dense = self._dense(scope, queries)
            return future.result(), dense

    def retrieve(self) -> RagResult:
        """按原有接口返回候选或证据，快照仍由检索工作进程持有。

        普通查询不要求重排，不会因为下游支持上下文而增加模型调用。
        """
        return self.retrieve_with_scope()[1]

    def retrieve_with_scope(self, *, require_ranking: bool = False) -> tuple[Snapshot, RagResult]:
        """将检索失败关联到本次受信追踪号，保留原始的重试分类。

        模型错误已有计费动作关联号时直接向上传递，不能丢失未知回执的对账依据。
        合同校验失败只给出受控原因，避免返回问题原文或派生数据。
        """
        detail = ErrorDetail(type="correlation_id", message=str(self._trace_id))
        try:
            return self._retrieve(require_ranking)
        except DomainError as exc:
            if any(item.type == "correlation_id" for item in exc.details):
                raise
            raise DomainError(
                exc.code, exc.message, [detail, *exc.details], retryable=exc.retryable
            ) from None
        except ValidationError:
            raise DomainError(
                ErrorCode.MODEL_SCHEMA_INVALID, "检索输入或回执格式无效", [detail]
            ) from None

    def _retrieve(self, require_ranking: bool) -> tuple[Snapshot, RagResult]:
        """执行规划、分路召回、名次融合和交付前复核。

        无证据时不调用回答模型，也不扩大授权范围寻找其他来源。
        外部副作用失败后不在此层重新领取计费动作。
        """
        start = monotonic_ns()
        self._check()
        scope = self._resolve()
        if scope.trace_id != self._trace_id:
            raise DomainError(ErrorCode.ACL_DENIED, "检索范围不属于本次工作")
        self._check()
        planning = monotonic_ns()
        profile = scope.profile
        if require_ranking and profile.rerank is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "上下文证据需要固定的重排画像")
        if profile.rerank is not None and self._ranker is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "已发布重排未装配证据额度或工作端口")
        planned = plan(self._query, profile, self._proposals)
        queries = tuple(
            Variant(
                index=i,
                text=query,
                protected=planned.protected,
                terms=planned.keywords if i == 0 else terms(query, profile),
            )
            for i, query in enumerate(planned.variants)
        )
        planning_ms = elapsed(planning)
        self._check()
        lexical, dense = self._recall(scope, queries)
        self._check()
        if (
            any(b.route == "dense" for b in lexical)
            or (profile.mode != "lexical" and dense is None)
            or (dense is not None and any(b.route != "dense" for b in dense.branches))
        ):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "召回分支与端口不匹配")
        warnings = list(planned.warnings)
        fallback = None
        degraded = dense is not None and dense.unavailable is not None
        if dense is not None and dense.unavailable is not None:
            if dense.branches or dense.unavailable not in {
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                ErrorCode.PROVIDER_UNAVAILABLE,
                ErrorCode.INDEX_NOT_READY,
                ErrorCode.RATE_LIMIT,
            }:
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "稠密分支故障类型异常")
            fallback = profile.lexical_fallback_ref
            if profile.mode != "hybrid" or fallback is None:
                raise DomainError(dense.unavailable, "稠密检索不可用，未授权降级")
            warnings.extend(("LEXICAL_FALLBACK", dense.unavailable.value))
        fusion = monotonic_ns()
        branches, candidates = fuse(
            scope,
            lexical + (dense.branches if dense else ()),
            variants=len(queries),
            degraded=degraded,
        )
        fusion_ms = elapsed(fusion)
        # 分支轨迹也会交给受信调用端。复核所有引用，包括未进入融合前列的命中，
        # 避免通过分支分数或编号暴露撤权记录。没有候选也要再次核对授权。
        references = tuple(dict.fromkeys(h.source for b in branches for h in b.hits))
        self._verify(scope, references, degraded, None)
        self._check()
        ranking = None
        if candidates and profile.rerank is not None and self._ranker is not None:
            ranking = self._ranker.rank(scope, candidates)
            # 外部调用及证据选择都可能跨越权限变化。重查所有可见轨迹，
            # 同时确认本轮实际选用的父片和降级许可仍然有效。
            self._verify(scope, references, degraded, ranking)
            self._check()
            warnings.extend(ranking.warnings)
        return scope, RagResult(
            outcome=("EVIDENCE" if ranking.passages else "NO_EVIDENCE")
            if ranking is not None
            else ("CANDIDATES" if candidates else "NO_EVIDENCE"),
            agent_id=scope.agent_id,
            release_id=scope.release_id,
            profile_id=scope.profile_id,
            profile_version=scope.profile_version,
            profile_digest=scope.profile_digest,
            trace_id=scope.trace_id,
            plan=planned,
            branches=branches,
            candidates=candidates,
            ranking=ranking,
            warnings=tuple(warnings),
            fallback_ref=fallback,
            embedding_ms=dense.embedding_ms if dense else None,
            planning_ms=planning_ms,
            fusion_ms=fusion_ms,
            elapsed_ms=elapsed(start),
        )
