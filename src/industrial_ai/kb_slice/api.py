"""本机开发路由的认证边界与严格协议适配。

目的：连接冻结八项操作；约束：身份比对先于业务及回执；边界：不改变旧平台错误协议。
"""

import json
import logging
import os
import re
import time
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from industrial_ai.bootstrap.settings import Environment
from industrial_ai.bootstrap.settings import Settings as AppSettings
from industrial_ai.kb_slice.corpus import load_corpus
from industrial_ai.kb_slice.errors import SliceError
from industrial_ai.kb_slice.models import CreateSession, Question, SettingsWrite
from industrial_ai.kb_slice.registry import UUID_PATTERN, authenticate, load_registry, unique_object
from industrial_ai.kb_slice.service import KnowledgeService

PREFIX = "/api/v1/dev-kb"
LOGGER = logging.getLogger("industrial_ai.kb_slice")
ROUTES = (
    ("GET", "/knowledge-spaces", "listSpaces"),
    ("GET", "/knowledge-spaces/{kbId}", "getSpace"),
    ("GET", "/knowledge-spaces/{kbId}/sessions", "listSessions"),
    ("POST", "/knowledge-spaces/{kbId}/sessions", "createSession"),
    ("GET", "/knowledge-spaces/{kbId}/sessions/{sessionId}/messages", "listMessages"),
    ("POST", "/knowledge-spaces/{kbId}/sessions/{sessionId}/messages", "askQuestion"),
    ("GET", "/knowledge-spaces/{kbId}/retrieval-settings", "getSettings"),
    ("PUT", "/knowledge-spaces/{kbId}/retrieval-settings", "saveSettings"),
)


def _require_loopback_connection(request: Request) -> None:
    """要求可确认的环回连接，拒绝任何代理来源替换。

    目的：工厂被误绑定外部地址时仍关闭切片；约束：不使用Host或转发头判断连接端；
    边界：受支持入口关闭代理解释，未知连接端、代理元数据和非环回均拒绝。
    """
    if any(
        name.lower() in {"forwarded", "x-real-ip"} or name.lower().startswith("x-forwarded-")
        for name in request.headers
    ):
        raise SliceError("FORBIDDEN")
    client = request.client
    if client is None or not isinstance(client.port, int) or not 1 <= client.port <= 65535:
        raise SliceError("FORBIDDEN")
    try:
        loopback = ip_address(client.host).is_loopback
    except ValueError:
        raise SliceError("FORBIDDEN") from None
    if not loopback:
        raise SliceError("FORBIDDEN")


def _configure_business_log() -> None:
    """为切片提供独立、可观测的业务INFO输出。

    目的：正反请求都能按trace核对；约束：不打开原始访问日志或改根logger；
    边界：只替换本切片拥有的handler，日志调用仍仅使用固定安全字段。
    """
    for existing in tuple(LOGGER.handlers):
        if existing.name == "kb-slice-business":
            LOGGER.removeHandler(existing)
            existing.close()
    handler = logging.StreamHandler()
    handler.set_name("kb-slice-business")
    handler.setFormatter(logging.Formatter("%(message)s"))
    handler.setLevel(logging.INFO)
    LOGGER.setLevel(logging.INFO)
    LOGGER.addHandler(handler)


def _uuid(value: str) -> str:
    """将路径和幂等标识规范化。

    约束：只接受完整连字符形式；边界：预期主体头另行严格逐字符校验。
    """
    if not UUID_PATTERN.fullmatch(value.lower()):
        raise SliceError("BAD_REQUEST")
    return str(UUID(value))


def _pagination(request: Request, operation: str) -> tuple[int, str | None]:
    """拒绝重复或未知查询字段。

    约束：只有列表接受分页；边界：游标域由服务进一步复核。
    """
    pairs = request.query_params.multi_items()
    allowed = {"limit", "cursor"} if operation.startswith("list") else set()
    names = [k for k, _ in pairs]
    if len(set(names)) != len(names) or set(names) - allowed:
        raise SliceError("BAD_REQUEST")
    limit = request.query_params.get("limit", "20")
    if not re.fullmatch(r"[1-9][0-9]{0,2}", limit) or not 1 <= int(limit) <= 100:
        raise SliceError("PARAM_INVALID")
    cursor = request.query_params.get("cursor")
    if cursor is not None and not 1 <= len(cursor) <= 512:
        raise SliceError("BAD_REQUEST")
    return int(limit), cursor


async def _body(request: Request) -> Any:
    """有限读取 UTF-8 JSON，拒绝歧义。

    约束：最多十六千字节并拒绝重复键；边界：GET 不允许请求体。
    """
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 16384:
            raise SliceError("PARAM_INVALID")
    if request.method == "GET":
        if raw:
            raise SliceError("BAD_REQUEST")
        return None
    if request.headers.get("content-type", "").split(";", 1)[0].strip() != "application/json":
        raise SliceError("BAD_REQUEST")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise SliceError("BAD_REQUEST") from exc


def _problem(error: SliceError, trace: str) -> JSONResponse:
    """构造安全的内部 problem。

    约束：固定文案和空明细；边界：不包含原异常、主体、路径或凭据。
    """
    response = JSONResponse(
        status_code=error.status,
        content={
            "code": error.code,
            "message": error.message,
            "trace_id": trace,
            "retryable": error.code in {"REQUEST_IN_PROGRESS", "UPSTREAM_TIMEOUT"}
            or error.retry_after is not None,
            "details": [],
        },
    )
    if error.retry_after is not None:
        response.headers["Retry-After"] = str(error.retry_after)
    return response


def install(app: FastAPI, settings: AppSettings) -> None:
    """仅在显式开发且配置完整时注册切片。

    目的：保持缺省入口关闭；约束：拒绝非开发和网络配置路径；边界：未启用不增加任何路由。
    """
    enabled = os.environ.get("KB_DEV_ENABLED", "false")
    if enabled == "false":
        return
    if enabled != "true" or settings.environment != Environment.DEV:
        raise RuntimeError("开发切片仅允许显式 dev 环境启用")
    path = Path(os.environ.get("KB_DEV_REGISTRY_PATH", ""))
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise RuntimeError("开发切片需要本机私有登记绝对路径")
    try:
        load_registry(path)
        service = KnowledgeService(path)
        load_corpus(service.corpus_path)
    except SliceError:
        raise RuntimeError("开发切片配置未就绪") from None
    app.state.kb_service = service
    _configure_business_log()

    @app.middleware("http")
    async def boundary(request: Request, call_next: Any) -> Any:
        if not request.url.path.startswith(PREFIX):
            return await call_next(request)
        started = time.monotonic()
        traces = request.headers.getlist("x-trace-id")
        trace = (
            traces[0] if len(traces) == 1 and UUID_PATTERN.fullmatch(traces[0]) else str(uuid4())
        )
        try:
            _require_loopback_connection(request)
            authorization = tuple(request.headers.getlist("authorization"))
            expected = tuple(request.headers.getlist("x-kb-expected-subject"))
            await run_in_threadpool(authenticate, path, authorization, expected)
            if len(traces) != 1 or not UUID_PATTERN.fullmatch(traces[0]):
                raise SliceError("BAD_REQUEST")
            hosts = request.headers.getlist("host")
            if (
                len(hosts) != 1
                or hosts[0] not in {"127.0.0.1:8000", "localhost:8000", "[::1]:8000"}
                or request.headers.getlist("origin")
            ):
                raise SliceError("FORBIDDEN")
            if request.url.path.endswith("/"):
                raise SliceError("BAD_REQUEST")
            response = await call_next(request)
            if response.status_code in {404, 405}:
                raise SliceError("NOT_FOUND" if response.status_code == 404 else "BAD_REQUEST")
        except SliceError as exc:
            response = _problem(exc, trace)
        except Exception as exc:
            LOGGER.error("kb_slice exception=%s traceId=%s", type(exc).__name__, trace)
            response = _problem(SliceError("INTERNAL_ERROR"), trace)
        response.headers["X-Trace-Id"] = trace
        response.headers["Cache-Control"] = "no-store"
        route = request.scope.get("route")
        operation = getattr(route, "name", "boundary")
        LOGGER.info(
            "kb_slice operation=%s status=%d elapsed_ms=%.2f traceId=%s",
            operation,
            response.status_code,
            (time.monotonic() - started) * 1000,
            trace,
        )
        return response

    async def dispatch(request: Request) -> JSONResponse:
        operation = request.scope["route"].name
        kb_id = _uuid(request.path_params["kbId"]) if "kbId" in request.path_params else ""
        session_id = (
            _uuid(request.path_params["sessionId"]) if "sessionId" in request.path_params else ""
        )
        limit, cursor = _pagination(request, operation)
        body = await _body(request)
        authorization = tuple(request.headers.getlist("authorization"))
        expected = tuple(request.headers.getlist("x-kb-expected-subject"))
        try:
            if request.method == "GET":
                data = await run_in_threadpool(
                    service.read,
                    operation,
                    kb_id,
                    session_id,
                    authorization,
                    expected,
                    limit,
                    cursor,
                )
                return JSONResponse(data)
            if operation == "saveSettings":
                update = SettingsWrite.model_validate(body)
                saved = await run_in_threadpool(
                    service.save_settings,
                    kb_id,
                    update.topK,
                    update.expectedRevision,
                    authorization,
                    expected,
                )
                return JSONResponse(saved.model_dump(mode="json"))
            keys = request.headers.getlist("idempotency-key")
            if len(keys) != 1:
                raise SliceError("BAD_REQUEST")
            key = _uuid(keys[0])
            if operation == "createSession":
                CreateSession.model_validate(body)
                session = await run_in_threadpool(
                    service.create_session, kb_id, key, authorization, expected
                )
                return JSONResponse(session.model_dump(mode="json"), status_code=201)
            question = Question.model_validate(body)
            message = await run_in_threadpool(
                service.ask, kb_id, session_id, question.question, key, authorization, expected
            )
            return JSONResponse(message.model_dump(mode="json"), status_code=201)
        except ValidationError as exc:
            code = (
                "BAD_REQUEST"
                if any(e["type"] == "extra_forbidden" for e in exc.errors())
                else "PARAM_INVALID"
            )
            raise SliceError(code) from None

    for method, suffix, operation in ROUTES:
        app.add_api_route(PREFIX + suffix, dispatch, methods=[method], name=operation)
