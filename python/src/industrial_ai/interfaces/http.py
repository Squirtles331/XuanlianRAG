"""M05 与 M09 受保护 HTTP 接口的请求校验、错误分类和访问日志。

仅在显式选择该路由类的接口中处理，保持现有健康探针和本地知识库的错误协议。
"""

import json
import logging
import re
from collections.abc import Callable, Coroutine
from typing import Annotated, Any, ClassVar, Never
from uuid import UUID, uuid4

from fastapi import Depends, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail


class ApiProblem(BaseModel):
    """受保护接口的公开错误结构。

    只返回错误分类和跟踪号，原始凭据、输入及内部异常不参与序列化。
    """

    code: ErrorCode
    message: str
    trace_id: UUID
    retryable: bool
    details: list[ErrorDetail]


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
    ErrorCode.EFFECT_UNKNOWN: 503,
}
DEFAULT_MESSAGES = {
    400: "请求格式无效",
    401: "需要有效的身份凭据",
    403: "当前无权执行该操作",
    409: "版本或幂等键冲突",
    422: "请求字段无效",
    429: "请求已达到限额",
    503: "服务暂不可用",
}
Credential = Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer(scheme_name="AgentBearer"))]
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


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


class ProtectedRoute(APIRoute):
    """受保护接口共用的认证头约束、响应脱敏和追踪号处理。

    子类只指定本组的文档模型、错误文案与日志名称，无需重新实现安全检查。
    """

    logger = logging.getLogger(__name__)
    label = "api"
    messages: ClassVar[dict[int, str]] = DEFAULT_MESSAGES
    problem_type: type[ApiProblem] = ApiProblem

    @classmethod
    def error_responses(cls) -> dict[int | str, dict[str, Any]]:
        """为 OpenAPI 声明所有固定错误。

        运行时与文档使用相同的结构和文案来源。
        """
        return {
            status: {"model": cls.problem_type, "description": text}
            for status, text in cls.messages.items()
        }

    def _problem(
        self,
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
            content=self.problem_type(
                code=code,
                message=self.messages[status],
                trace_id=trace,
                retryable=retryable,
                details=[],
            ).model_dump(mode="json"),
            headers={"WWW-Authenticate": "Bearer"} if status == 401 else None,
        )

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
            request.state.http_trace = trace
            response: Response
            try:
                headers = request.headers.getlist("authorization")
                if len(headers) != 1 or not re.fullmatch(
                    r"(?i:Bearer) [A-Za-z0-9._~+/-]+=*", headers[0]
                ):
                    response = self._problem(trace, 401, ErrorCode.AUTH_INVALID)
                elif not await _well_formed(request, queries, writes):
                    response = self._problem(trace, 400)
                else:
                    response = await dispatch(request)
            except RequestValidationError:
                response = self._problem(trace, 422)
            except HTTPException as exc:
                response = (
                    self._problem(trace, 401, ErrorCode.AUTH_INVALID)
                    if exc.status_code == 401
                    else self._problem(trace, 400)
                )
            except DomainError as exc:
                response = self._problem(trace, _STATUS.get(exc.code, 422), exc.code, exc.retryable)
            except Exception:
                # 数据库或身份提供者可能在异常消息中包含参数；绝不原样记录。
                # 未知失败也不能继续请求、构造临时主体或返回假成功。
                response = self._problem(trace, 503, ErrorCode.DEPENDENCY_UNAVAILABLE, True)
            response.headers["X-Trace-Id"] = str(trace)
            response.headers["Cache-Control"] = "no-store"
            self.logger.info(
                "%s operation=%s status=%d trace_id=%s",
                self.label,
                self.name,
                response.status_code,
                trace,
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
