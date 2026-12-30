"""工作台、提要与问答反馈的受保护路由。

问答历史、引用及流式事件继续复用原有入口。
"""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from industrial_ai.interfaces.agent_runs import RunReceipt
from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute
from industrial_ai.runtime.agent_runtime.workbench import Dashboard, Feedback, FeedbackId, Workbench
from industrial_ai.runtime.task_engine.contracts import CreateTask


def workbench_router(factory: Callable[[str, UUID], Workbench]) -> APIRouter:
    """按请求构造有明确主体和项目的工作台。

    不提供配置推理策略或发布版本的 HTTP 入口。
    """
    router = APIRouter(
        prefix="/api/v1",
        tags=["workbench"],
        route_class=ProtectedRoute,
        responses=ProtectedRoute.error_responses(),
    )

    @router.get("/workbench")
    def view(
        request: Request, auth: Credential, limit: Annotated[int, Query(ge=1, le=50)] = 20
    ) -> Dashboard:
        """获取可进入的发布与最近活动引用。

        不暴露其他用户的活动统计。
        """
        return factory(auth.credentials, request.state.http_trace).view(limit)

    @router.post("/sessions/{session_id}/summaries", status_code=202)
    def summarize(
        request: Request, auth: Credential, session_id: UUID, data: CreateTask, key: IdempotencyKey
    ) -> RunReceipt:
        """提交资料提要。

        返回原任务系统产生的受理回执。
        """
        return RunReceipt.model_validate(
            factory(auth.credentials, request.state.http_trace).summarize(session_id, data, key)
        )

    @router.post("/feedback", status_code=201)
    def feedback(
        request: Request, auth: Credential, data: Feedback, key: IdempotencyKey
    ) -> FeedbackId:
        """记录对已提交答案的评分或纠错引用。

        不将纠错建议写入事实或知识。
        """
        return factory(auth.credentials, request.state.http_trace).feedback(data, key)

    return router
