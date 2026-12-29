"""M05 注册表的同步 HTTP 合同。

控制器只解析凭据、版本引用及请求体。服务器端身份解析、授权和发布状态检查
由装配的请求级服务负责，未注册的调试和运行能力没有 HTTP 入口。
"""

import json
import logging
import re
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Annotated, Any, Never
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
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
from industrial_ai.runtime.agent_registry.contracts import (
    BindRelease,
    CreateAgent,
    CreateRevision,
    RetireAgent,
)

if TYPE_CHECKING:
    from industrial_ai.runtime.agent_registry.service import AgentRegistry


class AgentProblem(BaseModel):
    """智能体接口的公开错误结构。

    只返回错误分类和跟踪号，原始凭据、输入及内部异常不参与序列化。
    """

    code: ErrorCode
    message: str
    trace_id: UUID
    retryable: bool
    details: list[ErrorDetail]


_LOGGER = logging.getLogger(__name__)
_STATUS = {
    ErrorCode.AUTH_INVALID: 401,
    ErrorCode.ACL_DENIED: 403,
    ErrorCode.REVOKED: 403,
    ErrorCode.APPROVAL_REQUIRED: 403,
    ErrorCode.VERSION_CONFLICT: 409,
    ErrorCode.STALE_FENCE: 409,
    ErrorCode.QUOTA_EXCEEDED: 429,
    ErrorCode.RATE_LIMIT: 429,
    ErrorCode.DEPENDENCY_UNAVAILABLE: 503,
    ErrorCode.RECOVERY_REQUIRED: 503,
}
_MESSAGES = {
    400: "请求格式无效",
    401: "需要有效的身份凭据",
    403: "当前无权执行该操作",
    409: "版本或幂等键冲突",
    422: "请求字段或智能体定义无效",
    429: "请求已达到限额",
    503: "智能体注册服务暂不可用",
}
_Credential = Annotated[
    HTTPAuthorizationCredentials, Depends(HTTPBearer(scheme_name="AgentBearer"))
]
_Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


def _problem(
    trace: UUID,
    status: int,
    code: ErrorCode = ErrorCode.MODEL_SCHEMA_INVALID,
    retryable: bool = False,
) -> JSONResponse:
    """按固定文案返回脱敏问题，丢弃底层错误中的原始字段。

    身份错误携带 Bearer 挑战，响应号使用本次服务器生成的追踪标识。
    """
    return JSONResponse(
        status_code=status,
        content=AgentProblem(
            code=code,
            message=_MESSAGES[status],
            trace_id=trace,
            retryable=retryable,
            details=[],
        ).model_dump(mode="json"),
        headers={"WWW-Authenticate": "Bearer"} if status == 401 else None,
    )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """逐层拒绝重复的 JSON 字段。

    防止同一请求在业务校验和幂等指纹中出现两种解释。
    """
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("请求存在重复字段")
    return data


def _invalid_constant(_value: str) -> Never:
    """拒绝 JSON 标准之外的浮点常量。

    Python 默认解析器允许无穷值及非数值，不能把它们交给合同或指纹计算。
    """
    raise ValueError("无效 JSON 数值")


class _AgentRoute(APIRoute):
    """只在智能体路由内统一校验和处理错误。

    避免改动探针和本地知识库已有的错误协议。
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """在 FastAPI 参数反序列化之前拒绝歧义请求。

        服务器端追踪号在授权前生成，最终响应与数据库审计使用相同标识。
        """
        dispatch = super().get_route_handler()
        queries = {p.alias for p in self.dependant.query_params}
        writes = self.body_field is not None

        async def _handle(request: Request) -> Response:
            """约束请求形态并捕获本路由的鉴权、校验和业务错误。

            日志只引用服务器定义的操作名、状态和追踪号。
            """
            trace = uuid4()
            request.state.agent_trace = trace
            response: Response
            try:
                headers = request.headers.getlist("authorization")
                if len(headers) != 1 or not re.fullmatch(
                    r"(?i:Bearer) [A-Za-z0-9._~+/-]+=*", headers[0]
                ):
                    response = _problem(trace, 401, ErrorCode.AUTH_INVALID)
                elif not await _well_formed(request, queries, writes):
                    response = _problem(trace, 400)
                else:
                    response = await dispatch(request)
            except RequestValidationError:
                response = _problem(trace, 422)
            except HTTPException as exc:
                response = (
                    _problem(trace, 401, ErrorCode.AUTH_INVALID)
                    if exc.status_code == 401
                    else _problem(trace, 400)
                )
            except DomainError as exc:
                response = _problem(trace, _STATUS.get(exc.code, 422), exc.code, exc.retryable)
            except Exception:
                # 数据库或身份提供者可能在异常消息中包含参数；绝不原样记录。
                # 未知失败也不能继续请求、构造临时主体或返回假成功。
                response = _problem(trace, 503, ErrorCode.DEPENDENCY_UNAVAILABLE, True)
            response.headers["X-Trace-Id"] = str(trace)
            response.headers["Cache-Control"] = "no-store"
            _LOGGER.info(
                "agent operation=%s status=%d trace_id=%s", self.name, response.status_code, trace
            )
            return response

        return _handle


async def _well_formed(request: Request, queries: set[str], writes: bool) -> bool:
    """检查查询、幂等键和请求负载是否只有唯一解释。

    只读校验不接受请求体。写操作只接受有效 UTF-8 JSON，字段由强类型合同校验。
    """
    names = [key for key, _ in request.query_params.multi_items()]
    if len(set(names)) != len(names) or not set(names).issubset(queries):
        return False
    if not writes:
        return not await request.body()
    keys = request.headers.getlist("idempotency-key")
    if len(keys) != 1 or not re.fullmatch(r"[!-~]{1,128}", keys[0]):
        return False
    media = request.headers.getlist("content-type")
    if len(media) != 1 or media[0].split(";", 1)[0].lower().strip() != "application/json":
        return False
    try:
        json.loads(
            (await request.body()).decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_invalid_constant,
        )
    except (ValueError, RecursionError):
        return False
    return True


def agent_router(factory: Callable[[str, UUID], "AgentRegistry"]) -> APIRouter:
    """构建注册表查询、修订、已发布版本关联及停用入口。

    每个同步处理函数只创建本次请求的服务，不共享身份、数据库会话或业务状态。
    """
    router = APIRouter(
        prefix="/api/v1/agents",
        tags=["agents"],
        route_class=_AgentRoute,
        responses={
            status: {"model": AgentProblem, "description": text}
            for status, text in _MESSAGES.items()
        },
    )

    @router.get("", response_model=None, responses={200: {"model": AgentPage}})
    def list_agents(
        request: Request,
        auth: _Credential,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        query: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    ) -> dict[str, Any]:
        """查询当前主体可见的智能体。

        可按名称或键筛选，授权后再按游标分页。
        """
        if query is not None and (not query.isprintable() or query.strip() != query):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "查询条件无效")
        return factory(auth.credentials, request.state.agent_trace).list_agents(
            cursor, limit, query
        )

    @router.post("", status_code=201, response_model=None, responses={201: {"model": AgentSummary}})
    def create_agent(
        request: Request, auth: _Credential, data: CreateAgent, key: _Key
    ) -> dict[str, Any]:
        """创建智能体定义。

        租户和所有者由可信凭据确定，重复请求依靠幂等键识别。
        """
        return factory(auth.credentials, request.state.agent_trace).create(data, key)

    @router.post(
        "/{agent_id}/revisions",
        status_code=201,
        response_model=None,
        responses={201: {"model": RevisionSummary}},
    )
    def add_revision(
        request: Request, auth: _Credential, agent_id: UUID, data: CreateRevision, key: _Key
    ) -> dict[str, Any]:
        """按预期版本追加修订。

        本次提交不会覆盖历史或直接发布。
        """
        return factory(auth.credentials, request.state.agent_trace).add_revision(
            agent_id, data, key
        )

    @router.get(
        "/{agent_id}/revisions/{revision_id}",
        response_model=None,
        responses={200: {"model": RevisionDetail}},
    )
    def get_revision(
        request: Request, auth: _Credential, agent_id: UUID, revision_id: UUID
    ) -> dict[str, Any]:
        """读取当前主体有权查看的指定修订。

        同时校验定义与修订的归属关系。
        """
        return factory(auth.credentials, request.state.agent_trace).get_revision(
            agent_id, revision_id
        )

    @router.post(
        "/{agent_id}/revisions/{revision_id}/validate",
        response_model=None,
        responses={200: {"model": RevisionValidation}},
    )
    def validate(
        request: Request, auth: _Credential, agent_id: UUID, revision_id: UUID
    ) -> dict[str, Any]:
        """检查当前修订的有效性。

        只读操作不代为审批、发布或启动运行。
        """
        return factory(auth.credentials, request.state.agent_trace).validate(agent_id, revision_id)

    @router.post(
        "/{agent_id}/releases",
        status_code=201,
        response_model=None,
        responses={201: {"model": ReleaseBinding}},
    )
    def bind_release(
        request: Request, auth: _Credential, agent_id: UUID, data: BindRelease, key: _Key
    ) -> dict[str, Any]:
        """为修订关联已有的合法发布版本。

        不授予资源权限，发布清单须由 M04 单独验证。
        """
        return factory(auth.credentials, request.state.agent_trace).bind_release(
            agent_id, data, key
        )

    @router.get(
        "/{agent_id}/releases", response_model=None, responses={200: {"model": ReleaseHistory}}
    )
    def list_releases(request: Request, auth: _Credential, agent_id: UUID) -> dict[str, Any]:
        """查询用户有权查看的发布历史。

        返回历史不代表旧版仍可用于新任务。
        """
        return factory(auth.credentials, request.state.agent_trace).list_releases(agent_id)

    @router.get(
        "/{agent_id}/resolve", response_model=None, responses={200: {"model": ResolvedAgent}}
    )
    def resolve(
        request: Request,
        auth: _Credential,
        agent_id: UUID,
        purpose: Annotated[str, Query(min_length=1, max_length=64)],
        release_id: UUID | None = None,
    ) -> dict[str, Any]:
        """按用途解析当前或指定的发布版本。

        仅返回已校验的发布引用，不启动任务。
        """
        if not purpose.isprintable() or purpose.strip() != purpose:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "用途无效")
        return factory(auth.credentials, request.state.agent_trace).resolve(
            agent_id, purpose, release_id
        )

    @router.post(
        "/{agent_id}/retire", response_model=None, responses={200: {"model": AgentSummary}}
    )
    def retire(
        request: Request, auth: _Credential, agent_id: UUID, data: RetireAgent, key: _Key
    ) -> dict[str, Any]:
        """按预期修订停用定义。

        禁止新调用并保留关联历史。
        """
        return factory(auth.credentials, request.state.agent_trace).retire(agent_id, data, key)

    return router
