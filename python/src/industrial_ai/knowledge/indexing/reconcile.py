"""对同一隔离代际执行主库和远端的双向核验。

两个游标独立推进。主库按子片序号读取，向量端使用原生滚动游标。
只保留编号和固定字段，向量按目标页从主库取回并比较，不执行自动删除。
"""

import math
import struct
from collections.abc import Callable
from hashlib import sha256
from time import monotonic
from uuid import UUID

from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.indexing.contracts import (
    EmbeddingSpace,
    IndexGeneration,
    IndexOrigin,
    PointPayload,
    Reconciliation,
    Vector,
    VectorPoint,
)
from industrial_ai.knowledge.indexing.qdrant import QdrantProjection

_SOURCE_PAGE = 128
_TARGET_PAGE = 97
_MAX_TARGET = 40000


def encode_vector(space: EmbeddingSpace, vector: Vector) -> bytes:
    """将有限向量固化为大端单精度数据，拒绝维度错误或下溢的零方向。

    主库和远端写入同一份舍入后的数值，避免把客户端精度差异当成模型漂移。
    """
    if len(vector) != space.dimensions or any(
        type(x) not in (float, int) or not math.isfinite(x) or abs(x) > 3.40282346e38
        for x in vector
    ):
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "模型返回的向量与空间不符")
    raw = struct.pack(f"!{space.dimensions}f", *vector)
    if space.metric == "cosine" and not any(struct.unpack(f"!{space.dimensions}f", raw)):
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "不能使用无方向的余弦向量")
    return raw


def decode_vector(space: EmbeddingSpace, raw: bytes, signature: str) -> Vector:
    """复核主库向量字节、维数、有效值及摘要。

    已有记录损坏时进入恢复流程，不能因缓存损坏重新发起收费调用。
    """
    if len(raw) != 4 * space.dimensions or sha256(raw).hexdigest() != signature:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量回执校验失败")
    values: Vector = struct.unpack(f"!{space.dimensions}f", raw)
    if not all(math.isfinite(x) for x in values) or (space.metric == "cosine" and not any(values)):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量回执数值无效")
    return values


def _same_vector(space: EmbeddingSpace, expected: Vector, observed: Vector) -> bool:
    """余弦集合按单位向量比较，其他度量按实际存储的单精度值比较。

    余弦归一化会发生有限精度误差。检查每个分量和总偏差，不能仅按方向近似命中。
    """
    if len(observed) != space.dimensions:
        return False
    if space.metric != "cosine":
        return encode_vector(space, expected) == encode_vector(space, observed)
    length = math.hypot(*expected)
    normalized = tuple(x / length for x in expected)
    return math.dist(normalized, observed) <= 1e-5 and all(
        math.isclose(x, y, rel_tol=1e-5, abs_tol=1e-7)
        for x, y in zip(normalized, observed, strict=True)
    )


def payload(
    generation: IndexGeneration,
    space: EmbeddingSpace,
    chunk_id: UUID,
    parent_id: UUID,
    ordinal: int,
    content_hash: str,
) -> PointPayload:
    """从不可变来源计算完整载荷，输入摘要绑定原字面及其处理约定。

    空间标识已经包含安全域、模型和预处理版本，代际编号只用于隔离点。
    """
    if generation.space_id != space.space_id:
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "代际绑定的向量空间不一致")
    return PointPayload(
        **{k: getattr(generation, k) for k in IndexOrigin.model_fields},
        space_id=space.space_id,
        security_domain=space.security_domain,
        generation_id=generation.generation_id,
        chunk_id=chunk_id,
        parent_id=parent_id,
        ordinal=ordinal,
        content_hash=content_hash,
        input_hash=sha256(space.space_id.bytes + bytes.fromhex(content_hash)).hexdigest(),
    )


def _inventory(
    conn: Connection, generation: IndexGeneration, space: EmbeddingSpace, check: Callable[[], None]
) -> tuple[dict[UUID, PointPayload], set[UUID], int]:
    """以真实子片为分母，逐页比对主库投递和词法索引。

    必须从子片左联投递表。仅统计已有投递会把未发送的子片从分母中漏掉。
    """
    expected: dict[UUID, PointPayload] = {}
    invalid: set[UUID] = set()
    cursor = pages = 0
    while True:
        check()
        rows = conn.execute(
            text("""
            SELECT c.chunk_id,c.parent_id,c.ordinal,c.content_hash,p.point_id,p.input_hash,
               (p.state='DELIVERED' AND p.content_hash=c.content_hash
                AND p.parent_id=c.parent_id AND p.ordinal=c.ordinal
                AND p.lexemes=to_tsvector('simple'::regconfig,c.body)
                AND p.vector_hash=encode(sha256(p.vector),'hex')) AS valid
            FROM chunk c LEFT JOIN projection_delivery p
              ON p.generation_id=:generation AND p.chunk_set_id=c.chunk_set_id
              AND p.chunk_id=c.chunk_id
            WHERE c.chunk_set_id=:chunk_set AND c.kind='child' AND c.ordinal>:cursor
            ORDER BY c.ordinal LIMIT :size
        """),
            dict(
                generation=generation.generation_id,
                chunk_set=generation.chunk_set_id,
                cursor=cursor,
                size=_SOURCE_PAGE,
            ),
        ).all()
        if not rows:
            break
        pages += 1
        for row in rows:
            if row.ordinal != cursor + 1 or row.ordinal > generation.expected_count:
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "索引源序号异常")
            cursor = row.ordinal
            item = payload(generation, space, row.chunk_id, row.parent_id, cursor, row.content_hash)
            expected[item.point_id] = item
            if not row.valid or row.point_id != item.point_id or row.input_hash != item.input_hash:
                invalid.add(item.point_id)
        if len(rows) < _SOURCE_PAGE:
            break
    if len(expected) != generation.expected_count:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "登记分母与切片数不符")
    return expected, invalid, pages


def reconcile(
    conn: Connection,
    generation: IndexGeneration,
    space: EmbeddingSpace,
    target: QdrantProjection,
    check: Callable[[], None],
) -> Reconciliation:
    """持有当前代际锁时完整核对缺失、孤儿、重复、载荷及存储内容。

    一次扫描只针对不可变子片集合。连接中断或游标不前进时终止整次扫描，
    禁止根据半页结果删除数据或生成可发布凭证。
    """
    start = monotonic()
    check()
    target.check_space(space)
    expected, invalid, source_pages = _inventory(conn, generation, space, check)
    total = len(expected)
    sample = {1, (total + 1) // 2, total}
    seen: set[UUID] = set()
    cursor: UUID | None = None
    actual = duplicates = orphans = matches = pages = probes = failures = 0
    # 同一页需要同时保留目标点及主库向量。按维数限制分量总量，
    # 避免极高维空间用尽工作进程内存，分页边界仍与源游标独立。
    page_limit = min(_TARGET_PAGE, 1048576 // space.dimensions)
    while True:
        check()
        page = target.scroll(space, generation.generation_id, cursor, page_limit)
        pages += 1
        actual += len(page.points)
        if actual > _MAX_TARGET or pages > _MAX_TARGET or len(page.points) > page_limit:
            raise DomainError(ErrorCode.DOC_LIMIT, "目标代际扫描超限")
        # 目标页与源页边界无关。只按本页真实点号加载向量，不能把未在
        # 当前源页出现的点误报为孤儿。读取按主库代际限定，不借用相邻代的回执。
        vectors = (
            {
                row.point_id: row
                for row in conn.execute(
                    text("""
                SELECT point_id, vector, vector_hash FROM projection_delivery
                WHERE generation_id=:generation AND point_id=ANY(:points)
                  AND state='DELIVERED'
            """),
                    dict(
                        generation=generation.generation_id,
                        points=[p.point_id for p in page.points],
                    ),
                )
            }
            if page.points
            else {}
        )
        for point in page.points:
            key = point.point_id
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            item = expected.get(key)
            if item is None:
                orphans += 1
                continue
            row = vectors.get(key)
            if row is None or item != point.payload or key in invalid:
                invalid.add(key)
                continue
            vector = decode_vector(space, row.vector, row.vector_hash)
            if not _same_vector(space, vector, point.vector):
                invalid.add(key)
                continue
            matches += 1
            if item.ordinal in sample:
                check()
                probes += 1
                if not target.probe(space, VectorPoint(point_id=key, payload=item, vector=vector)):
                    failures += 1
        if page.next_cursor is None:
            break
        if not page.points or (cursor is not None and page.next_cursor <= cursor):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "向量游标未前进")
        cursor = page.next_cursor
    check()
    return Reconciliation(
        generation_id=generation.generation_id,
        expected_count=total,
        actual_count=actual,
        matched_count=matches,
        missing_count=len(expected.keys() - seen),
        orphan_count=orphans,
        mismatch_count=len(invalid),
        duplicate_count=duplicates,
        source_pages=source_pages,
        target_pages=pages,
        samples_checked=probes,
        sample_failures=failures,
        elapsed_ms=int((monotonic() - start) * 1000),
    )
