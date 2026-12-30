"""M09 任务查询与运行控制的 HTTP 合同。

入口只展示任务服务的结果。暂停、恢复、取消和重试均由 M09 判定，
未公开创建任务、提交步骤或指定运行状态的入口。
"""

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any, ClassVar
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from industrial_ai.interfaces.http import (
    DEFAULT_MESSAGES,
    ApiProblem,
    Credential,
    IdempotencyKey,
    ProtectedRoute,
)
from industrial_ai.runtime.task_engine.contracts import ControlRun, RunStatus, StepStatus

if TYPE_CHECKING:
    from industrial_ai.runtime.task_engine.service import TaskService

_PageSize = Annotated[int, Query(ge=1, le=100)]


class RunDetail(BaseModel):
    """一次运行的状态和关联标识。

    运行追踪号用于定位执行过程，请求响应头中的追踪号用于定位本次访问。
    """

    task_id: UUID
    run_id: UUID
    root_run_id: UUID
    parent_run_id: UUID | None = Field(description="根运行无上级")
    release_id: UUID = Field(description="当前运行固定的智能体发布版本")
    status: RunStatus
    row_version: int = Field(ge=1, description="控制命令 expected_revision 使用的运行版本")
    trace_id: UUID
    deadline: AwareDatetime
    terminal_at: AwareDatetime | None
    error_code: str | None
    retry_of: UUID | None = Field(description="发起本次重试的旧运行标识")


class RunPage(BaseModel):
    """经权限过滤的任务或子运行列表。

    分页游标仅用于后续查询，不能代替每次访问的权限验证。
    """

    items: list[RunDetail]
    next_cursor: UUID | None = Field(description="下一页游标，末页为 null")


class StepDetail(BaseModel):
    """一次逻辑步骤的当前状态。

    只返回尝试和回执的计数，不公开执行负载或回执原文。
    """

    step_id: UUID
    node_id: str
    occurrence: int = Field(ge=1, description="同一节点在此运行中的出现序号")
    status: StepStatus
    attempts: int = Field(ge=0)
    receipts: int = Field(ge=0)
    input_ref: UUID | None = Field(description="已复核权限的输入引用")
    output_ref: UUID | None = Field(description="已复核权限的输出引用")


class StepPage(BaseModel):
    """可见的逻辑步骤列表。

    分页按步骤进行，同一逻辑步骤的多次尝试合并统计。
    """

    items: list[StepDetail]
    next_cursor: UUID | None = Field(description="下一页游标，末页为 null")


class RetryReceipt(BaseModel):
    """异步重试的受理回执。

    新运行使用独立标识，旧运行保持终态，受理成功不能证明新运行已经完成。
    """

    task_id: UUID
    run_id: UUID
    status_url: str = Field(description="新运行的状态查询地址")
    events_url: str = Field(description="新运行的事件订阅地址")


class TaskProblem(ApiProblem):
    """任务接口的统一错误文档。

    身份凭据、任务内容及异常参数不会出现在错误响应中。
    """

    model_config = ConfigDict(title="TaskProblem")


class _TaskRoute(ProtectedRoute):
    """使用与智能体注册表相同的受保护路由。

    仅将文档、日志与错误提示调整为任务语境。
    """

    logger = logging.getLogger(__name__)
    label = "task"
    problem_type = TaskProblem
    messages: ClassVar[dict[int, str]] = {
        **DEFAULT_MESSAGES,
        422: "任务请求字段无效",
        503: "任务服务暂不可用",
    }


def task_router(factory: Callable[[str, UUID], "TaskService"]) -> APIRouter:
    """注册八个任务查询和控制入口。

    所有操作都从服务器注入的工厂取得本次请求的可信主体和服务。
    """
    router = APIRouter(
        prefix="/api/v1",
        tags=["tasks"],
        route_class=_TaskRoute,
        responses=_TaskRoute.error_responses(),
    )

    @router.get("/tasks", response_model=None, responses={200: {"model": RunPage}})
    def list_tasks(
        request: Request, auth: Credential, cursor: UUID | None = None, limit: _PageSize = 20
    ) -> dict[str, Any]:
        """列出当前主体可见的任务。

        按服务端游标分页，不能指定其他主体。
        """
        return factory(auth.credentials, request.state.http_trace).list_tasks(cursor, limit)

    @router.get("/runs/{run_id}", response_model=None, responses={200: {"model": RunDetail}})
    def get_run(request: Request, auth: Credential, run_id: UUID) -> dict[str, Any]:
        """读取一次运行的当前状态与版本。

        版本供后续控制命令做并发检查。
        """
        return factory(auth.credentials, request.state.http_trace).get_run(run_id)

    @router.get("/runs/{run_id}/steps", response_model=None, responses={200: {"model": StepPage}})
    def list_steps(
        request: Request,
        auth: Credential,
        run_id: UUID,
        cursor: UUID | None = None,
        limit: _PageSize = 20,
    ) -> dict[str, Any]:
        """读取指定运行下的逻辑步骤。

        只展示状态和计数，不返回执行输入。
        """
        return factory(auth.credentials, request.state.http_trace).list_steps(run_id, cursor, limit)

    @router.get("/runs/{run_id}/children", response_model=None, responses={200: {"model": RunPage}})
    def list_children(
        request: Request,
        auth: Credential,
        run_id: UUID,
        cursor: UUID | None = None,
        limit: _PageSize = 20,
    ) -> dict[str, Any]:
        """分页读取当前主体可见的子运行。

        返回子运行的独立状态与并发版本。
        """
        return factory(auth.credentials, request.state.http_trace).list_children(
            run_id, cursor, limit
        )

    @router.post("/runs/{run_id}/pause", response_model=None, responses={200: {"model": RunDetail}})
    def pause(
        request: Request, auth: Credential, run_id: UUID, data: ControlRun, key: IdempotencyKey
    ) -> dict[str, Any]:
        """按预期版本请求暂停。

        以任务引擎返回的最新状态判断暂停进度。
        """
        return factory(auth.credentials, request.state.http_trace).control(
            run_id, "pause", data, key
        )

    @router.post(
        "/runs/{run_id}/resume", response_model=None, responses={200: {"model": RunDetail}}
    )
    def resume(
        request: Request, auth: Credential, run_id: UUID, data: ControlRun, key: IdempotencyKey
    ) -> dict[str, Any]:
        """按预期版本恢复运行。

        恢复前由任务服务复核权限和当前状态。
        """
        return factory(auth.credentials, request.state.http_trace).control(
            run_id, "resume", data, key
        )

    @router.post(
        "/runs/{run_id}/cancel", response_model=None, responses={200: {"model": RunDetail}}
    )
    def cancel(
        request: Request, auth: Credential, run_id: UUID, data: ControlRun, key: IdempotencyKey
    ) -> dict[str, Any]:
        """按预期版本请求取消运行。

        取消进度以任务服务记录的状态为准。
        """
        return factory(auth.credentials, request.state.http_trace).control(
            run_id, "cancel", data, key
        )

    @router.post(
        "/runs/{run_id}/retry",
        status_code=202,
        response_model=None,
        responses={202: {"model": RetryReceipt}},
    )
    def retry(
        request: Request, auth: Credential, run_id: UUID, data: ControlRun, key: IdempotencyKey
    ) -> dict[str, Any]:
        """为允许重试的旧运行提交重试命令。

        受理后返回新运行的查询地址，重复提交使用同一幂等键。
        """
        return factory(auth.credentials, request.state.http_trace).control(
            run_id, "retry", data, key
        )

    return router
