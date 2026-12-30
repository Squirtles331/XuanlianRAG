"""模块内目录快照游标，不改变已冻结 DTO 或公共 HTTP 契约。

约束：游标绑定主体、完整范围和查询，快照变化时拒绝继续旧分页。
边界：游标不是权限凭据；调用方必须每页重新读取权威状态并鉴权。
"""

import hashlib
from dataclasses import dataclass
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import Context


@dataclass(frozen=True)
class CatalogCursor:
    """保存内部查询边界和快照标识。

    约束：不包含正文或未授权数量，不能跨主体或范围复用。
    边界：生产序列化格式尚未冻结，不作为外部 DTO 发布。
    """

    tenant_id: UUID
    actor_id: UUID
    project_id: UUID | None
    agent_id: UUID | None
    scope_id: UUID
    query: str
    snapshot: str
    after: UUID


@dataclass(frozen=True)
class CatalogPage[T]:
    """携带当前已授权结果和后续内部游标。

    约束：不返回全库数量；没有后页时游标为 None。
    边界：结果只在当前请求鉴权时刻有效，后页必须再次核验。
    """

    items: tuple[T, ...]
    next_cursor: CatalogCursor | None


def paginate[T](
    items: tuple[T, ...],
    identities: tuple[UUID, ...],
    signatures: tuple[str, ...],
    context: Context,
    scope_id: UUID,
    query: str,
    cursor: CatalogCursor | None,
    limit: int,
) -> CatalogPage[T]:
    """对当前授权快照应用稳定游标。

    约束：只接受 1..200 的实际整数；查询/主体/范围及版本摘要均须一致。
    边界：变化返回 VERSION_CONFLICT，调用方重新开始，不静默遗漏或重复版本。
    """
    if type(limit) is not int or not 1 <= limit <= 200:
        raise DomainError(ErrorCode.DOC_LIMIT, "目录页大小超限")
    identity = (
        context.tenant_id,
        context.actor_id,
        context.project_id,
        context.agent_id,
        scope_id,
        query,
    )
    snapshot = hashlib.sha256(repr(signatures).encode()).hexdigest()
    start = 0
    if cursor is not None:
        bound = (
            cursor.tenant_id,
            cursor.actor_id,
            cursor.project_id,
            cursor.agent_id,
            cursor.scope_id,
            cursor.query,
        )
        if bound != identity:
            raise DomainError(ErrorCode.ACL_DENIED, "目录游标范围不匹配")
        if cursor.snapshot != snapshot or cursor.after not in identities:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "目录快照已变化，请重新分页")
        start = identities.index(cursor.after) + 1
    end = min(start + limit, len(items))
    next_cursor = None
    if end < len(items):
        next_cursor = CatalogCursor(*identity, snapshot, identities[end - 1])
    return CatalogPage(items[start:end], next_cursor)
