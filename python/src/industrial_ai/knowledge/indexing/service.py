"""从已授权的切片修订构建双索引并复核代际。

工作票据、取消及运行状态由调用方的运行时负责。本服务持久化的只有索引事实，
重试需复用原请求号。外部模型调用期间不占用目录和代际的事务锁。
"""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from uuid import UUID, uuid5

from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.indexing import repository
from industrial_ai.knowledge.indexing.contracts import (
    EmbeddingBatch,
    EmbeddingSpace,
    IndexGeneration,
    IndexOrigin,
    IndexSource,
    LexicalHit,
    Purpose,
    Reconciliation,
    SourceChunk,
    Vector,
)
from industrial_ai.knowledge.indexing.qdrant import QdrantProjection
from industrial_ai.knowledge.indexing.reconcile import reconcile
from industrial_ai.knowledge.indexing.writer import guard

type Source = Callable[
    [UUID, UUID, UUID, str], AbstractContextManager[tuple[Connection, IndexSource, UUID, UUID]]
]
type Scope = Callable[
    [UUID, UUID, UUID, str], AbstractContextManager[tuple[Connection, UUID, UUID]]
]
type Policy = Callable[[Connection, IndexOrigin, UUID, EmbeddingSpace, Purpose], bool]
type Check = Callable[[], None]


def require_policy(
    policy: Policy,
    conn: Connection,
    origin: IndexOrigin,
    actor: UUID,
    space: EmbeddingSpace,
    purpose: Purpose,
) -> None:
    """逐次复核安全域、画像、分级及用途授权。

    目录读写授权不能替代外发、向量复用或投影授权。未知或缺少明确授权时拒绝。
    """
    if policy(conn, origin, actor, space, purpose) is not True:
        raise DomainError(ErrorCode.ACL_DENIED, "索引操作未获授权")


def _batches(
    chunks: tuple[SourceChunk, ...], limit: int, byte_limit: int
) -> Iterator[tuple[SourceChunk, ...]]:
    """按服务端固定画像的数量和输入预算划分工作。

    一旦单个子片超出上限则在任何外发前终止，不截断表格行组或量值。
    """
    if (
        not 1 <= limit <= 512
        or byte_limit < 1
        or any(len(c.text.encode()) > byte_limit for c in chunks)
    ):
        raise DomainError(ErrorCode.DOC_LIMIT, "子片超过模型输入限制")
    group: list[SourceChunk] = []
    size = 0
    for chunk in chunks:
        length = len(chunk.text.encode())
        if group and (len(group) >= limit or size + length > byte_limit):
            yield tuple(group)
            group = []
            size = 0
        group.append(chunk)
        size += length
    if group:
        yield tuple(group)


class IndexService:
    """由服务端装配的单一向量空间工作单元。

    批次安全策略和租约均为必填。消费者不能自行构造批准、模型端点或额度。
    """

    def __init__(
        self,
        *,
        source: Source,
        scope: Scope,
        resolve: Callable[[UUID], tuple[UUID, UUID, UUID]],
        space: EmbeddingSpace,
        embed: Callable[[EmbeddingSpace, EmbeddingBatch], tuple[Vector, ...]],
        batch_limit: int,
        input_limit: int,
        target: QdrantProjection,
        policy: Policy,
        reject: Callable[[UUID, ErrorCode], None],
    ) -> None:
        """绑定当前工作进程的可信端口和固定发布配置。

        高维向量额外按批次字节规模限制，避免单批回执耗尽内存。
        """
        self._source = source
        self._scope = scope
        self._resolve = resolve
        self._space = space
        self._embed = embed
        self._limit = min(512, batch_limit, 1048576 // space.dimensions)
        self._input_limit = input_limit
        self._target = target
        self._policy = policy
        self._reject = reject

    def consume(self, event_id: UUID, *, checkpoint: Check) -> IndexGeneration:
        """消费实际的切片完成事件，按空间派生稳定请求号。

        每种空间单独建代。旧事件只能定位原集合，不能修改已发布绑定。
        """
        checkpoint()
        return self.build(
            *self._resolve(event_id),
            request_id=uuid5(event_id, str(self._space.space_id)),
            checkpoint=checkpoint,
        )

    @contextmanager
    def _locked(
        self,
        origin: IndexOrigin,
        generation_id: UUID,
        purpose: Purpose,
        check: Check,
        *,
        building: bool = False,
    ) -> Iterator[tuple[Connection, IndexGeneration, UUID]]:
        """在每次写入前后检查原版授权、代际状态及运行时租约。

        锁住代际才允许向目标投影，其他工作者不能同时发送不同数值。
        投递确认丢失时只能重放已持久化的同一回执。
        """
        check()
        with self._scope(
            origin.document_id, origin.version_id, origin.chunk_set_id, "index.commit"
        ) as (conn, actor, trace):
            generation, space = repository.fetch(conn, origin, generation_id, lock=True)
            if space != self._space:
                raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "工作画像与代际不一致")
            if building and (generation.actor_id != actor or generation.state != "BUILDING"):
                raise DomainError(ErrorCode.STALE_FENCE, "索引构建权已失效")
            require_policy(self._policy, conn, origin, actor, space, purpose)
            check()
            yield conn, generation, trace
            check()
            require_policy(self._policy, conn, origin, actor, space, purpose)

    def build(
        self,
        document_id: UUID,
        version_id: UUID,
        chunk_set_id: UUID,
        *,
        request_id: UUID,
        checkpoint: Check,
    ) -> IndexGeneration:
        """登记候选并构建全部子片，正常返回不等于已经发布。

        同请求已核验时只返回原结果。核验失败保留差异，另行复核或创建新代际。
        """
        checkpoint()
        with self._source(document_id, version_id, chunk_set_id, "index.prepare") as (
            conn,
            source,
            actor,
            trace,
        ):
            origin = source.origin()
            if (origin.document_id, origin.version_id, origin.chunk_set_id) != (
                document_id,
                version_id,
                chunk_set_id,
            ) or not request_id.int:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "索引来源或请求号无效")
            require_policy(self._policy, conn, origin, actor, self._space, "build")
            batches = tuple(_batches(source.chunks, self._limit, self._input_limit))
            generation = repository.prepare(conn, source, self._space, request_id, actor, trace)
            checkpoint()
            if generation.state == "VERIFIED":
                return generation
            if generation.state == "INVALID":
                raise DomainError(ErrorCode.INDEX_NOT_READY, "原代际未通过核验")
        ref = generation.generation_id
        with self._locked(origin, ref, "project", checkpoint, building=True):
            self._target.ensure(self._space)
        for items in batches:
            with self._locked(origin, ref, "build", checkpoint, building=True) as (
                conn,
                current,
                trace,
            ):
                reuse = self._policy(conn, origin, actor, self._space, "reuse") is True
                batch = repository.reserve(conn, current, self._space, items, trace, reuse=reuse)
            # 意图与词法数据已提交。费用和未知结果由网关治理，在有明确向量回执前
            # 绝不把待对账记录当成可重试的全新收费请求。
            if batch is not None:
                try:
                    checkpoint()
                    vectors = self._embed(self._space, batch)
                except DomainError as exc:
                    self._reject(version_id, exc.code)
                    raise
                except Exception:
                    self._reject(version_id, ErrorCode.EFFECT_UNKNOWN)
                    raise DomainError(ErrorCode.EFFECT_UNKNOWN, "模型调用结果待对账") from None
                with self._locked(origin, ref, "build", checkpoint, building=True) as (conn, _, _):
                    repository.store_vectors(conn, self._space, batch, vectors)
            with self._locked(origin, ref, "project", checkpoint, building=True) as (
                conn,
                current,
                _,
            ):
                reused = repository.lock_reuse(conn, current, items)
                if reused:
                    require_policy(self._policy, conn, origin, actor, self._space, "reuse")
                points = repository.pending_points(conn, current, self._space, items)
                if points:
                    checkpoint()
                    self._target.upsert(self._space, points)
                    repository.delivered(conn, ref, points)
        updated, report = self._verify(origin, ref, checkpoint)
        if not report.passed:
            raise DomainError(ErrorCode.INDEX_NOT_READY, "索引双向核验未通过")
        return updated

    def _verify(
        self, origin: IndexOrigin, generation_id: UUID, check: Check
    ) -> tuple[IndexGeneration, Reconciliation]:
        """独占代际直至完整报告登记，避免构建中的半成品被标为损坏。

        已有明确投递回执后再复核目标。审批和发布是独立操作。
        """
        with self._locked(origin, generation_id, "verify", check) as (conn, generation, _):
            guard(conn, generation_id)
            if (
                generation.state == "BUILDING"
                and conn.scalar(
                    text("""
                SELECT count(*) FROM projection_delivery
                WHERE generation_id=:generation AND state='DELIVERED'
            """),
                    dict(generation=generation_id),
                )
                != generation.expected_count
            ):
                raise DomainError(ErrorCode.INDEX_NOT_READY, "索引投递尚未完成")
            report = reconcile(conn, generation, self._space, self._target, check)
            return repository.record_report(conn, generation, report), report

    def inspect(
        self, document_id: UUID, version_id: UUID, chunk_set_id: UUID, generation_id: UUID
    ) -> IndexGeneration:
        """在实时写权限下查看构建进度，不触发任何模型或投影操作。

        仅可读取指定切片集合及服务端已绑定空间的代际。
        """
        with self._source(document_id, version_id, chunk_set_id, "index.inspect") as (
            conn,
            source,
            actor,
            _,
        ):
            generation, space = repository.fetch(conn, source.origin(), generation_id)
            if space != self._space:
                raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "向量空间不一致")
            require_policy(self._policy, conn, source.origin(), actor, space, "build")
            return generation

    def reconcile(
        self,
        document_id: UUID,
        version_id: UUID,
        chunk_set_id: UUID,
        generation_id: UUID,
        *,
        checkpoint: Check,
    ) -> Reconciliation:
        """重新对账指定代际，无论是否通过均返回完整差异统计。

        核验失败会使该代际不能再通过发布活检，不自动删除远端点。
        """
        checkpoint()
        with self._source(document_id, version_id, chunk_set_id, "index.inspect") as (
            conn,
            source,
            actor,
            _,
        ):
            require_policy(self._policy, conn, source.origin(), actor, self._space, "verify")
        return self._verify(source.origin(), generation_id, checkpoint)[1]

    def lexical(
        self,
        document_id: UUID,
        version_id: UUID,
        chunk_set_id: UUID,
        generation_id: UUID,
        query: str,
        *,
        limit: int = 40,
    ) -> tuple[LexicalHit, ...]:
        """只对仍获授权且已发布的精确代际执行主库词法查询。

        simple 词典作基础匹配。编号及中文连续字面另做原样子串查找，
        不引入未经批准的中文分词器，不返回原文或向量。
        """
        if not query.strip() or len(query) > 512 or "\x00" in query or not 1 <= limit <= 100:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "词法查询参数无效")
        with self._scope(document_id, version_id, chunk_set_id, "index.read") as (conn, actor, _):
            row = (
                conn.execute(
                    text("""
                SELECT g.tenant_id,g.project_id,g.knowledge_space_id,g.document_id,
                    g.version_id,g.classification,g.chunk_set_id
                FROM index_generation g JOIN generation_binding b ON b.generation_id=g.id
                WHERE g.id=:generation AND g.chunk_set_id=:chunk_set AND g.state='VERIFIED'
                  AND g.space_id=:space AND g.document_id=:doc AND g.version_id=:version
                FOR SHARE OF g,b
            """),
                    dict(
                        generation=generation_id,
                        chunk_set=chunk_set_id,
                        space=self._space.space_id,
                        doc=document_id,
                        version=version_id,
                    ),
                )
                .mappings()
                .first()
            )
            if row is None:
                raise DomainError(ErrorCode.INDEX_NOT_READY, "无已发布的索引代际")
            origin = IndexOrigin.model_validate(row)
            require_policy(self._policy, conn, origin, actor, self._space, "read")
            hits = conn.execute(
                text("""
                WITH term AS (SELECT convert_from(:query,'UTF8') AS phrase),
                q AS (SELECT phrase,plainto_tsquery('simple'::regconfig,phrase) AS terms FROM term)
                SELECT p.chunk_id,p.parent_id,ts_rank(p.lexemes,q.terms) AS score
                FROM projection_delivery p JOIN chunk c
                  ON c.chunk_set_id=p.chunk_set_id AND c.chunk_id=p.chunk_id
                CROSS JOIN q WHERE p.generation_id=:generation AND p.state='DELIVERED'
                  AND p.content_hash=c.content_hash
                  AND (p.lexemes @@ q.terms OR strpos(c.body,q.phrase)>0)
                ORDER BY score DESC,p.chunk_id LIMIT :limit
            """),
                dict(query=query.encode(), generation=generation_id, limit=limit),
            )
            return tuple(
                LexicalHit(
                    generation_id=generation_id,
                    chunk_set_id=chunk_set_id,
                    chunk_id=h.chunk_id,
                    parent_id=h.parent_id,
                    score=h.score,
                )
                for h in hits
            )
