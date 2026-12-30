"""为可恢复对账生成逐点来源凭据和目标观察。

来源使用不可变切片和已确认向量。目标只提供待核查的观察值，不能决定访问域、
代际或删除范围。每一页只在内存中保留受维度限制的一批向量。
"""

from hashlib import sha256
from uuid import UUID

from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.indexing.contracts import (
    EmbeddingSpace,
    IndexGeneration,
    IndexOrigin,
    PointPayload,
    VectorPoint,
)
from industrial_ai.knowledge.indexing.reconcile import (
    decode_vector,
    encode_vector,
    payload,
    same_vector,
)


def fingerprint(space: EmbeddingSpace, point: VectorPoint) -> str:
    """固定目标端实际回读的载荷和单精度分量，供延迟动作核对。

    余弦回读是单位向量，此摘要只比较两次同侧观察。跨侧比对仍按度量计算。
    """
    return sha256(
        point.payload.model_dump_json().encode() + encode_vector(space, point.vector)
    ).hexdigest()


def in_scope(generation: IndexGeneration, space: EmbeddingSpace, item: PointPayload) -> None:
    """拒绝把异域或跨代的点当成当前授权下的可清理孤儿。

    检索过滤条件不是授权凭据。即使点落在正确集合，也要核对原版和安全域。
    """
    if (
        item.generation_id != generation.generation_id
        or item.space_id != generation.space_id
        or item.security_domain != space.security_domain
        or any(getattr(item, k) != getattr(generation, k) for k in IndexOrigin.model_fields)
    ):
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "对账点超出授权范围")


def _load(
    conn: Connection,
    generation: IndexGeneration,
    space: EmbeddingSpace,
    *,
    retired: bool,
    after: int = 0,
    chunks: tuple[UUID, ...] | None = None,
) -> list[tuple[PointPayload, VectorPoint | None]]:
    """读取一页稳定来源或按精确子片编号独立回源。

    删除也要从真实切片出发，但允许构建中已被撤销的原版没有向量回执。
    正常修复不允许从目标数据重建主库或重新发起模型调用。
    """
    # 查询的两个固定分支只使用主库参数绑定。按目标给出的编号回源时
    # 不可受源侧游标影响，否则会误把较早页或较晚页的合法子片视为孤儿。
    selection = (
        "c.ordinal>:after ORDER BY c.ordinal LIMIT :size"
        if chunks is None
        else "c.chunk_id=ANY(:chunks) ORDER BY c.ordinal"
    )
    # 撤销后只取定位所需的摘要和编号，不再读取原文、词法或向量字段。
    query = (
        """
        SELECT c.chunk_id,c.parent_id,c.ordinal,c.content_hash FROM chunk c
        WHERE c.chunk_set_id=:chunk_set AND c.kind='child' AND
    """
        if retired
        else """
        SELECT c.chunk_id,c.parent_id,c.ordinal,c.content_hash,p.point_id,p.input_hash,
               p.vector,p.vector_hash,
               (p.state='DELIVERED' AND p.content_hash=c.content_hash
                AND p.parent_id=c.parent_id AND p.ordinal=c.ordinal
                AND p.lexemes=to_tsvector('simple'::regconfig,c.body)) AS valid
        FROM chunk c LEFT JOIN projection_delivery p
          ON p.generation_id=:generation AND p.chunk_set_id=c.chunk_set_id
          AND p.chunk_id=c.chunk_id
        WHERE c.chunk_set_id=:chunk_set AND c.kind='child' AND
    """
    )
    rows = conn.execute(
        text(query + selection),
        dict(
            generation=generation.generation_id,
            chunk_set=generation.chunk_set_id,
            after=after,
            size=min(128, 1048576 // space.dimensions),
            chunks=list(chunks or ()),
        ),
    )
    result: list[tuple[PointPayload, VectorPoint | None]] = []
    for row in rows:
        item = payload(
            generation, space, row.chunk_id, row.parent_id, row.ordinal, row.content_hash
        )
        if retired:
            result.append((item, None))
            continue
        if not row.valid or row.point_id != item.point_id or row.input_hash != item.input_hash:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "主库来源或词法回执不完整")
        point = VectorPoint(
            point_id=item.point_id,
            payload=item,
            vector=decode_vector(space, row.vector, row.vector_hash),
        )
        result.append((item, point))
    return result


def source_page(
    conn: Connection,
    generation: IndexGeneration,
    space: EmbeddingSpace,
    scan: UUID,
    cycle: int,
    after: int,
    retired: bool,
) -> int:
    """先登记整页预期编号，完整枚举后才允许进行目标侧扫描。

    在同一个短事务推进游标。中断后页数据与游标一起回滚，不需要猜测重放边界。
    """
    entries = []
    for item, point in _load(conn, generation, space, retired=retired, after=after):
        if item.ordinal != after + 1 or item.ordinal > generation.expected_count:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "索引来源超过高水位或存在空洞")
        after = item.ordinal
        entries.append(
            dict(
                scan=scan,
                cycle=cycle,
                point=item.point_id,
                chunk=item.chunk_id,
                ordinal=after,
                digest=fingerprint(space, point) if point is not None else None,
                action="ABSENT" if retired else "MISSING",
            )
        )
    if not entries:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "源端实际数量低于登记分母")
    conn.execute(
        text("""
        INSERT INTO reconcile_item(scan_id,cycle,point_id,chunk_id,ordinal,source_hash,action)
        VALUES(:scan,:cycle,:point,:chunk,:ordinal,:digest,:action)
    """),
        entries,
    )
    return after


def originals(
    conn: Connection,
    generation: IndexGeneration,
    space: EmbeddingSpace,
    keys: dict[UUID, UUID],
    retired: bool,
) -> dict[UUID, VectorPoint | None]:
    """按点号反查原子片，缺席时再查全部相关投递，不仅查已交付记录。

    只要任一主库引用仍然存在就不能把该点当成无主对象。真正的孤儿在
    扫描时和执行时分别调用本方法，两次之间还须满足延迟或有效墓碑条件。
    """
    source = {
        item.point_id: point
        for item, point in _load(
            conn, generation, space, retired=retired, chunks=tuple(keys.values())
        )
    }
    unknown = keys.keys() - source.keys()
    if not source.keys() <= keys.keys() or (
        unknown
        and conn.scalar(
            text("""
        SELECT EXISTS(
          SELECT 1 FROM projection_delivery WHERE point_id=ANY(:points)
             OR (generation_id=:generation AND chunk_id=ANY(:chunks))
        )
    """),
            dict(
                generation=generation.generation_id,
                points=list(unknown),
                chunks=[keys[k] for k in unknown],
            ),
        )
    ):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "目标点仍有其他主库引用")
    return source


def equivalent(space: EmbeddingSpace, expected: VectorPoint, actual: VectorPoint) -> bool:
    """核对同一位置的作用域、输入摘要和向量分量。

    容忍远端对余弦分量的正常归一化，不能仅按维数或相似度认定已修复。
    """
    return expected.payload == actual.payload and same_vector(space, expected.vector, actual.vector)


def observe(
    conn: Connection,
    generation: IndexGeneration,
    space: EmbeddingSpace,
    scan: UUID,
    cycle: int,
    points: tuple[VectorPoint, ...],
    probes: dict[UUID, bool],
    retired: bool,
) -> None:
    """以完整源端清单为基础登记目标页，重复和未知范围均中止整页。

    禁止用两个不同排序的页面直接作差。临时缺席的源点须等最后一页
    提交后才能确认为缺失，登记孤儿也不会立即发出删除。
    """
    if not points:
        return
    for point in points:
        in_scope(generation, space, point.payload)
    keys = {p.point_id: p.payload.chunk_id for p in points}
    if len(keys) != len(points):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "目标页包含重复点")
    source = originals(conn, generation, space, keys, retired)
    entries = {
        row.point_id: row
        for row in conn.execute(
            text("""
        SELECT point_id,chunk_id,source_hash,observed_hash FROM reconcile_item
        WHERE scan_id=:scan AND cycle=:cycle AND point_id=ANY(:keys)
    """),
            dict(scan=scan, cycle=cycle, keys=list(keys)),
        )
    }
    if entries.keys() != source.keys() or any(
        r.observed_hash is not None for r in entries.values()
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "目标重复或扫描期间来源变化")
    orphans = []
    updates = []
    for p in points:
        key = p.point_id
        args = dict(
            scan=scan,
            cycle=cycle,
            point=key,
            chunk=p.payload.chunk_id,
            digest=fingerprint(space, p),
        )
        if key not in source:
            orphans.append(args)
            continue
        expected = source[key]
        if entries[key].chunk_id != p.payload.chunk_id:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "目标点归属发生变化")
        action = "REMOVE"
        if not retired:
            if expected is None or fingerprint(space, expected) != entries[key].source_hash:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "来源向量在扫描中变化")
            action = "MATCH" if equivalent(space, expected, p) else "DRIFT"
        updates.append(
            dict(**args, action=action, sampled=key in probes, failed=probes.get(key) is False)
        )
    if updates:
        conn.execute(
            text("""
            UPDATE reconcile_item SET observed_hash=:digest,action=:action,
              sampled=:sampled,failed=:failed WHERE scan_id=:scan AND cycle=:cycle
              AND point_id=:point AND chunk_id=:chunk AND observed_hash IS NULL
        """),
            updates,
        )
    if orphans:
        conn.execute(
            text("""
            INSERT INTO reconcile_item(scan_id,cycle,point_id,chunk_id,observed_hash,action)
            VALUES(:scan,:cycle,:point,:chunk,:digest,'ORPHAN')
        """),
            orphans,
        )
