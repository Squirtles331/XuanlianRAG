"""将封存差异转换为有限、可回读的远端动作。

按已批准的原观察进行条件修复。投递结果未知时先查实际内容，
既不重新计费，也不覆盖在观察之后发生变化的向量。
"""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.indexing.contracts import EmbeddingSpace, IndexGeneration, VectorPoint
from industrial_ai.knowledge.indexing.inventory import equivalent, fingerprint, in_scope, originals
from industrial_ai.knowledge.indexing.qdrant import QdrantProjection
from industrial_ai.knowledge.indexing.repair_store import Difference, Scan
from industrial_ai.knowledge.indexing.service import Check


@dataclass(frozen=True, slots=True, repr=False)
class Changes:
    """经审批和独立回源后允许处理的一批点。

    期望结果为主库原始向量或缺席，删除只携带当前目标端已确认的快照。
    """

    writes: tuple[VectorPoint, ...]
    removals: tuple[VectorPoint, ...]
    desired: dict[UUID, VectorPoint | None]
    prior: dict[UUID, VectorPoint | None]


def prepare(
    conn: Connection,
    generation: IndexGeneration,
    space: EmbeddingSpace,
    scan: Scan,
    items: tuple[Difference, ...],
    observed: dict[UUID, VectorPoint],
) -> Changes:
    """再次读取完整的权威记录，逐点核对初扫依据和最新目标观察。

    只允许修复同一代际内已核准的漂移。未知新内容、孤儿重新有主、
    投递记录残留或墓碑范围改变均须中断本批并重新对账。
    """
    retired = scan.tombstone_id is not None
    keys = {item.point_id: item.chunk_id for item in items}
    source = originals(conn, generation, space, keys, retired)
    writes = []
    removals = []
    desired: dict[UUID, VectorPoint | None] = {}
    for item in items:
        key = item.point_id
        current = observed.get(key)
        if current is not None:
            in_scope(generation, space, current.payload)
            if current.payload.chunk_id != item.chunk_id:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "目标点归属已变化")
        if item.action in ("MISSING", "DRIFT"):
            expected = source.get(key)
            if retired or expected is None or fingerprint(space, expected) != item.source_hash:
                raise DomainError(ErrorCode.STALE_FENCE, "修复来源失效")
            desired[key] = expected
            if current is not None:
                # 未知回执重放先认定已经达到的正确状态。若目标不再等于原坏值，
                # 即便同一代际也不能把第三方变化当成批准过的漂移。
                if equivalent(space, expected, current):
                    continue
                if item.action != "DRIFT" or fingerprint(space, current) != item.observed_hash:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "向量内容与原修复依据冲突")
            writes.append(expected)
        elif item.action in ("REMOVE", "ORPHAN"):
            if item.action == "REMOVE" and (not retired or key not in source):
                raise DomainError(ErrorCode.STALE_FENCE, "缺少已撤销原版的处置依据")
            if item.action == "ORPHAN" and key in source:
                raise DomainError(ErrorCode.STALE_FENCE, "该点已有关联来源")
            desired[key] = None
            if current is not None:
                if fingerprint(space, current) != item.observed_hash:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "清理目标在等待期间发生变化")
                removals.append(current)
        else:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "未知修复动作")
    return Changes(
        tuple(writes),
        tuple(removals),
        desired,
        {point.point_id: observed.get(point.point_id) for point in writes},
    )


def apply_changes(
    target: QdrantProjection,
    generation_id: UUID,
    space: EmbeddingSpace,
    changes: Changes,
    check: Check,
) -> None:
    """只在有效串行权和工作租约内发送，并按稳定点号回读整批。

    修复不会创建模型请求。删除不存在的点不执行写操作，清理也不重建集合。
    远端超时、部分落库或读回不一致时，未记完成的意图供后续重新定位。
    """
    if changes.writes:
        check()
        target.ensure(space)
        # 建集合、超时重投和异步副本追赶之间可能出现先前不可见的值。
        # 只允许覆盖仍等于已批准观察值的点，不能根据写入成功的回执猜测旧值。
        latest = target.lookup(space, tuple(changes.prior))
        if any(latest.get(k) != p for k, p in changes.prior.items()):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "投递前目标内容已变化")
        check()
        target.upsert(space, changes.writes)
    if changes.removals:
        check()
        target.delete_points(space, generation_id, changes.removals, checkpoint=check)
    check()
    actual = target.lookup(space, tuple(changes.desired)) if target.exists(space) else {}
    for key, expected in changes.desired.items():
        observed = actual.get(key)
        if expected is None:
            correct = observed is None
        else:
            correct = observed is not None and equivalent(space, expected, observed)
        if not correct:
            raise DomainError(ErrorCode.EFFECT_UNKNOWN, "修复结果尚未确认")
    check()
