"""通过已授权的事实引用固定快照。

客户端不得上传最终摘要或伪造审批人。
"""

from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Request

from industrial_ai.engines.fact.snapshots import Freeze, Frozen, SnapshotService, SnapshotView
from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute


def snapshot_router(factory: Callable[[str, UUID], SnapshotService]) -> APIRouter:
    """给组合根返回独立路由。

    每次请求重新鉴权和核对幂等键。
    """
    router = APIRouter(
        prefix="/api/v1",
        tags=["facts"],
        route_class=ProtectedRoute,
        responses=ProtectedRoute.error_responses(),
    )

    @router.post("/fact-snapshots", status_code=201)
    def freeze(request: Request, auth: Credential, key: IdempotencyKey, data: Freeze) -> Frozen:
        """固定已签核事实和证据版本。

        返回编号及摘要供后续复核。
        """
        return factory(auth.credentials, request.state.http_trace).freeze(data, key)

    @router.get("/fact-snapshots/{snapshot_id}")
    def inspect(snapshot_id: UUID, request: Request, auth: Credential) -> SnapshotView:
        """查看材料引用的当前有效事实快照。

        只返回当前可读的事实和来源，不向请求方返回内部签核。
        """
        return factory(auth.credentials, request.state.http_trace).inspect(snapshot_id)

    return router
