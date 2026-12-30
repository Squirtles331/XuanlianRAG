"""持久化代际、投递意图与核验结果。

所有写入使用调用方已授权的连接。模型调用跨事务时只交付登记成功的批次，
重新获取短事务后以代际行锁和请求身份共同约束回执。投影不能反向修改切片。
"""

from collections.abc import Sequence
from hashlib import sha256
from uuid import UUID, uuid5

from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import OutboxRelay
from industrial_ai.knowledge.indexing.contracts import (
    DocumentScope,
    EmbeddingBatch,
    EmbeddingSpace,
    IndexGeneration,
    IndexOrigin,
    IndexSource,
    ProjectionDelivery,
    Reconciliation,
    SourceChunk,
    Vector,
    VectorPoint,
)
from industrial_ai.knowledge.indexing.reconcile import decode_vector, encode_vector, payload


def _event(conn: Connection, generation: IndexGeneration, operation: str) -> None:
    """在当前主库事务中登记版本化事件。

    同一代际同一修订只有一个事件标识，事件不含正文或数值向量。
    """
    identifier = uuid5(generation.generation_id, f"{generation.revision}/{operation}")
    with Session(bind=conn, join_transaction_mode="rollback_only") as session:
        OutboxRelay.enqueue(
            session,
            generation.tenant_id,
            str(identifier),
            "index_generation",
            generation.generation_id,
            generation.revision,
            operation,
            {
                "chunk_set_id": str(generation.chunk_set_id),
                "space_id": str(generation.space_id),
                "state": generation.state,
                "verification_ref": str(generation.verification_ref)
                if generation.verification_ref
                else None,
            },
            "knowledge",
        )
        session.commit()


def fetch(
    conn: Connection, scope: DocumentScope, generation_id: UUID, *, lock: bool = False
) -> tuple[IndexGeneration, EmbeddingSpace]:
    """按租户、项目、资料空间和原版精确定位并复核服务端空间配置。

    切片处理还要匹配集合。文档发布时由已授权的原版锁定范围，不允许跨版取证。
    """
    statement = """
        SELECT g.*,s.config FROM index_generation g
        JOIN embedding_space s ON s.id=g.space_id
        WHERE g.id=:generation AND g.tenant_id=:tenant_id AND g.project_id=:project_id
          AND g.knowledge_space_id=:knowledge_space_id AND g.document_id=:document_id
          AND g.version_id=:version_id AND g.classification=:classification
    """
    row = (
        conn.execute(
            text(statement + (" FOR UPDATE OF g" if lock else " FOR SHARE OF g")),
            {
                **{k: getattr(scope, k) for k in DocumentScope.model_fields},
                "generation": generation_id,
            },
        )
        .mappings()
        .first()
    )
    if row is None or (
        isinstance(scope, IndexOrigin) and row["chunk_set_id"] != scope.chunk_set_id
    ):
        raise DomainError(ErrorCode.INDEX_NOT_READY, "无可用的索引代际")
    try:
        space = EmbeddingSpace.model_validate(row["config"])
        generation = IndexGeneration.model_validate(
            {k: row["id" if k == "generation_id" else k] for k in IndexGeneration.model_fields}
        )
        if space.space_id != generation.space_id:
            raise ValueError("空间配置与引用不一致")
        if generation.state != "BUILDING":
            report = Reconciliation.model_validate(row["verification"])
            if (
                report.passed != (generation.state == "VERIFIED")
                or report.generation_id != generation_id
                or report.expected_count != generation.expected_count
                or report.actual_count != generation.actual_count
            ):
                raise ValueError("验证记录不一致")
    except (KeyError, ValueError, TypeError):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "代际记录已损坏") from None
    return generation, space


def prepare(
    conn: Connection,
    source: IndexSource,
    space: EmbeddingSpace,
    request_id: UUID,
    actor: UUID,
    trace: UUID,
) -> IndexGeneration:
    """按完整输入和稳定请求号创建私有候选，重投时核查原有身份。

    主库唯一键隔离重投和并发。未完成候选不会修改可检索的当前绑定。
    """
    origin = source.origin()
    gen_id = uuid5(source.chunk_set_id, f"{space.space_id}/{request_id}")
    conn.execute(
        text("""
        INSERT INTO embedding_space(id,config) VALUES(:id,CAST(:config AS jsonb))
        ON CONFLICT(id) DO NOTHING
    """),
        dict(id=space.space_id, config=space.model_dump_json()),
    )
    inserted = conn.scalar(
        text("""
        INSERT INTO index_generation(id,tenant_id,project_id,knowledge_space_id,document_id,
            version_id,chunk_set_id,classification,space_id,request_id,actor_id,trace_id,expected_count)
        VALUES(:id,:tenant_id,:project_id,:knowledge_space_id,:document_id,:version_id,
            :chunk_set_id,:classification,:space_id,:request,:actor,:trace,:expected)
        ON CONFLICT(tenant_id,project_id,request_id) DO NOTHING RETURNING id
    """),
        dict(
            **origin.model_dump(),
            id=gen_id,
            space_id=space.space_id,
            request=request_id,
            actor=actor,
            trace=trace,
            expected=len(source.chunks),
        ),
    )
    if inserted is None:
        prior = conn.scalar(
            text("""
            SELECT id FROM index_generation
            WHERE tenant_id=:tenant AND project_id=:project AND request_id=:request
        """),
            dict(tenant=source.tenant_id, project=source.project_id, request=request_id),
        )
        if prior != gen_id:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "索引请求已绑定不同输入")
    generation, stored = fetch(conn, origin, gen_id, lock=True)
    if (
        stored != space
        or generation.expected_count != len(source.chunks)
        or generation.actor_id != actor
        or generation.request_id != request_id
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "索引请求与来源不一致")
    if inserted is not None:
        _event(conn, generation, "knowledge.index_building")
    return generation


def reserve(
    conn: Connection,
    generation: IndexGeneration,
    space: EmbeddingSpace,
    items: Sequence[SourceChunk],
    trace: UUID,
    *,
    reuse: bool,
) -> EmbeddingBatch | None:
    """先持久化外发意图和主库词法记录，再允许调用受控嵌入模型。

    复用必须已有显式授权，只能在相同安全范围、切片集合及模型空间内取
    更早且核验通过的同一子片。没有明确回执的历史请求不能自动二次计费。
    """
    args = dict(
        generation=generation.generation_id,
        chunk_set=generation.chunk_set_id,
        chunks=[c.chunk_id for c in items],
    )
    previous = {
        r.chunk_id: r
        for r in conn.execute(
            text("""
        SELECT chunk_id,state,input_hash FROM projection_delivery
        WHERE generation_id=:generation AND chunk_id=ANY(:chunks)
    """),
            args,
        )
    }
    reusable = {}
    if reuse:
        reusable = {
            r.chunk_id: r
            for r in conn.execute(
                text("""
            SELECT DISTINCT ON (p.chunk_id) p.chunk_id,p.generation_id,p.vector,p.vector_hash,
                p.input_hash FROM projection_delivery p
            JOIN index_generation g ON g.id=p.generation_id
            WHERE g.chunk_set_id=:chunk_set AND g.space_id=:space AND g.state='VERIFIED'
              AND g.build_order<:build_order AND p.chunk_id=ANY(:chunks)
              AND p.state='DELIVERED'
            ORDER BY p.chunk_id,g.build_order DESC
        """),
                {**args, "space": space.space_id, "build_order": generation.build_order},
            )
        }
    pending = []
    inserts = []
    for chunk in items:
        p = payload(
            generation, space, chunk.chunk_id, chunk.parent_id, chunk.ordinal, chunk.content_hash
        )
        prior = previous.get(chunk.chunk_id)
        if prior is not None:
            if prior.input_hash != p.input_hash:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "重复投影输入不一致")
            if prior.state == "REQUESTED":
                raise DomainError(ErrorCode.EFFECT_UNKNOWN, "模型批次缺少明确回执，需先对账")
            continue
        cached = reusable.get(chunk.chunk_id)
        if cached is not None:
            if cached.input_hash != p.input_hash:
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量复用摘要异常")
            decode_vector(space, cached.vector, cached.vector_hash)
        else:
            pending.append(chunk)
        inserts.append(
            dict(
                generation=generation.generation_id,
                chunk_set=generation.chunk_set_id,
                chunk=p.chunk_id,
                point=p.point_id,
                parent=p.parent_id,
                ordinal=p.ordinal,
                content=p.content_hash,
                input_hash=p.input_hash,
                state="EMBEDDED" if cached is not None else "REQUESTED",
                vector=cached.vector if cached is not None else None,
                signature=cached.vector_hash if cached is not None else None,
                reused=cached.generation_id if cached is not None else None,
            )
        )
    if not inserts:
        return None
    # 受限资料不得送至外部嵌入服务。拒绝发生在登记请求前，避免把
    # 根本不允许发出的批次误记成需要人工核对费用的未知调用。
    if pending and generation.classification == "D3_restricted":
        raise DomainError(ErrorCode.DATA_RESTRICTED, "受限资料禁止向量外发")
    batch_id = uuid5(
        generation.generation_id,
        "/".join(f"{r['chunk']}:{r['input_hash']}:{r['state']}" for r in inserts),
    )
    # 仅从已绑定的子片取原文字面生成词法表示，正文不进入消息或审计。
    # 插入条数通过同事务回查校验。任一引用缺失都要撤销整批意图。
    conn.execute(
        text("""
        INSERT INTO projection_delivery(generation_id,chunk_set_id,chunk_id,point_id,parent_id,
          ordinal,batch_id,content_hash,input_hash,state,vector,vector_hash,reused_from,lexemes)
        SELECT :generation,c.chunk_set_id,c.chunk_id,:point,c.parent_id,c.ordinal,:batch,
          c.content_hash,:input_hash,:state,:vector,:signature,:reused,to_tsvector('simple'::regconfig,c.body)
        FROM chunk c WHERE c.chunk_set_id=:chunk_set AND c.chunk_id=:chunk AND c.kind='child'
          AND c.parent_id=:parent AND c.content_hash=:content AND c.ordinal=:ordinal
    """),
        [{**row, "batch": batch_id} for row in inserts],
    )
    size = conn.scalar(
        text("""
        SELECT count(*) FROM projection_delivery WHERE generation_id=:generation AND batch_id=:batch
    """),
        dict(generation=generation.generation_id, batch=batch_id),
    )
    if size != len(inserts):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "索引意图与原版不符")
    if not pending:
        return None
    return EmbeddingBatch(
        **{k: getattr(generation, k) for k in IndexOrigin.model_fields},
        generation_id=generation.generation_id,
        actor_id=generation.actor_id,
        trace_id=trace,
        batch_id=batch_id,
        chunk_ids=tuple(c.chunk_id for c in pending),
        texts=tuple(c.text for c in pending),
    )


def store_vectors(
    conn: Connection, space: EmbeddingSpace, batch: EmbeddingBatch, vectors: tuple[Vector, ...]
) -> None:
    """以已登记的代际、批次和子片序号接收一次明确模型回执。

    数量、维度或任何子项失败都会回滚整批，保留先前已提交的待对账意图。
    """
    if len(vectors) != len(batch.chunk_ids):
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "向量批次数量不符")
    params = []
    for chunk, vector in zip(batch.chunk_ids, vectors, strict=True):
        raw = encode_vector(space, vector)
        params.append(
            dict(
                generation=batch.generation_id,
                batch=batch.batch_id,
                chunk=chunk,
                vector=raw,
                signature=sha256(raw).hexdigest(),
            )
        )
    updated = conn.execute(
        text("""
        UPDATE projection_delivery SET state='EMBEDDED',vector=:vector,vector_hash=:signature
        WHERE generation_id=:generation AND batch_id=:batch AND chunk_id=:chunk
          AND state='REQUESTED'
    """),
        params,
    )
    # 驱动批量更新可能不提供行数，统一复核实际落库数量。
    if updated.rowcount not in (-1, len(params)):
        raise DomainError(ErrorCode.STALE_FENCE, "向量回执已过期")
    count = conn.scalar(
        text("""
        SELECT count(*) FROM projection_delivery WHERE generation_id=:generation AND batch_id=:batch
          AND chunk_id=ANY(:chunks) AND state='EMBEDDED'
    """),
        dict(generation=batch.generation_id, batch=batch.batch_id, chunks=list(batch.chunk_ids)),
    )
    if count != len(params):
        raise DomainError(ErrorCode.STALE_FENCE, "向量回执不完整")


def lock_reuse(conn: Connection, generation: IndexGeneration, items: Sequence[SourceChunk]) -> bool:
    """发送前再次锁定全部复用来源，拒绝来自失效旧代的回执。

    只依赖更早的代际。按构建顺序锁定来源，避免并行重建产生相反的锁序。
    """
    refs = (
        conn.execute(
            text("""
        SELECT g.state FROM index_generation g WHERE g.id IN (
            SELECT reused_from FROM projection_delivery WHERE generation_id=:generation
              AND chunk_id=ANY(:chunks) AND reused_from IS NOT NULL
        ) ORDER BY g.build_order FOR SHARE
    """),
            dict(generation=generation.generation_id, chunks=[c.chunk_id for c in items]),
        )
        .scalars()
        .all()
    )
    if any(state != "VERIFIED" for state in refs):
        raise DomainError(ErrorCode.INDEX_NOT_READY, "向量复用来源已失效")
    return bool(refs)


def pending_points(
    conn: Connection,
    generation: IndexGeneration,
    space: EmbeddingSpace,
    items: Sequence[SourceChunk],
) -> tuple[VectorPoint, ...]:
    """逐项重建唯一待写向量，仅投递已有确定回执的记录。

    远端写入失败后仍可用相同点号和相同向量恢复，不重新调用模型。
    """
    rows = {
        r.chunk_id: r
        for r in conn.execute(
            text("""
        SELECT * FROM projection_delivery WHERE generation_id=:generation AND chunk_id=ANY(:chunks)
    """),
            dict(generation=generation.generation_id, chunks=[c.chunk_id for c in items]),
        )
    }
    points = []
    for c in items:
        row = rows.get(c.chunk_id)
        if row is None or row.state == "REQUESTED":
            raise DomainError(ErrorCode.EFFECT_UNKNOWN, "缺少模型回执")
        p = payload(generation, space, c.chunk_id, c.parent_id, c.ordinal, c.content_hash)
        delivery = ProjectionDelivery(
            batch_id=row.batch_id,
            payload=p,
            state=row.state,
            vector_hash=row.vector_hash,
            reused_from=row.reused_from,
        )
        if row.input_hash != p.input_hash or row.point_id != p.point_id or not delivery.vector_hash:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "投影身份异常")
        if delivery.state == "EMBEDDED":
            points.append(
                VectorPoint(
                    point_id=p.point_id,
                    payload=p,
                    vector=decode_vector(space, row.vector, delivery.vector_hash),
                )
            )
    return tuple(points)


def delivered(conn: Connection, generation_id: UUID, points: tuple[VectorPoint, ...]) -> None:
    """仅在目标明确完成后登记当前批次。

    跨代或已失效的确认不能推进其他投递。
    """
    changed = conn.execute(
        text("""
        UPDATE projection_delivery SET state='DELIVERED' WHERE generation_id=:generation
          AND point_id=ANY(:points) AND state='EMBEDDED' RETURNING point_id
    """),
        dict(generation=generation_id, points=[p.point_id for p in points]),
    )
    if set(changed.scalars()) != {p.point_id for p in points}:
        raise DomainError(ErrorCode.STALE_FENCE, "投递回执已过期")


def record_report(
    conn: Connection, generation: IndexGeneration, report: Reconciliation
) -> IndexGeneration:
    """在同一修订上原子登记核验结论和事件。

    不一致的完整报告也要提交，阻断该代际并保留故障分母。中途异常不生成报告。
    """
    report_id = uuid5(generation.generation_id, f"report/{generation.revision + 1}")
    saved = conn.scalar(
        text("""
        UPDATE index_generation SET state=:state,revision=revision+1,
          actual_count=:actual,verification_ref=:ref,verification=CAST(:report AS jsonb)
        WHERE id=:id AND revision=:revision RETURNING id
    """),
        dict(
            state="VERIFIED" if report.passed else "INVALID",
            actual=report.actual_count,
            ref=report_id,
            report=report.model_dump_json(),
            id=generation.generation_id,
            revision=generation.revision,
        ),
    )
    if saved is None:
        raise DomainError(ErrorCode.STALE_FENCE, "代际在核验时已变化")
    updated, _ = fetch(conn, generation, generation.generation_id)
    _event(
        conn, updated, "knowledge.index_verified" if report.passed else "knowledge.index_invalid"
    )
    return updated
