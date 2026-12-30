"""在可信工作进程内装配固定发布的混合检索。

主库保存问题权限、智能体修订、发布和投递事实，向量服务只提供受限候选。
本入口不接受外部传入的权限、代际白名单、模型路由或降级许可。
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from time import monotonic_ns
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.bootstrap.evidence import EvidenceBindings, EvidenceReader
from industrial_ai.bootstrap.index_embeddings import GatewayQueryEmbeddings, QueryEmbeddingRequest
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.service import Catalog
from industrial_ai.knowledge.indexing.contracts import (
    EmbeddingSpace,
    IndexGeneration,
    IndexOrigin,
    PointPayload,
    VectorPoint,
)
from industrial_ai.knowledge.indexing.qdrant import QdrantProjection
from industrial_ai.knowledge.indexing.recall import confirm, search_text, verify_dense
from industrial_ai.knowledge.indexing.repository import fetch
from industrial_ai.knowledge.indexing.service import Policy, require_policy
from industrial_ai.knowledge.rag.contracts import (
    ActiveBinding,
    Binding,
    Branch,
    EvidenceBudget,
    Hit,
    RagResult,
    Ranking,
    RetrievalProfile,
    Route,
    Snapshot,
    Source,
    Variant,
)
from industrial_ai.knowledge.rag.service import DenseRecall, HybridRetriever, elapsed
from industrial_ai.platform.model_gateway import GatewayError
from industrial_ai.platform.releases.contracts import ReleaseManifest
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.security.contracts import Action, DataLevel
from industrial_ai.platform.security.pg_access import PgAccess
from industrial_ai.runtime.agent_registry.contracts import RevisionSpec
from industrial_ai.runtime.agent_registry.service import AgentRegistry
from industrial_ai.runtime.agent_runtime.contracts import RunContext


class Question(BaseModel):
    """由受权问题读取端口在当前事务返回的原始版本。

    建议改写也须来自本次固定的受信输入。普通请求不能设置分级、授权引用
    或未经审核的改写器，外发时以问题对象的实际版本单独核验。
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
        hide_input_in_errors=True,
        revalidate_instances="always",
    )
    object_id: UUID
    object_version: str = Field(min_length=1, max_length=256, pattern=r"^[\w][\w.@:/-]*$")
    classification: DataLevel
    text: str = Field(min_length=1, max_length=2048, repr=False)
    proposals: tuple[str, ...] = Field(default=(), max_length=3, repr=False)


type ReadQuestion = Callable[[Connection, RunContext], Question]
type ApproveFallback = Callable[[Connection, RunContext, Snapshot, UUID], bool]
type Begin = Callable[[RunContext, str], UUID]
type Generations = tuple[IndexGeneration, ...]


def _source(point: PointPayload) -> Source:
    """把已核对投递的记录收敛到可回查子片的必要字段。

    不将向量、对象位置或正文复制到召回轨迹。
    """
    return Source(
        generation_id=point.generation_id,
        chunk_set_id=point.chunk_set_id,
        chunk_id=point.chunk_id,
        parent_id=point.parent_id,
        ordinal=point.ordinal,
        content_hash=point.content_hash,
    )


@dataclass(frozen=True, slots=True, repr=False)
class _Worker:
    """将运行、已验证主体和主库连接池绑定到同一个工作单元。

    并行召回只共享不可变输入和服务端口，各事务自行取得连接并独立复核。
    """

    engine: Engine
    access: PgAccess
    registry: AgentRegistry
    catalog: Catalog
    run: RunContext
    policy: Policy
    read_question: ReadQuestion
    checkpoint: Callable[[], None]
    embeddings: GatewayQueryEmbeddings | None
    target: QdrantProjection | None
    begin: Begin | None
    approve_fallback: ApproveFallback | None

    def check(self) -> None:
        """由运行权威检查委派、取消和租约，检索只附加本地的截止时间约束。

        外部操作前再次检查工作权，不能沿用上一次检索留下的能力。
        """
        if (
            self.run.principal != self.access.principal
            or self.run.project_id != self.access.project_id
            or self.run.trace_id != self.access.trace_id
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "运行与检索主体不一致")
        if datetime.now(UTC) >= self.run.deadline:
            raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "检索已到期")
        self.checkpoint()

    @contextmanager
    def transaction(self) -> Iterator[tuple[Connection, Question]]:
        """事务内重新读取固定问题并核验授权，回滚后再登记拒绝。

        授权事务和外部模型、向量调用互相分离。数据库错误不携带 SQL、
        字面或原始响应，审计只记录当前运行和受控错误码。
        """
        operation = "knowledge.retrieve"
        try:
            with self.engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                self.access.authorize(conn, self.run.project_id, Action.READ, "1")
                question = Question.model_validate(self.read_question(conn, self.run))
                self.access.authorize(
                    conn, question.object_id, Action.READ, question.object_version
                )
                if question.classification == DataLevel.D4_PROHIBITED:
                    raise DomainError(ErrorCode.DATA_RESTRICTED, "禁止处理该级别问题")
                yield conn, question
                self.access.assert_live(conn)
                if datetime.now(UTC) >= self.run.deadline:
                    raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "检索已到期")
                self.access.audit(conn, operation, self.run.run_id, allowed=True, reason="ALLOW")
        except DomainError as exc:
            self.access.reject(self.engine, operation, self.run.run_id, exc.code)
            raise
        except (OSError, SQLAlchemyError):
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except (ValueError, TypeError, KeyError, OverflowError):
            code = ErrorCode.MODEL_SCHEMA_INVALID
        else:
            return
        self.access.reject(self.engine, operation, self.run.run_id, code)
        raise DomainError(code, "无法核对检索输入或主库状态") from None

    def published(self, conn: Connection) -> tuple[ReleaseManifest, tuple[Binding, ...]]:
        """交叉核对智能体修订和同一发布的直接依赖，拒绝缺项和浮动选择。

        先按项目用途检查执行权，再在同一事务核实固定版本与摘要。
        排序只决定目录锁顺序，不改变检索名次。
        """
        run = self.run
        revision = self.registry.resolve_for_task(
            conn, self.access, run.agent_id, run.purpose, run.release_id
        )
        spec = RevisionSpec.model_validate(revision["definition"])
        ref = spec.retrieval_profile_ref
        if ref is None or not spec.knowledge_bindings:
            raise DomainError(ErrorCode.NODE_DISABLED, "智能体没有固定检索画像或知识绑定")
        manifests = GovernedReleases(self.engine, self.access).resolve_dependencies(
            run.release_id, frozenset({"retrieval_profile", "knowledge_generation"}), conn=conn
        )
        fixed = {(m.resource_kind, m.resource_key, m.version): m for m in manifests}
        profile = fixed.get(("retrieval_profile", ref.resource_key, ref.version))
        if (
            profile is None
            or len(fixed) != len(manifests)
            or len(fixed) != 1 + len(spec.knowledge_bindings)
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "检索发布依赖不完整")
        bindings = []
        for item in spec.knowledge_bindings:
            manifest = fixed.get(("knowledge_generation", item.resource_key, item.version))
            if manifest is None:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "未找到固定知识代际")
            bindings.append(Binding.model_validate(manifest.config))
        return profile, tuple(sorted(bindings, key=lambda b: (b.document_id, b.version_id)))

    def authorize(
        self,
        conn: Connection,
        selected: frozenset[UUID],
    ) -> tuple[Snapshot, EmbeddingSpace, Generations]:
        """在同一连接从原版和主库核定所有分支可用的精确范围。

        发布声明不代表当前可读。逐个检查智能体私有空间、共享许可、版本、
        审批、投递代际和安全域，任何绑定无效都不自动改用其他文档。
        """
        run = self.run
        principal = self.access.principal
        manifest, bindings = self.published(conn)
        profile = RetrievalProfile.from_manifest(manifest.config)
        active = []
        generations = []
        space: EmbeddingSpace | None = None
        for b in bindings:
            version, approval_id = self.catalog.retrieval_version(
                conn,
                self.access,
                run.agent_id,
                b.document_id,
                b.version_id,
                b.generation_id,
                verify_bytes=b.generation_id in selected,
            )
            if version.space_id != b.knowledge_space_id or version.classification is None:
                raise DomainError(ErrorCode.ACL_DENIED, "原版与知识绑定不一致")
            # 目录分级还包括禁止处理的 D4。与建索引时一样，由索引合同
            # 校验原版分级，不能把未经验证的字符串当作可检索的分级。
            origin = IndexOrigin.model_validate(
                dict(
                    tenant_id=principal.tenant_id,
                    project_id=run.project_id,
                    knowledge_space_id=b.knowledge_space_id,
                    document_id=b.document_id,
                    version_id=b.version_id,
                    chunk_set_id=b.chunk_set_id,
                    classification=version.classification.value,
                )
            )
            generation, current = fetch(conn, origin, b.generation_id)
            if generation.state != "VERIFIED":
                raise DomainError(ErrorCode.INDEX_NOT_READY, "发布代际尚未核验")
            if (
                current.space_id != profile.space_id
                or b.space_id != current.space_id
                or (space is not None and current != space)
            ):
                raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "固定检索空间已改变")
            space = current
            require_policy(self.policy, conn, origin, principal.principal_id, current, "read")
            active.append(
                ActiveBinding(
                    **b.model_dump(),
                    document_revision=version.revision,
                    generation_revision=generation.revision,
                    approval_id=approval_id,
                )
            )
            generations.append(generation)
        if space is None:
            raise DomainError(ErrorCode.ACL_DENIED, "缺少可检索的固定范围")
        scope = Snapshot(
            tenant_id=principal.tenant_id,
            project_id=run.project_id,
            actor_id=principal.principal_id,
            trace_id=run.trace_id,
            agent_id=run.agent_id,
            release_id=run.release_id,
            profile_id=manifest.manifest_id,
            profile_version=manifest.version,
            profile_digest=manifest.content_digest,
            profile=profile,
            bindings=tuple(active),
            metric=space.metric,
        )
        return scope, space, tuple(generations)


@dataclass(frozen=True, slots=True, repr=False)
class _Recall:
    """一次检索固定一个问题版本，后续阶段只允许复核相同输入。

    仅在授权事务内使用主库连接，传给向量服务的是已核准的代际副本。
    """

    worker: _Worker
    question: Question
    evidence: EvidenceBindings | None

    @contextmanager
    def live(
        self,
        expected: Snapshot | None = None,
        selected: frozenset[UUID] = frozenset(),
    ) -> Iterator[tuple[Connection, Snapshot, EmbeddingSpace, Generations]]:
        """每次按实时权限重建快照，避免查询期间撤权、换版或更改问题后交付。

        空命中同样需要完整复核，防止把依赖故障误报为没有证据。
        """
        with self.worker.transaction() as (conn, question):
            if question != self.question:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "检索问题已改变")
            current, space, generations = self.worker.authorize(conn, selected)
            if expected is not None and current != expected:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "检索期间授权版本已改变")
            yield conn, current, space, generations

    def resolve(self) -> Snapshot:
        """在生成任何改写或外发之前核准固定检索范围。

        词法模式不要求装配向量服务。其他模式缺少服务时禁止静默回退。
        """
        with self.live() as (_, scope, space, _):
            if scope.profile.mode != "lexical":
                if self.question.classification not in (DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL):
                    raise DomainError(ErrorCode.DATA_RESTRICTED, "问题分级禁止向量外发")
                if (
                    self.worker.embeddings is None
                    or self.worker.target is None
                    or self.worker.begin is None
                ):
                    raise DomainError(ErrorCode.NODE_DISABLED, "未装配查询向量能力")
                if self.worker.embeddings.space != space:
                    raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "模型与发布空间不符")
            return scope

    def lexical(self, scope: Snapshot, queries: tuple[Variant, ...]) -> tuple[Branch, ...]:
        """按查询序号单独保留主库全文及精确命中的原始排序。

        线程内独立开启事务，不与主线程外发共享连接或运行租约。
        """
        branches = []
        routes: tuple[Route, ...] = ("fts", "exact")
        with self.live(scope) as (conn, _, space, generations):
            for query in queries:
                for route in routes:
                    if datetime.now(UTC) >= self.worker.run.deadline:
                        raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "主库检索已到期")
                    start = monotonic_ns()
                    rows = search_text(
                        conn,
                        space,
                        generations,
                        query=query.text,
                        terms=query.terms,
                        protected=query.protected,
                        exact=route == "exact",
                        limit=scope.profile.limit(route),
                    )
                    hits = tuple(Hit(source=_source(item), score=score) for item, score in rows)
                    branches.append(
                        Branch(
                            route=route, variant=query.index, elapsed_ms=elapsed(start), hits=hits
                        )
                    )
        return tuple(branches)

    def dense(self, scope: Snapshot, queries: tuple[Variant, ...]) -> DenseRecall:
        """按一个持久化的工作意图调用一次查询嵌入，分组过滤后合并全局前列。

        只把可重试的供应商或向量读取故障交给降级策略。权限、预算、
        未知调用结果、数据损坏和主库失败不在此处重试或降级。
        """
        worker = self.worker
        if worker.embeddings is None or worker.target is None or worker.begin is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "查询向量能力未启用")
        worker.check()
        request = QueryEmbeddingRequest(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            actor_id=scope.actor_id,
            trace_id=scope.trace_id,
            request_id=worker.begin(worker.run, "query_embedding"),
            root_run_id=worker.run.root_run_id,
            purpose=worker.run.purpose,
            agent_ref=str(scope.agent_id),
            object_id=self.question.object_id,
            object_version=self.question.object_version,
            classification=self.question.classification.value,
            texts=tuple(q.text for q in queries),
        )
        started = monotonic_ns()
        try:
            vectors = worker.embeddings.embed(request)
        except GatewayError as exc:
            if exc.retryable and exc.code in (ErrorCode.PROVIDER_UNAVAILABLE, ErrorCode.RATE_LIMIT):
                return DenseRecall((), elapsed(started), exc.code)
            raise
        embedding_ms = elapsed(started)
        worker.check()
        with self.live(scope) as (_, _, space, generations):
            if len(vectors) != len(queries) or space != worker.embeddings.space:
                raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "查询向量回执不匹配")
        distance = space.metric in ("euclid", "manhattan")
        branches = []
        for query, vector in zip(queries, vectors, strict=True):
            start = monotonic_ns()
            rows: list[tuple[VectorPoint, float]] = []
            for group in batched(generations, 64, strict=False):
                worker.check()
                try:
                    rows.extend(
                        worker.target.search(space, group, vector, limit=scope.profile.dense_limit)
                    )
                except DomainError as exc:
                    if exc.retryable and exc.code in (
                        ErrorCode.DEPENDENCY_UNAVAILABLE,
                        ErrorCode.INDEX_NOT_READY,
                        ErrorCode.RATE_LIMIT,
                    ):
                        return DenseRecall((), embedding_ms, exc.code)
                    raise
            # 先核验全部返回向量再截断，不能让越权或漂移的尾部结果被静默过滤。
            # 下一次查询仅使用本次回查已重新批准的同一组代际。
            worker.check()
            with self.live(scope) as (conn, _, space, generations):
                verify_dense(conn, space, generations, [point for point, _ in rows])
            rows.sort(key=lambda row: (row[1] if distance else -row[1], row[0].payload.chunk_id))
            hits = tuple(
                Hit(source=_source(point.payload), score=score)
                for point, score in rows[: scope.profile.dense_limit]
            )
            branches.append(
                Branch(route="dense", variant=query.index, elapsed_ms=elapsed(start), hits=hits)
            )
        return DenseRecall(tuple(branches), embedding_ms)

    def verify(
        self, scope: Snapshot, sources: tuple[Source, ...], degraded: bool, ranking: Ranking | None
    ) -> None:
        """交付前核对全部分支引用，只有评测及审批仍有效才允许词法降级。

        即使结果为空也不能跳过审批验证。启用重排时还须核验所有可能
        暴露的子片轨迹和实际交付的父片，不能复用模型调用前的授权。
        """
        selected = frozenset(s.generation_id for s in sources)
        with self.live(scope, selected) as (conn, _, space, generations):
            # 原始分支轨迹也含子片编号、摘要和得分。无论是否配置重排，当前
            # 主体都必须能读取这些子片，禁止通过切换画像绕开逐片权限。
            for source in sources:
                self.worker.access.authorize(
                    conn, source.chunk_id, Action.READ, str(source.chunk_set_id)
                )
            if scope.profile.rerank is not None:
                if self.evidence is None:
                    raise DomainError(ErrorCode.NODE_DISABLED, "缺少重排和证据读取端口")
                if ranking is not None:
                    EvidenceReader(self, self.evidence).verify(conn, scope, ranking)
            if degraded:
                ref = scope.profile.lexical_fallback_ref
                approve = self.worker.approve_fallback
                if (
                    ref is None
                    or approve is None
                    or approve(conn, self.worker.run, scope, ref) is not True
                ):
                    raise DomainError(ErrorCode.APPROVAL_REQUIRED, "缺少有效的词法降级评测与审批")
                self.worker.access.audit(
                    conn,
                    "knowledge.retrieve.fallback",
                    ref,
                    allowed=True,
                    reason="ALLOW",
                    version=scope.profile_version,
                )
            truth = confirm(
                conn, space, generations, tuple((s.generation_id, s.chunk_id) for s in sources)
            )
            if {_source(p) for p in truth} != set(sources):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "召回引用与主库不符")


@dataclass(frozen=True, slots=True, repr=False)
class RetrievedEvidence:
    """由同一次受信检索生成的证据和复核能力，只在当前工作进程传递。

    不能把客户端提交的检索结果、快照或历史授权反序列化为此能力。
    """

    run: RunContext
    question: Question
    scope: Snapshot
    result: RagResult
    budget: EvidenceBudget
    recheck: Callable[[], None]


class WorkerRetriever(HybridRetriever):
    """保留当前运行的读取端口，供下游在外发前再次核对本轮证据。

    每次调用独立捕获自己的结果和快照，避免并发查询共用可变的最近结果。
    """

    def __init__(self, recall: _Recall) -> None:
        """从已授权的问题和发布构建原有召回器。

        仅在装配证据预算时提供重排能力。
        """
        self._reader = recall
        super().__init__(
            trace_id=recall.worker.run.trace_id,
            query=recall.question.text,
            proposals=recall.question.proposals,
            resolve=recall.resolve,
            lexical=recall.lexical,
            dense=recall.dense,
            verify=recall.verify,
            checkpoint=recall.worker.check,
            ranker=EvidenceReader(recall, recall.evidence).ranker()
            if recall.evidence is not None
            else None,
        )

    def for_context(self) -> RetrievedEvidence:
        """执行一次检索，后续只查权威状态，不重复嵌入、召回或计费重排。

        必须保留所有分支的引用，撤权检查不能仅覆盖入选的父片。
        """
        recall = self._reader
        bindings = recall.evidence
        if bindings is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "缺少上下文证据额度")
        scope, result = self.retrieve_with_scope(require_ranking=True)
        if result.plan.original != recall.question.text:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "证据与固定问题不一致")
        refs = tuple(dict.fromkeys(h.source for b in result.branches for h in b.hits))

        def recheck() -> None:
            """重新检查工作权、活跃版本、权限、正文定位和降级许可。

            原始问题变动或代际下线后禁止继续使用已有的检索正文。
            """
            recall.worker.check()
            recall.verify(scope, refs, result.fallback_ref is not None, result.ranking)
            # 投递回执只能证明子片索引，不能证明父片正文和定位依然存在。
            # 只核对原来交付的片段，不重新搜索组合或用新增可读的父片替换子片。
            ranking = result.ranking
            if ranking is not None and ranking.passages:
                options = EvidenceReader(recall, bindings).load(
                    scope, ranking.items, ranking.failure
                )
                for passage in ranking.passages:
                    for citation in passage.citations:
                        for hit in citation.matches:
                            current = options[hit.rank - 1]
                            piece = current.parent if citation.kind == "parent" else current.child
                            # 同父命中在交付时合并，回读时按原始单个命中核对其余全部字段。
                            if (
                                piece is None
                                or piece.text != passage.text
                                or piece.citation != citation.model_copy(update={"matches": (hit,)})
                            ):
                                raise DomainError(
                                    ErrorCode.EVIDENCE_REVOKED, "证据正文、版本或定位已变化"
                                )
                recall.worker.check()

        return RetrievedEvidence(
            recall.worker.run, recall.question, scope, result, bindings.budget, recheck
        )


def build_retriever(
    engine: Engine,
    access: PgAccess,
    registry: AgentRegistry,
    catalog: Catalog,
    run: RunContext,
    *,
    read_question: ReadQuestion,
    policy: Policy,
    checkpoint: Callable[[], None],
    embeddings: GatewayQueryEmbeddings | None = None,
    target: QdrantProjection | None = None,
    begin: Begin | None = None,
    approve_fallback: ApproveFallback | None = None,
    evidence: EvidenceBindings | None = None,
) -> WorkerRetriever:
    """为当前运行装配一次授权检索，调用 retrieve 获取可回查候选。

    问题端口负责在读正文前验证问题属于本次任务、主体和会话。
    检查点及稳定动作号由运行权威提供，真实外发由模型网关独立核准。
    启用重排的发布必须提供当次证据额度。旧画像不因端口存在而外发正文。
    """
    worker = _Worker(
        engine,
        access,
        registry,
        catalog,
        run,
        policy,
        read_question,
        checkpoint,
        embeddings,
        target,
        begin,
        approve_fallback,
    )
    worker.check()
    with worker.transaction() as (_, question):
        recall = _Recall(worker, question, evidence)
    return WorkerRetriever(recall)
