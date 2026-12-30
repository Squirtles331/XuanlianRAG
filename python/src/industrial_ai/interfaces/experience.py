"""上游纠错候选 REST 合同与 M09 事件订阅组合入口。

认证均使用受保护的凭据头，反馈事件和任务状态不在此重复发布。
"""

from collections.abc import Callable
from typing import TYPE_CHECKING
from uuid import UUID

from fastapi import APIRouter, Request

from industrial_ai.industry.assets.experience import Decide, Evaluate, Experiences, Propose, Receipt
from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute
from industrial_ai.interfaces.run_events import event_router

if TYPE_CHECKING:
    from industrial_ai.runtime.task_engine.service import TaskService


def experience_router(factory: Callable[[str, UUID], Experiences]) -> APIRouter:
    """装配纠错候选资源操作，复用平台的统一错误和认证策略。

    外部调用者不能更改评价、审批、脱敏结论或传入原文。
    """
    router = APIRouter(
        prefix="/api/v1/experience-candidates",
        tags=["experience"],
        route_class=ProtectedRoute,
        responses=ProtectedRoute.error_responses(),
    )

    @router.post("", status_code=201)
    def propose(request: Request, auth: Credential, data: Propose, key: IdempotencyKey) -> Receipt:
        """引用已授权的反馈发起纠错候选。

        不能直接提交可发布的业务内容。
        """
        return factory(auth.credentials, request.state.http_trace).apply(None, data, key)

    @router.get("/{candidate_id}")
    def read(request: Request, auth: Credential, candidate_id: UUID) -> Receipt:
        """读取当前状态及签核所需的候选摘要。

        原始材料需经所属服务独立鉴权查询。
        """
        return factory(auth.credentials, request.state.http_trace).get(candidate_id)

    @router.post("/{candidate_id}/evaluations")
    def evaluate(
        request: Request, auth: Credential, candidate_id: UUID, data: Evaluate, key: IdempotencyKey
    ) -> Receipt:
        """记录当前候选的 M26 评价引用。

        缺少授权或证据时保留候选原状态。
        """
        return factory(auth.credentials, request.state.http_trace).apply(candidate_id, data, key)

    @router.post("/{candidate_id}/decisions")
    def decide(
        request: Request, auth: Credential, candidate_id: UUID, data: Decide, key: IdempotencyKey
    ) -> Receipt:
        """核验独立签核并申请登记经验资产。

        决定不替代发布治理。
        """
        return factory(auth.credentials, request.state.http_trace).apply(candidate_id, data, key)

    return router


def upstream_router(
    factory: Callable[[str, UUID], Experiences], tasks: Callable[[str, UUID], "TaskService"]
) -> APIRouter:
    """为尚未挂载事件订阅的上游入口提供合并路由。

    已有 M09 入口的服务只需注册 experience_router，避免重复公开同一路径。
    """
    router = APIRouter()
    router.include_router(experience_router(factory))
    router.include_router(event_router(tasks))
    return router
