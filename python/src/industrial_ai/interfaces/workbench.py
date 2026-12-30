"""工作台、提要与问答反馈的受保护路由。

问答历史、引用及流式事件继续复用原有入口。
"""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from industrial_ai.interfaces.agent_runs import RunReceipt
from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute
from industrial_ai.runtime.agent_runtime.workbench import (
    Dashboard,
    Feedback,
    FeedbackId,
    FeedbackPage,
    FeedbackRecord,
    Workbench,
)
from industrial_ai.runtime.task_engine.contracts import CreateTask


def workbench_router(
    factory: Callable[[str, UUID], Workbench],
    *,
    summaries: bool = True,
    feedback_enabled: bool = True,
) -> APIRouter:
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

    def summarize(
        request: Request, auth: Credential, session_id: UUID, data: CreateTask, key: IdempotencyKey
    ) -> RunReceipt:
        """提交资料提要。

        返回原任务系统产生的受理回执。
        """
        return RunReceipt.model_validate(
            factory(auth.credentials, request.state.http_trace).summarize(session_id, data, key)
        )

    if summaries:
        router.add_api_route(
            "/sessions/{session_id}/summaries", summarize, methods=["POST"], status_code=202
        )
    if not feedback_enabled:
        return router

    @router.post("/feedback", status_code=201)
    def feedback(
        request: Request, auth: Credential, data: Feedback, key: IdempotencyKey
    ) -> FeedbackId:
        """记录对已提交答案的评分或纠错引用。

        不将纠错建议写入事实或知识。
        """
        return factory(auth.credentials, request.state.http_trace).feedback(data, key)

    @router.get("/feedback")
    def list_feedback(
        request: Request,
        auth: Credential,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
        cursor: UUID | None = None,
        run_id: UUID | None = None,
        result_id: UUID | None = None,
        corrections_only: bool = False,
    ) -> FeedbackPage:
        """查询当前项目内本人的反馈，按最近提交时间分页。

        将响应的 next_cursor 传入下一页。纠错筛选只表示存在可复核的引用，
        转为经验候选仍由经验入口另行核验授权与脱敏依据。
        """
        return factory(auth.credentials, request.state.http_trace).list_feedback(
            cursor=cursor,
            limit=limit,
            run_id=run_id,
            result_id=result_id,
            corrections_only=corrections_only,
        )

    @router.get("/feedback/{feedback_id}")
    def get_feedback(request: Request, auth: Credential, feedback_id: UUID) -> FeedbackRecord:
        """回读本人反馈及提交时的回答版本。

        关联回答或纠错对象不可见时不返回历史引用。
        """
        return factory(auth.credentials, request.state.http_trace).get_feedback(feedback_id)

    return router
