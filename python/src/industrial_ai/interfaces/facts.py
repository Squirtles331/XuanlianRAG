"""M22 事实审查入口，提取仅保留在受控工作进程。

不接受客户端自报的审核人、可信范围或确认状态。
"""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from industrial_ai.engines.fact.contracts import CandidateView, ConflictSet, FactDecision, Receipt
from industrial_ai.engines.fact.service import FactService
from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute


def fact_router(factory: Callable[[str, UUID], FactService]) -> APIRouter:
    """装配请求级真实认证服务。

    列表按候选编号向后翻页，决定要求版本条件和幂等键。
    """
    router = APIRouter(
        prefix="/api/v1",
        tags=["facts"],
        route_class=ProtectedRoute,
        responses=ProtectedRoute.error_responses(),
    )

    @router.get("/fact-candidates")
    def candidates(
        request: Request,
        auth: Credential,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> tuple[CandidateView, ...]:
        """返回受权候选及当前确认记录。

        每页最后一条候选编号可作为下页游标。
        """
        return factory(auth.credentials, request.state.http_trace).candidates(
            cursor=cursor, limit=limit
        )

    @router.get("/fact-conflicts")
    def conflicts(
        request: Request,
        auth: Credential,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> tuple[ConflictSet, ...]:
        """读取当前项目尚未解决的冲突边。

        不重复返回来源原文和业务值。
        """
        entries = factory(auth.credentials, request.state.http_trace).candidates(
            cursor=cursor, limit=limit, conflicts=True
        )
        return tuple(
            ConflictSet.model_validate({k: getattr(item, k) for k in ConflictSet.model_fields})
            for item in entries
        )

    @router.post("/fact-candidates/{candidate_id}/decisions")
    def decide(
        request: Request,
        auth: Credential,
        key: IdempotencyKey,
        candidate_id: UUID,
        data: FactDecision,
    ) -> Receipt:
        """按用户审查时的并发序号提交已授权的决定。

        冲突集变化时拒绝旧决定。
        """
        return factory(auth.credentials, request.state.http_trace).decide(candidate_id, data, key)

    return router
