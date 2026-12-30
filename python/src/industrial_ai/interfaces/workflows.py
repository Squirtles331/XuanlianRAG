"""M07 受保护的工作流定义和节点目录接口。

客户端不能注册处理器、声称审批或从这些路径启动运行。
"""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute
from industrial_ai.runtime.workflow_definition.catalog import NodeTypeSpec
from industrial_ai.runtime.workflow_definition.contracts import (
    CreateWorkflow,
    NewRevision,
    OpenWorkflow,
    RevisionPage,
    RevisionRef,
    StoredRevision,
    WorkflowInfo,
    WorkflowPage,
)
from industrial_ai.runtime.workflow_definition.service import WorkflowRegistry


def workflows_router(factory: Callable[[str, UUID], WorkflowRegistry]) -> APIRouter:
    """绑定经过本次认证的定义服务。

    复用平台受保护路由对重复字段、错误回显和身份头的检查。
    """
    router = APIRouter(
        prefix="/api/v1",
        tags=["workflows"],
        route_class=ProtectedRoute,
        responses=ProtectedRoute.error_responses(),
    )

    @router.get("/node-types")
    def node_types(request: Request, auth: Credential) -> tuple[NodeTypeSpec, ...]:
        """读取当前部署的节点协议及启用情况。

        无法获取服务端执行对象和凭据。
        """
        return factory(auth.credentials, request.state.http_trace).types()

    @router.get("/workflows")
    def workflows(
        request: Request,
        auth: Credential,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> WorkflowPage:
        """分页读取有权访问的工作流定义。

        下一页使用已返回的排他游标。
        """
        return factory(auth.credentials, request.state.http_trace).list_workflows(cursor, limit)

    @router.post("/workflows", status_code=201)
    def create(
        request: Request, auth: Credential, data: CreateWorkflow, key: IdempotencyKey
    ) -> WorkflowInfo:
        """登记定义并返回可用于配置对象权限的标识。

        不产生审批或运行副作用。
        """
        return factory(auth.credentials, request.state.http_trace).create(data, key)

    @router.get("/workflows/{workflow_id}")
    def open_workflow(request: Request, auth: Credential, workflow_id: UUID) -> OpenWorkflow:
        """重新打开定义与最后保存的草稿，包括节点布局。

        保存新版本时使用同次返回的定义行版本。
        """
        return factory(auth.credentials, request.state.http_trace).open_workflow(workflow_id)

    @router.get("/workflows/{workflow_id}/revisions")
    def revision_history(
        request: Request,
        auth: Credential,
        workflow_id: UUID,
        cursor: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> RevisionPage:
        """从新到旧浏览修订摘要。

        用返回的修订标识读取原始画布、校验、编译或生成调试计划。
        """
        return factory(auth.credentials, request.state.http_trace).list_revisions(
            workflow_id, cursor, limit
        )

    @router.post("/workflows/{workflow_id}/revisions", status_code=201)
    def revise(
        request: Request,
        auth: Credential,
        workflow_id: UUID,
        data: NewRevision,
        key: IdempotencyKey,
    ) -> RevisionRef:
        """追加工作流修订。

        画布坐标必须位于单独的布局对象中，不进入业务节点。
        """
        return factory(auth.credentials, request.state.http_trace).revise(workflow_id, data, key)

    @router.get("/workflows/{workflow_id}/revisions/{revision_id}")
    def revision(
        request: Request, auth: Credential, workflow_id: UUID, revision_id: UUID
    ) -> StoredRevision:
        """按标识读取指定工作流的确切修订。

        没有读取权限时不暴露定义和修订是否存在。
        """
        return factory(auth.credentials, request.state.http_trace).get(workflow_id, revision_id)

    return router
