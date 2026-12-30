"""M05 注册表的同步 HTTP 合同。

控制器只解析凭据、版本引用及请求体。服务器端身份解析、授权和发布状态检查
由装配的请求级服务负责，未注册的调试和运行能力没有 HTTP 入口。
"""

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any, ClassVar
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import ConfigDict

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.agent_responses import (
    AgentPage,
    AgentSummary,
    ReleaseBinding,
    ReleaseHistory,
    ResolvedAgent,
    RevisionDetail,
    RevisionSummary,
    RevisionValidation,
)
from industrial_ai.interfaces.http import (
    DEFAULT_MESSAGES,
    ApiProblem,
    Credential,
    IdempotencyKey,
    ProtectedRoute,
)
from industrial_ai.runtime.agent_registry.contracts import (
    BindRelease,
    CreateAgent,
    CreateRevision,
    RetireAgent,
)

if TYPE_CHECKING:
    from industrial_ai.runtime.agent_registry.service import AgentRegistry


class AgentProblem(ApiProblem):
    """智能体接口的公开错误结构。

    只返回错误分类和跟踪号，原始凭据、输入及内部异常不参与序列化。
    """

    model_config = ConfigDict(title="AgentProblem")


class _AgentRoute(ProtectedRoute):
    """使用智能体接口已有的日志和错误文案。

    沿用公共访问边界，避免各业务服务重复解析身份和幂等请求。
    """

    logger = logging.getLogger(__name__)
    label = "agent"
    problem_type = AgentProblem
    messages: ClassVar[dict[int, str]] = {
        **DEFAULT_MESSAGES,
        422: "请求字段或智能体定义无效",
        503: "智能体注册服务暂不可用",
    }


def agent_router(factory: Callable[[str, UUID], "AgentRegistry"]) -> APIRouter:
    """构建注册表查询、修订、已发布版本关联及停用入口。

    每个同步处理函数只创建本次请求的服务，不共享身份、数据库会话或业务状态。
    """
    router = APIRouter(
        prefix="/api/v1/agents",
        tags=["agents"],
        route_class=_AgentRoute,
        responses=_AgentRoute.error_responses(),
    )

    @router.get("", response_model=None, responses={200: {"model": AgentPage}})
    def list_agents(
        request: Request,
        auth: Credential,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        query: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    ) -> dict[str, Any]:
        """查询当前主体可见的智能体。

        可按名称或键筛选，授权后再按游标分页。
        """
        if query is not None and (not query.isprintable() or query.strip() != query):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "查询条件无效")
        return factory(auth.credentials, request.state.http_trace).list_agents(cursor, limit, query)

    @router.post("", status_code=201, response_model=None, responses={201: {"model": AgentSummary}})
    def create_agent(
        request: Request, auth: Credential, data: CreateAgent, key: IdempotencyKey
    ) -> dict[str, Any]:
        """创建智能体定义。

        租户和所有者由可信凭据确定，重复请求依靠幂等键识别。
        """
        return factory(auth.credentials, request.state.http_trace).create(data, key)

    @router.post(
        "/{agent_id}/revisions",
        status_code=201,
        response_model=None,
        responses={201: {"model": RevisionSummary}},
    )
    def add_revision(
        request: Request,
        auth: Credential,
        agent_id: UUID,
        data: CreateRevision,
        key: IdempotencyKey,
    ) -> dict[str, Any]:
        """按预期版本追加修订。

        本次提交不会覆盖历史或直接发布。
        """
        return factory(auth.credentials, request.state.http_trace).add_revision(agent_id, data, key)

    @router.get(
        "/{agent_id}/revisions/{revision_id}",
        response_model=None,
        responses={200: {"model": RevisionDetail}},
    )
    def get_revision(
        request: Request, auth: Credential, agent_id: UUID, revision_id: UUID
    ) -> dict[str, Any]:
        """读取当前主体有权查看的指定修订。

        同时校验定义与修订的归属关系。
        """
        return factory(auth.credentials, request.state.http_trace).get_revision(
            agent_id, revision_id
        )

    @router.post(
        "/{agent_id}/revisions/{revision_id}/validate",
        response_model=None,
        responses={200: {"model": RevisionValidation}},
    )
    def validate(
        request: Request, auth: Credential, agent_id: UUID, revision_id: UUID
    ) -> dict[str, Any]:
        """检查当前修订的有效性。

        只读操作不代为审批、发布或启动运行。
        """
        return factory(auth.credentials, request.state.http_trace).validate(agent_id, revision_id)

    @router.post(
        "/{agent_id}/releases",
        status_code=201,
        response_model=None,
        responses={201: {"model": ReleaseBinding}},
    )
    def bind_release(
        request: Request, auth: Credential, agent_id: UUID, data: BindRelease, key: IdempotencyKey
    ) -> dict[str, Any]:
        """为修订关联已有的合法发布版本。

        不授予资源权限，发布清单须由 M04 单独验证。
        """
        return factory(auth.credentials, request.state.http_trace).bind_release(agent_id, data, key)

    @router.get(
        "/{agent_id}/releases", response_model=None, responses={200: {"model": ReleaseHistory}}
    )
    def list_releases(request: Request, auth: Credential, agent_id: UUID) -> dict[str, Any]:
        """查询用户有权查看的发布历史。

        返回历史不代表旧版仍可用于新任务。
        """
        return factory(auth.credentials, request.state.http_trace).list_releases(agent_id)

    @router.get(
        "/{agent_id}/resolve", response_model=None, responses={200: {"model": ResolvedAgent}}
    )
    def resolve(
        request: Request,
        auth: Credential,
        agent_id: UUID,
        purpose: Annotated[str, Query(min_length=1, max_length=64)],
        release_id: UUID | None = None,
    ) -> dict[str, Any]:
        """按用途解析当前或指定的发布版本。

        仅返回已校验的发布引用，不启动任务。
        """
        if not purpose.isprintable() or purpose.strip() != purpose:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "用途无效")
        return factory(auth.credentials, request.state.http_trace).resolve(
            agent_id, purpose, release_id
        )

    @router.post(
        "/{agent_id}/retire", response_model=None, responses={200: {"model": AgentSummary}}
    )
    def retire(
        request: Request, auth: Credential, agent_id: UUID, data: RetireAgent, key: IdempotencyKey
    ) -> dict[str, Any]:
        """按预期修订停用定义。

        禁止新调用并保留关联历史。
        """
        return factory(auth.credentials, request.state.http_trace).retire(agent_id, data, key)

    return router
