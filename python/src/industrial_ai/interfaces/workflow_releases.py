"""校验和编译指定修订，向 M04 已发布清单绑定工作流。

调试端点只生成计划，执行由 M09 独立授权。
"""

from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Request

from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute
from industrial_ai.runtime.workflow_definition.release import (
    Artifact,
    Bound,
    Compilation,
    DebugPlan,
    DebugRequest,
    Receipt,
    Selection,
    Validation,
    WorkflowPublisher,
)


def workflow_releases_router(
    factory: Callable[[str, UUID], WorkflowPublisher], *, design_only: bool = False
) -> APIRouter:
    """为已授权的组合根生成工作流发布路由。

    不提供直接设置审批、激活或测试结果的接口。
    """
    router = APIRouter(
        prefix="/api/v1/workflows/{workflow_id}",
        tags=["workflows"],
        route_class=ProtectedRoute,
        responses=ProtectedRoute.error_responses(),
    )

    @router.post("/validate")
    def validate(
        request: Request, auth: Credential, workflow_id: UUID, data: Selection, key: IdempotencyKey
    ) -> Validation:
        """编译校验并返回诊断。

        统一受保护 POST 要求幂等键。无写入的校验每次重新读取授权，不调用模型。
        """
        return factory(auth.credentials, request.state.http_trace).validate(workflow_id, data)

    @router.post("/compile")
    def compile_workflow(
        request: Request, auth: Credential, workflow_id: UUID, data: Selection, key: IdempotencyKey
    ) -> Artifact:
        """固化一个已授权的编译件。

        返回申请发布所需的模板信息。
        """
        return factory(auth.credentials, request.state.http_trace).compile(workflow_id, data, key)

    @router.get("/revisions/{revision_id}/compilation")
    def compilation(
        request: Request, auth: Credential, workflow_id: UUID, revision_id: UUID
    ) -> Compilation:
        """按修订回读已保存的编译次序、依赖和输出端口。

        未编译或当前环境无法复用时需要显式编译，不自动替换已保存的版本。
        """
        return factory(auth.credentials, request.state.http_trace).compilation(
            workflow_id, revision_id
        )

    if design_only:
        return router

    @router.post("/debug")
    def debug(
        request: Request,
        auth: Credential,
        workflow_id: UUID,
        data: DebugRequest,
        key: IdempotencyKey,
    ) -> DebugPlan:
        """在隔离环境授权后生成调试计划。

        统一受保护 POST 要求幂等键。计划每次重新授权，不能用于发布验收。
        """
        return factory(auth.credentials, request.state.http_trace).debug(workflow_id, data)

    @router.post("/releases")
    def bind(
        request: Request, auth: Credential, workflow_id: UUID, data: Bound, key: IdempotencyKey
    ) -> Receipt:
        """关联经 M04 审批并激活的版本。

        未经同版本验证的编译件不能提交。
        """
        return factory(auth.credentials, request.state.http_trace).bind(workflow_id, data, key)

    @router.post("/rollback")
    def rollback(
        request: Request, auth: Credential, workflow_id: UUID, data: Bound, key: IdempotencyKey
    ) -> Receipt:
        """只接受 M04 已回切到的有效历史发布。

        不改变运行中的清单。
        """
        return factory(auth.credentials, request.state.http_trace).bind(
            workflow_id, data, key, rollback=True
        )

    return router
