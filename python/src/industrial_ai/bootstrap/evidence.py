"""把已授权的融合名次接入独立重排动作和主库证据读取。

只有原问和有限的子片字面进入外发路径。父片在重排结束后逐项授权，
只交给当前工作进程。所有外部等待都在业务事务结束后进行。
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID, uuid5

from sqlalchemy import Connection

from industrial_ai.bootstrap.reranking import GatewayReranker, RerankDocument, RerankRequest
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.chunking.contracts import ChildChunk, ParentChunk
from industrial_ai.knowledge.chunking.evidence import (
    EvidencePair,
    EvidenceRef,
    read_children,
    read_evidence,
)
from industrial_ai.knowledge.indexing.contracts import EmbeddingSpace, IndexGeneration
from industrial_ai.knowledge.indexing.recall import confirm
from industrial_ai.knowledge.rag.contracts import (
    Citation,
    EvidenceBudget,
    QuoteSpan,
    RankedHit,
    Ranking,
    RerankPolicy,
    Snapshot,
)
from industrial_ai.knowledge.rag.evidence import Options, Piece
from industrial_ai.knowledge.rag.ranking import Candidates, Ranker, Response
from industrial_ai.platform.model_gateway import GatewayError
from industrial_ai.platform.security.contracts import Action, DataLevel
from industrial_ai.runtime.agent_runtime.contracts import RunContext

if TYPE_CHECKING:
    from industrial_ai.bootstrap.retrieval import _Recall


type ApproveRrf = Callable[[Connection, RunContext, Snapshot, UUID, ErrorCode], bool]
type MaySend = Callable[[Connection, RunContext, Snapshot, Candidates], bool]


@dataclass(frozen=True, slots=True, repr=False)
class EvidenceBindings:
    """本次运行的可用证据额度、模型网关及额外策略。

    may_send 只能进一步收紧外发。批准端口须按任务、当前画像和具体失败
    核对仍生效的降级评测与审批。缺少批准端口时不能使用融合分兜底。
    """

    budget: EvidenceBudget
    reranker: GatewayReranker | None
    approve_rrf: ApproveRrf | None = None
    may_send: MaySend | None = None


def _policy(scope: Snapshot) -> RerankPolicy:
    """只使用发布清单中明确固定的重排策略。

    运行时不能凭装配了网关就自动向外发送问题或内容。
    """
    policy = scope.profile.rerank
    if policy is None:
        raise DomainError(ErrorCode.NODE_DISABLED, "发布未启用重排")
    return policy


def _piece(
    scope: Snapshot,
    hit: RankedHit,
    pair: EvidencePair,
    block: ChildChunk | ParentChunk,
    ref: EvidenceRef,
) -> Piece:
    """保留本次实际交付层级的引用、原版坐标和内容摘要。

    证据号按代际、原版切片和检索画像固定，避免相同正文跨版本混用。
    表头复用、合并行、空格、公式及缓存值按切片原始映射返回。
    """
    binding = hit.candidate.binding
    evidence_id = uuid5(
        binding.generation_id,
        f"evidence/{scope.profile_id}/{scope.profile_digest}/{block.chunk_id}/{block.content_hash}",
    )
    citation = Citation(
        evidence_id=evidence_id,
        tenant_id=scope.tenant_id,
        project_id=scope.project_id,
        binding=binding,
        profile_id=scope.profile_id,
        profile_version=scope.profile_version,
        source_ref=pair.source_ref,
        parse_id=pair.parse_id,
        clean_id=pair.clean_id,
        classification=ref.classification,
        kind=block.kind,
        chunk_id=block.chunk_id,
        ordinal=block.ordinal,
        content_hash=block.content_hash,
        headings=block.headings,
        spans=tuple(QuoteSpan.model_validate(span.model_dump()) for span in block.spans),
        warnings=block.warnings,
        matches=(hit,),
    )
    return Piece(block.text, citation)


@dataclass(frozen=True, slots=True, repr=False)
class EvidenceReader:
    """只在同一次混合检索内使用授权快照及问题读取能力。

    不能通过提交序列化候选或另一个任务的结果来获取正文。
    """

    recall: "_Recall"
    bindings: EvidenceBindings

    def ranker(self) -> Ranker:
        """把主库和模型实现作为受信端口交给检索模块。

        运行权和取消由原工作进程检查，重排不另建任务状态。
        """
        return Ranker(
            EvidenceBudget.model_validate(self.bindings.budget),
            self.external,
            self.load,
            self.recall.worker.check,
        )

    def _children(
        self,
        conn: Connection,
        scope: Snapshot,
        space: EmbeddingSpace,
        generations: tuple[IndexGeneration, ...],
        inputs: Candidates,
    ) -> tuple[EvidenceRef, ...]:
        """核验精确子片读权和投递回执，按原始顺序生成主库读取引用。

        切片资源采用切片号与所属集合版本，不能仅凭同一文档内另一条
        授权读取。分级取自主库，不能由重排器或问题覆盖。
        """
        active = {b.generation_id: b for b in scope.bindings}
        sources = tuple(c.source for c in inputs)
        for c in inputs:
            if (
                active.get(c.source.generation_id) != c.binding
                or c.source.chunk_set_id != c.binding.chunk_set_id
            ):
                raise DomainError(ErrorCode.ACL_DENIED, "子片不属于当前授权集合")
            self.recall.worker.access.authorize(
                conn, c.source.chunk_id, Action.READ, str(c.binding.chunk_set_id)
            )
        truth = confirm(
            conn, space, generations, tuple((s.generation_id, s.chunk_id) for s in sources)
        )
        points = {(p.generation_id, p.chunk_id): p for p in truth}
        refs = []
        for c in inputs:
            s, b = c.source, c.binding
            point = points.get((s.generation_id, s.chunk_id))
            if (
                point is None
                or point.version_id != b.version_id
                or point.document_id != b.document_id
                or point.knowledge_space_id != b.knowledge_space_id
                or point.chunk_set_id != s.chunk_set_id
                or (point.parent_id, point.ordinal, point.content_hash)
                != (s.parent_id, s.ordinal, s.content_hash)
            ):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "重排子片来源发生变化")
            refs.append(
                EvidenceRef(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    knowledge_space_id=b.knowledge_space_id,
                    document_id=b.document_id,
                    version_id=b.version_id,
                    classification=point.classification,
                    chunk_set_id=b.chunk_set_id,
                    chunk_id=s.chunk_id,
                    parent_id=s.parent_id,
                    ordinal=s.ordinal,
                    content_hash=s.content_hash,
                )
            )
        return tuple(refs)

    def _may_send(self, conn: Connection, scope: Snapshot, inputs: Candidates) -> bool:
        """附加策略明确禁止外发时不生成模型请求。

        不确定状态和端口故障直接阻断，不能作为已获准的策略选择。
        """
        check = self.bindings.may_send
        if check is None:
            return True
        decision = check(conn, self.recall.worker.run, scope, inputs)
        if type(decision) is not bool:
            raise DomainError(ErrorCode.EGRESS_DENIED, "无法确认重排外发策略")
        return decision

    def external(self, scope: Snapshot, inputs: Candidates, top_n: int) -> Response:
        """仅用本次原问和已核准的子片发起一次独立 M09 重排动作。

        预检不得外发与实际网关治理拒绝分别处理。实际权限、预算、计费
        未知和租约异常均上抛，不在此处重试或申请业务降级。
        """
        policy = _policy(scope)
        worker = self.recall.worker
        question = self.recall.question
        gateway = self.bindings.reranker
        if gateway is None:
            return Response(failure=ErrorCode.PROVIDER_UNAVAILABLE)
        if (gateway.profile_id, gateway.profile_revision) != (
            policy.profile_id,
            policy.profile_revision,
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "重排画像修订与发布不一致")
        selected = frozenset(c.source.generation_id for c in inputs)
        with self.recall.live(scope, selected) as (conn, _, space, generations):
            refs = self._children(conn, scope, space, generations, inputs)
            if question.classification == DataLevel.D3_RESTRICTED or any(
                r.classification == DataLevel.D3_RESTRICTED.value for r in refs
            ):
                return Response(failure=ErrorCode.DATA_RESTRICTED)
            if not self._may_send(conn, scope, inputs):
                return Response(failure=ErrorCode.EGRESS_DENIED)
            bodies = read_children(conn, refs)
            documents = tuple(
                RerankDocument(
                    document_id=r.document_id,
                    version_id=r.version_id,
                    generation_id=c.source.generation_id,
                    chunk_set_id=r.chunk_set_id,
                    chunk_id=r.chunk_id,
                    classification=r.classification,
                    content_hash=r.content_hash,
                    text=body,
                )
                for r, c, body in zip(refs, inputs, bodies, strict=True)
            )

        def checkpoint() -> None:
            """发送前和回执后再查实际授权，不能依靠打开事务保持模型调用期间的锁。

            即使文档回到同一编号，审批、代际修订或分级改变也会终止本次工作。
            """
            worker.check()
            with self.recall.live(scope, selected) as (db, _, current, active):
                if refs != self._children(db, scope, current, active, inputs):
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "外发子片版本或分级已改变")
                if not self._may_send(db, scope, inputs):
                    raise DomainError(ErrorCode.EGRESS_DENIED, "重排外发已停用")

        if worker.begin is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "重排动作未接入运行意图")
        worker.check()
        request = RerankRequest(
            tenant_id=scope.tenant_id,
            project_id=scope.project_id,
            actor_id=scope.actor_id,
            trace_id=scope.trace_id,
            request_id=worker.begin(worker.run, "rerank"),
            root_run_id=worker.run.root_run_id,
            agent_ref=str(scope.agent_id),
            purpose=worker.run.purpose,
            object_id=question.object_id,
            object_version=question.object_version,
            classification=question.classification.value,
            query=question.text,
            documents=documents,
            top_n=top_n,
        )
        try:
            scores = gateway.rerank(request, checkpoint=checkpoint)
        except GatewayError as exc:
            if not policy.required and exc.code in (
                ErrorCode.PROVIDER_AUTH,
                ErrorCode.PROVIDER_UNAVAILABLE,
                ErrorCode.RATE_LIMIT,
                ErrorCode.MODEL_SCHEMA_INVALID,
            ):
                return Response(failure=exc.code)
            raise
        return Response(scores=scores)

    def _fallback(self, conn: Connection, scope: Snapshot, failure: ErrorCode) -> None:
        """实时核实针对本画像、运行用途和失败原因的降级批准。

        必需重排始终阻塞，不能借用独立的词法降级许可。
        """
        policy = _policy(scope)
        ref = policy.rrf_fallback_ref
        approve = self.bindings.approve_rrf
        if (
            policy.required
            or ref is None
            or approve is None
            or approve(conn, self.recall.worker.run, scope, ref, failure) is not True
        ):
            raise DomainError(ErrorCode.APPROVAL_REQUIRED, "重排降级缺少有效评测与批准")

    def load(
        self, scope: Snapshot, hits: tuple[RankedHit, ...], failure: ErrorCode | None
    ) -> tuple[Options, ...]:
        """在已核验的排序结果上独立授权父块，明确拒绝时只返回对应子片。

        读取端按批准的编号精确查询。禁止先读取完整集合再从返回值删除无权内容。
        """
        policy = _policy(scope)
        worker = self.recall.worker
        selected = frozenset(h.candidate.source.generation_id for h in hits)

        def parent_allowed(db: Connection, ref: EvidenceRef) -> bool:
            """父块与子块各自按资源及集合版鉴权，记录被拒绝的回填。

            权限库离线、凭据撤销等异常不能解释为可读，或被转换为一般空结果。
            """
            if not policy.fill_parents:
                return False
            try:
                worker.access.authorize(db, ref.parent_id, Action.READ, str(ref.chunk_set_id))
            except DomainError as exc:
                if exc.code != ErrorCode.ACL_DENIED:
                    raise
                worker.access.assert_live(db)
                worker.access.audit(
                    db,
                    "knowledge.parent",
                    ref.parent_id,
                    allowed=False,
                    reason=exc.code.value,
                    version=str(ref.chunk_set_id),
                )
                return False
            return True

        with self.recall.live(scope, selected) as (conn, _, space, generations):
            if failure is not None:
                self._fallback(conn, scope, failure)
            refs = self._children(conn, scope, space, generations, tuple(h.candidate for h in hits))
            pairs = read_evidence(conn, refs, authorize_parent=parent_allowed)
            return tuple(
                Options(
                    _piece(scope, hit, pair, pair.child, ref),
                    _piece(scope, hit, pair, pair.parent, ref) if pair.parent is not None else None,
                )
                for hit, pair, ref in zip(hits, pairs, refs, strict=True)
            )

    def verify(self, conn: Connection, scope: Snapshot, ranking: Ranking) -> None:
        """最终交付事务内核对实际选用的父块和降级审批。

        权限在选片后发生变化时整次阻断，不残留已经取回的父片文本或定位。
        """
        worker = self.recall.worker
        if ranking.failure is not None:
            self._fallback(conn, scope, ranking.failure)
            ref = ranking.fallback_ref
            if ref is None or ref != _policy(scope).rrf_fallback_ref:
                raise DomainError(ErrorCode.APPROVAL_REQUIRED, "降级凭据与画像不匹配")
            worker.access.audit(
                conn,
                "knowledge.rerank.fallback",
                ref,
                allowed=True,
                reason=ranking.failure.value,
                version=scope.profile_version,
            )
        for passage in ranking.passages:
            for citation in passage.citations:
                if citation.kind == "parent":
                    worker.access.authorize(
                        conn, citation.chunk_id, Action.READ, str(citation.binding.chunk_set_id)
                    )
                    worker.access.audit(
                        conn,
                        "knowledge.parent",
                        citation.chunk_id,
                        allowed=True,
                        reason="ALLOW",
                        version=str(citation.binding.chunk_set_id),
                    )
