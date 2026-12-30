"""M20 受控工具注册接口。

路由只提供登记、核验、绑定发布与撤销。没有 HTTP 执行入口，
所有调用必须由已有运行持有者提交给受审端口。
"""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from industrial_ai.capabilities.tools.contracts import (
    AddRevision,
    BindRelease,
    Change,
    CreateTool,
    RevisionInfo,
    Selected,
    Template,
    ToolInfo,
    ToolPage,
)
from industrial_ai.capabilities.tools.service import ToolRegistry
from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute


def tools_router(factory: Callable[[str, UUID], ToolRegistry]) -> APIRouter:
    """由应用在获得受信工厂后装配项目级注册接口。

    每次请求使用独立的经过认证的主体与跟踪标识。
    """
    router = APIRouter(
        prefix="/api/v1/tools",
        tags=["tools"],
        route_class=ProtectedRoute,
        responses=ProtectedRoute.error_responses(),
    )

    @router.get("")
    def list_tools(
        request: Request,
        auth: Credential,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> ToolPage:
        """返回可见定义，不公开执行器登记表。

        后续页通过上一页返回的排他游标获取。
        """
        return factory(auth.credentials, request.state.http_trace).list_tools(cursor, limit)

    @router.post("", status_code=201)
    def create(
        request: Request, auth: Credential, data: CreateTool, key: IdempotencyKey
    ) -> ToolInfo:
        """在当前项目登记工具键。

        创建不代表授予资源访问权。
        """
        return factory(auth.credentials, request.state.http_trace).create(data, key)

    @router.post("/{tool_id}/revisions", status_code=201)
    def revise(
        request: Request, auth: Credential, tool_id: UUID, data: AddRevision, key: IdempotencyKey
    ) -> RevisionInfo:
        """按当前定义版本追加受审操作协议。

        不接受动态处理函数、地址或任何凭据。
        """
        return factory(auth.credentials, request.state.http_trace).revise(tool_id, data, key)

    @router.post("/{tool_id}/validate")
    def validate(
        request: Request, auth: Credential, tool_id: UUID, data: Selected, _key: IdempotencyKey
    ) -> Template:
        """重新生成指定修订供审批的清单模板。

        纯读取操作不保存审批或历史执行结果。
        """
        return factory(auth.credentials, request.state.http_trace).validate(tool_id, data)

    @router.post("/{tool_id}/releases")
    def bind(
        request: Request, auth: Credential, tool_id: UUID, data: BindRelease, key: IdempotencyKey
    ) -> RevisionInfo:
        """关联已有批准且仍生效的工具发布。

        权限或审批无效时不改变绑定。
        """
        return factory(auth.credentials, request.state.http_trace).bind(tool_id, data, key)

    @router.post("/{tool_id}/revoke")
    def revoke(
        request: Request, auth: Credential, tool_id: UUID, data: Change, key: IdempotencyKey
    ) -> RevisionInfo:
        """撤销具体工具版本。

        不依赖已失效的连接器，撤销后不能重新启用同一修订。
        """
        return factory(auth.credentials, request.state.http_trace).revoke(tool_id, data, key)

    return router
