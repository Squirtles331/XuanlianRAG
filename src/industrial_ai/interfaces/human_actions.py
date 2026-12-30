"""运行级人工待办查询与决定入口。

这里不公开发起、代签、正式审查或发布接口。身份、项目与追踪号均由服务器提供。
"""

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import AwareDatetime, BaseModel, Field

from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute
from industrial_ai.runtime.task_engine.human import HumanActions, HumanDecision

if TYPE_CHECKING:
    from industrial_ai.runtime.task_engine.service import TaskService


class PendingAction(BaseModel):
    """当前主体获准处理的待办。

    仅提供受控引用、版本和有效期，一次性凭证由可信内部渠道单独交付。
    """

    action_id: UUID
    run_id: UUID
    subject_type: Literal["runtime"]
    subject_ref: UUID
    subject_version: int = Field(ge=1)
    subject_digest: str
    required_role: str
    allowed_actions: list[Literal["approve", "reject"]]
    expires_at: AwareDatetime
    state: Literal["pending"]


class PendingPage(BaseModel):
    """通过当前权限检查的待办页。

    游标只引用本页实际可见的最后一个待办，不暴露其他待办数量。
    """

    items: list[PendingAction]
    next_cursor: UUID | None


class HumanReceipt(BaseModel):
    """运行决定的幂等回执。

    同意只允许任务重新排队。回执不代表任务成功、正式审核通过或成果发布。
    """

    action_id: UUID
    run_id: UUID
    state: Literal["decided"]
    decision: Literal["approve", "reject"]
    subject_version: int = Field(ge=1)
    decided_at: AwareDatetime
    status: Literal["queued", "failed"]


class _HumanRoute(ProtectedRoute):
    """沿用统一的凭据、歧义字段、错误和缓存控制。

    访问日志仅保留路由名、固定状态码与追踪号。
    """

    logger = logging.getLogger(__name__)
    label = "human"


def human_router(factory: Callable[[str, UUID], "TaskService"]) -> APIRouter:
    """装配受保护的待办路由。

    凭据仅交给本次请求的身份工厂，不从查询参数或正文读取主体。
    """
    router = APIRouter(
        prefix="/api/v1/human-actions",
        tags=["human-actions"],
        route_class=_HumanRoute,
        responses=_HumanRoute.error_responses(),
    )

    @router.get("", response_model=PendingPage)
    def pending(
        request: Request,
        auth: Credential,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> dict[str, Any]:
        """列出当前主体可处理且未过期的运行待办。

        只读查询不发放、刷新或消耗一次性凭证。
        """
        return HumanActions(factory(auth.credentials, request.state.http_trace)).list_pending(
            cursor, limit
        )

    @router.post("/{action_id}/decisions", response_model=HumanReceipt)
    def decide(
        request: Request,
        auth: Credential,
        action_id: UUID,
        data: HumanDecision,
        key: IdempotencyKey,
    ) -> dict[str, Any]:
        """提交指定运行待办的人工决定。

        必须携带所见对象版本、摘要、一次性凭证及本次命令的幂等键。
        """
        return HumanActions(factory(auth.credentials, request.state.http_trace)).decide(
            action_id, data, key
        )

    return router
