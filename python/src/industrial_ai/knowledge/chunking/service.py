"""父子切片授权工作单元与只读预览。

清洗版本和策略共同确定幂等键。父子实体与后续事件在同一授权事务登记，
重复投递只能读取同一结果，缺失或损坏的记录必须显式恢复。
"""

import json
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import replace
from hashlib import sha256
from itertools import batched, chain
from uuid import UUID, uuid4

from sqlalchemy import Connection, RowMapping, text
from sqlalchemy.orm import Session

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import OutboxRelay, payload_hash_of
from industrial_ai.knowledge.chunking.contracts import (
    ChildChunk,
    ChunkOrigin,
    ChunkPage,
    ChunkSet,
    ChunkView,
    Level,
    ParentChunk,
    digest,
)
from industrial_ai.knowledge.chunking.engine import (
    Checkpoint,
    ChunkInput,
    account_record,
    build_chunks,
    verify_source,
)

type ChunkSource = Callable[
    [UUID, UUID, str], AbstractContextManager[tuple[Connection, ChunkInput, UUID, UUID]]
]
_PAGE_TARGET_BYTES = 4 * 1024 * 1024


def _scope(origin: ChunkOrigin) -> dict[str, UUID | str]:
    """从权威清洗版本确定隔离范围。

    不能按正文摘要查找其他项目或另一个版本的结果。
    """
    return dict(
        tenant=origin.tenant_id,
        project=origin.project_id,
        doc=origin.document_id,
        version=origin.version_id,
        clean=origin.clean_id,
        policy=digest(origin.strategy.storage_json()),
    )


def _digest(result: ChunkSet) -> str:
    """逐条计算集合摘要，避免构造整份切片的第二份序列化副本。

    集合身份已绑定来源和策略。父块在前、子块在后，各自按序号计入摘要。
    """
    state = sha256(result.chunk_set_id.bytes)
    for item in chain(result.parents, result.children):
        state.update(item.model_dump_json().encode())
        state.update(b"\n")
    return state.hexdigest()


def _pin(source: ChunkInput, chunk_set_id: UUID | None) -> ChunkInput:
    """仅允许在同一受权清洗版本、同一组策略参数下定位当前或旧版切片。

    不能按外部传入的集合编号直接取正文。依据已授权来源重算身份，再查询
    该身份对应的记录，其他版本、租户和策略的编号一律按无权访问处理。
    """
    origin = source.origin
    if chunk_set_id is None or chunk_set_id == origin.identity():
        return source
    if origin.strategy.boundary_revision == 2:
        prior = origin.strategy.model_copy(update={"boundary_revision": 1})
        legacy = origin.model_copy(update={"strategy": prior})
        if chunk_set_id == legacy.identity():
            return replace(source, origin=legacy)
    raise DomainError(ErrorCode.ACL_DENIED, "无可访问的切片集合")


def _metadata(conn: Connection, origin: ChunkOrigin) -> RowMapping | None:
    """按授权域和已固定策略定位不可变切片集合。

    批次提交只复核该集合仍属于真实清洗版本，不能将元数据视作正文完整性
    证明。首次读取正文或执行完整性复核时仍须经过全部父子记录校验。
    """
    row = (
        conn.execute(
            text("""
        SELECT id,clean_digest,classification,strategy,parent_count,child_count,result_digest
        FROM chunk_set WHERE tenant_id=:tenant AND project_id=:project
          AND document_id=:doc AND version_id=:version
          AND clean_id=:clean AND strategy_digest=:policy
    """),
            _scope(origin),
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    if (
        row["id"] != origin.identity()
        or row["clean_digest"] != origin.clean_digest
        or row["strategy"] != json.loads(origin.strategy.storage_json())
        or row["classification"] != origin.classification
    ):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "切片集合来源异常")
    return row


def _lookup(
    conn: Connection, source: ChunkInput, check: Checkpoint | None = None
) -> ChunkSet | None:
    """对照清洗修订重新核验保存的父子关系、数量、内容和位置。

    无集合才表示未处理。集合存在而切片缺失时不允许返回空页或覆盖历史记录。
    """
    origin = source.origin
    row = _metadata(conn, origin)
    if row is None:
        return None
    parents: list[ParentChunk] = []
    children: list[ChildChunk] = []
    statement = text("""
        SELECT chunk_set_id,chunk_id,kind,ordinal,parent_id,content_hash,token_count,
            body AS text,locator AS spans,headings,warnings
        FROM chunk WHERE chunk_set_id=:id ORDER BY kind DESC,ordinal
    """)
    try:
        # 服务端游标按批取回，限制驱动缓存的 JSON 记录量。即使预览仅请求一条，
        # 也必须复核集合摘要和完整父子关系，不能让缺失的记录被分页隐藏。
        record_bytes = 0
        with conn.execute(
            statement, dict(id=row["id"]), execution_options={"yield_per": 16}
        ) as rows:
            for i, record in enumerate(rows.mappings()):
                if check is not None and i % 64 == 0:
                    check()
                if record["kind"] == "parent":
                    parents.append(ParentChunk.model_validate(record))
                    record_bytes = account_record(record_bytes, parents[-1])
                else:
                    children.append(ChildChunk.model_validate(record))
                    record_bytes = account_record(record_bytes, children[-1])
                if len(parents) > row["parent_count"] or len(children) > row["child_count"]:
                    raise ValueError("集合含未登记的切片")
        if len(parents) != row["parent_count"] or len(children) != row["child_count"]:
            raise ValueError("切片记录缺失")
        result = ChunkSet(
            **origin.model_dump(),
            chunk_set_id=row["id"],
            parents=tuple(parents),
            children=tuple(children),
        )
        if row["result_digest"] != _digest(result):
            raise ValueError("集合校验失败")
        verify_source(result, source)
        return result
    except (ValueError, KeyError, IndexError, TypeError):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "切片数据不完整") from None


def _required(conn: Connection, source: ChunkInput, check: Checkpoint | None = None) -> ChunkSet:
    """按精确版本取回切片。

    查询不得隐式创建切片或触发索引。
    """
    result = _lookup(conn, source, check)
    if result is None:
        raise DomainError(ErrorCode.NO_EVIDENCE, "此版本尚无切片")
    return result


def _persist(
    conn: Connection,
    source: ChunkInput,
    result: ChunkSet,
    actor: UUID,
    trace: UUID,
    check: Checkpoint | None,
) -> ChunkSet:
    """登记不可变集合并分批插入父子记录。

    并发等待后只接受相同结果。后续事件写入失败和租约失效均需整笔回滚。
    """
    scope = _scope(result)
    signature = _digest(result)
    inserted = conn.scalar(
        text("""
        INSERT INTO chunk_set(id,tenant_id,project_id,document_id,version_id,clean_id,
            clean_digest,classification,strategy_digest,strategy,schema_version,
            actor_id,trace_id,result_digest,parent_count,child_count)
        VALUES(:id,:tenant,:project,:doc,:version,:clean,:origin,:classification,:policy,
            CAST(:strategy AS jsonb),1,:actor,:trace,:signature,:parents,:children)
        ON CONFLICT ON CONSTRAINT uq_chunk_origin DO NOTHING RETURNING id
    """),
        {
            **scope,
            "id": result.chunk_set_id,
            "origin": result.clean_digest,
            "classification": result.classification,
            "strategy": result.strategy.storage_json(),
            "actor": actor,
            "trace": trace,
            "signature": signature,
            "parents": len(result.parents),
            "children": len(result.children),
        },
    )
    if inserted is None:
        existing = _required(conn, source, check)
        if existing != result:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "相同输入已有不同切片集合")
        return existing

    # 必须按父、子的顺序写入。所有正文及定位用绑定参数传递，禁止拼入 SQL 文本。
    # 主体、版本和分级来自授权上下文，外键同时约束父引用、版本域和级别。
    statement = text("""
        INSERT INTO chunk(chunk_set_id,chunk_id,tenant_id,project_id,document_id,version_id,
            classification,kind,ordinal,parent_id,content_hash,token_count,body,locator,headings,warnings)
        VALUES(:set_id,:id,:tenant,:project,:doc,:version,:classification,:kind,:ordinal,:parent,
            :hash,:tokens,convert_from(:body,'UTF8'),CAST(convert_from(:locator,'UTF8') AS jsonb),
            CAST(convert_from(:headings,'UTF8') AS jsonb),CAST(:warnings AS jsonb))
    """)
    for batch in batched(chain(result.parents, result.children), 64, strict=False):
        if check is not None:
            check()
        conn.execute(
            statement,
            [
                dict(
                    **scope,
                    set_id=result.chunk_set_id,
                    id=item.chunk_id,
                    classification=result.classification,
                    kind=item.kind,
                    ordinal=item.ordinal,
                    parent=item.parent_id,
                    hash=item.content_hash,
                    tokens=item.token_count,
                    body=item.text.encode(),
                    locator=(
                        "[" + ",".join(s.model_dump_json() for s in item.spans) + "]"
                    ).encode(),
                    headings=json.dumps(item.headings, ensure_ascii=False).encode(),
                    warnings=json.dumps(item.warnings),
                )
                for item in batch
            ],
        )
    with Session(bind=conn, join_transaction_mode="rollback_only") as session:
        OutboxRelay.enqueue(
            session,
            result.tenant_id,
            str(uuid4()),
            "chunk_set",
            result.chunk_set_id,
            1,
            "knowledge.chunked",
            {"chunk_set_id": str(result.chunk_set_id), "digest": signature},
            "knowledge",
        )
        session.commit()
    return result


def _preview(
    rows: tuple[ParentChunk | ChildChunk, ...], start: int, limit: int
) -> tuple[ChunkView, ...]:
    """返回不含内部摘要的切片页，宽表按字节提前换页。

    页大小是目标值。单个已通过集合上限检查的片段必须能完整返回，
    否则可能产生空页、游标不前进或一个单元格被截断的问题。
    """
    size = 0
    items: list[ChunkView] = []
    for item in rows[start : start + limit]:
        view = ChunkView.model_validate({k: getattr(item, k) for k in ChunkView.model_fields})
        size += len(view.model_dump_json().encode())
        if items and size > _PAGE_TARGET_BYTES:
            break
        items.append(view)
    return tuple(items)


def chunked_event(
    conn: Connection, event_id: UUID, tenant: UUID, project: UUID, actor: UUID
) -> tuple[UUID, UUID, UUID]:
    """仅从真实投递中还原同一主体、项目和版本的切片集合编号。

    载荷摘要须与主库中不可变集合的编号和结果摘要一致。事件只能定位，
    不能代替后续处理时的原件授权、数据分级与外发授权。
    """
    row = conn.execute(
        text("""
        SELECT c.document_id,c.version_id,c.id,c.result_digest,e.payload_hash
        FROM outbox_event e
        JOIN outbox_delivery d ON d.event_id=e.event_id AND d.tenant_id=e.tenant_id
        JOIN chunk_set c ON c.tenant_id=e.tenant_id AND c.id=e.aggregate_id
        WHERE e.tenant_id=:tenant AND e.event_id=:event AND e.operation='knowledge.chunked'
          AND e.aggregate_type='chunk_set' AND e.aggregate_version=1 AND d.target='knowledge'
          AND c.project_id=:project AND c.actor_id=:actor AND c.schema_version=1
    """),
        dict(tenant=tenant, project=project, actor=actor, event=str(event_id)),
    ).first()
    if row is None or row.payload_hash != payload_hash_of(
        {"chunk_set_id": str(row.id), "digest": row.result_digest}
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "无可访问的切片事件")
    return row.document_id, row.version_id, row.id


class ChunkService:
    """受信工作进程及预览入口共用的切片服务。

    每次操作都由原件目录授权，事件及已知切片编号不能单独授予访问权。
    """

    def __init__(
        self,
        source: ChunkSource,
        resolve: Callable[[UUID], tuple[UUID, UUID]],
        reject: Callable[[UUID, ErrorCode], None],
    ) -> None:
        """绑定清洗来源、投递解析和脱敏审计。

        计算期间不占用数据库连接。
        """
        self._source = source
        self._resolve = resolve
        self._reject = reject

    def consume(self, event_id: UUID, *, checkpoint: Checkpoint | None = None) -> ChunkSet:
        """消费一次经核验的清洗事件。

        重投时由持久化业务键消重，仍要检查当前权限和清洗处置。
        """
        return self.build(*self._resolve(event_id), checkpoint=checkpoint)

    def build(
        self, document_id: UUID, version_id: UUID, *, checkpoint: Checkpoint | None = None
    ) -> ChunkSet:
        """短事务取源，锁外切片，再复核原版、主体和策略。

        提交前最后一次检查租约，防止失效任务在等待锁或写入事件后提交。
        """
        with self._source(document_id, version_id, "chunk.prepare") as (conn, source, actor, trace):
            if checkpoint is not None:
                checkpoint()
            existing = _lookup(conn, source, checkpoint)
            if existing is not None:
                if checkpoint is not None:
                    checkpoint()
                return existing
        try:
            result = build_chunks(source, checkpoint=checkpoint)
        except DomainError as exc:
            self._reject(version_id, exc.code)
            raise
        with self._source(document_id, version_id, "chunk.commit") as (
            conn,
            current,
            user,
            request,
        ):
            if (source, actor, trace) != (current, user, request):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "切片输入已变化")
            if checkpoint is not None:
                checkpoint()
            saved = _persist(conn, current, result, user, request, checkpoint)
            if checkpoint is not None:
                checkpoint()
            return saved

    @contextmanager
    def _index_source(
        self, document_id: UUID, version_id: UUID, chunk_set_id: UUID, operation: str
    ) -> Iterator[tuple[Connection, ChunkInput, UUID, UUID]]:
        """索引工作单元只能绑定明确指定的集合和允许的处理动作。

        全部事务沿用目录、解析和清洗的授权链，不能在策略切换时默认选择新集合。
        """
        if not isinstance(chunk_set_id, UUID) or operation not in (
            "index.prepare",
            "index.commit",
            "index.inspect",
            "index.read",
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "索引来源或操作无效")
        with self._source(document_id, version_id, operation) as (conn, source, actor, trace):
            yield conn, _pin(source, chunk_set_id), actor, trace

    @contextmanager
    def processing_source(
        self, document_id: UUID, version_id: UUID, chunk_set_id: UUID, operation: str
    ) -> Iterator[tuple[Connection, ChunkSet, UUID, UUID]]:
        """在当前授权事务内读取已完整核验的父子切片。

        主体与追踪号只取自受信来源。缺失集合不触发自动重建。
        """
        with self._index_source(document_id, version_id, chunk_set_id, operation) as (
            conn,
            source,
            actor,
            trace,
        ):
            yield conn, _required(conn, source), actor, trace

    @contextmanager
    def processing_scope(
        self, document_id: UUID, version_id: UUID, chunk_set_id: UUID, operation: str
    ) -> Iterator[tuple[Connection, UUID, UUID]]:
        """在每个批次的事务内重新核验授权和不可变集合归属。

        不重复加载全部切片。凭据、保留期或原件状态发生变化时，
        由同一目录事务拒绝操作并撤销本批写入。
        """
        with self._index_source(document_id, version_id, chunk_set_id, operation) as (
            conn,
            source,
            actor,
            trace,
        ):
            if _metadata(conn, source.origin) is None:
                raise DomainError(ErrorCode.NO_EVIDENCE, "此版本尚无切片")
            yield conn, actor, trace

    def read(
        self, document_id: UUID, version_id: UUID, *, chunk_set_id: UUID | None = None
    ) -> ChunkSet:
        """向受权内部调用方交付核验过的完整集合。

        读取不产生投递事件，不代表索引或发布成功。
        """
        with self._source(document_id, version_id, "chunk.read") as (conn, source, _, _):
            return _required(conn, _pin(source, chunk_set_id))

    def page(
        self,
        document_id: UUID,
        version_id: UUID,
        *,
        kind: Level = "child",
        chunk_set_id: UUID | None = None,
        chunk_id: UUID | None = None,
        parent_id: UUID | None = None,
        cursor: UUID | None = None,
        limit: int = 20,
    ) -> ChunkPage:
        """在授权事务内按层级、所属父块及游标筛选。

        游标必须属于当前结果，跨版本或跨父引用统一拒绝。响应只投影公开字段。
        """
        with self._source(document_id, version_id, "chunk.read") as (conn, source, _, _):
            if (
                not 1 <= limit <= 100
                or kind not in ("parent", "child")
                or (parent_id is not None and kind != "child")
                or (chunk_id is not None and cursor is not None)
            ):
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "切片分页参数无效")
            result = _required(conn, _pin(source, chunk_set_id))
            rows: tuple[ParentChunk | ChildChunk, ...] = (
                result.parents if kind == "parent" else result.children
            )
            if parent_id is not None:
                rows = tuple(c for c in rows if c.parent_id == parent_id)
            if chunk_id is not None:
                rows = tuple(c for c in rows if c.chunk_id == chunk_id)
            start = (
                0
                if cursor is None
                else next((i + 1 for i, c in enumerate(rows) if c.chunk_id == cursor), -1)
            )
            if not rows or start < 0:
                raise DomainError(ErrorCode.ACL_DENIED, "无可访问的切片位置")
            selected = _preview(rows, start, limit)
            return ChunkPage(
                chunk_set_id=result.chunk_set_id,
                document_id=document_id,
                version_id=version_id,
                clean_id=result.clean_id,
                strategy=result.strategy,
                parent_count=len(result.parents),
                child_count=len(result.children),
                matched_count=len(rows),
                items=selected,
                next_cursor=selected[-1].chunk_id if start + len(selected) < len(rows) else None,
            )
