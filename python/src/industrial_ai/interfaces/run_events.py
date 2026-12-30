"""M09 事件订阅与快照读取。

在发送 HTTP 状态前取得首批授权。流建立后每发出一条事件才取下一条，
授权失败或依赖不可用时关闭订阅，不发送内部错误或改变任务状态。
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from time import monotonic
from typing import TYPE_CHECKING, Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from industrial_ai.interfaces.http import Credential, ProtectedRoute
from industrial_ai.interfaces.tasks import RunDetail, TaskProblem
from industrial_ai.runtime.task_engine.events import EventBatch, EventReader, parse_cursor

if TYPE_CHECKING:
    from industrial_ai.runtime.task_engine.service import TaskService

_LOG = logging.getLogger(__name__)
_HEARTBEAT = 15.0
_IDLE_POLL = 1.0
_EVENT_INTERVAL = 0.05

# 文档仅使用固定的合成标识，示例与实际数据流没有连接。
_EXAMPLE_ROOT = "00000000-0000-4000-8000-000000000001"
_EXAMPLE_STATE = {
    "event_id": f"{_EXAMPLE_ROOT}:3",
    "seq": 3,
    "event_version": "1",
    "type": "run.state",
    "root_run_id": _EXAMPLE_ROOT,
    "run_id": _EXAMPLE_ROOT,
    "task_id": "00000000-0000-4000-8000-000000000002",
    "parent_run_id": None,
    "step_id": None,
    "attempt_id": None,
    "agent_release_id": "00000000-0000-4000-8000-000000000003",
    "trace_id": "00000000-0000-4000-8000-000000000004",
    "occurred_at": "2026-01-01T00:00:00Z",
    "data": {"status": "queued", "row_version": 2, "error_code": None},
}
_EXAMPLE_RESET = {
    "code": "RESET_REQUIRED",
    "cursor": f"{_EXAMPLE_ROOT}:8",
    "snapshot_url": f"/api/v1/runs/{_EXAMPLE_ROOT}/snapshot",
}


class RunSnapshot(BaseModel):
    """已授权运行的当前状态与一致的续读位置。

    收到 reset.required 后先取此快照，再将返回的 cursor 放入 Last-Event-ID。
    """

    run: RunDetail
    cursor: str = Field(description="根运行 UUID 与当前序号，以冒号分隔")


class _EventRoute(ProtectedRoute):
    """复用任务接口的认证头校验、日志和统一错误结构。

    流建立之前的访问拒绝仍返回脱敏 JSON，绝不返回假事件。
    """

    logger = _LOG
    label = "event"
    problem_type = TaskProblem


def _frame(batch: EventBatch) -> bytes:
    """把一次已授权的投影编码为 UTF-8 SSE。

    重置通知不能提前更新浏览器游标，只有取回快照后才能跨过缺口。
    """
    prefix = "" if batch.kind == "reset.required" else f"id: {batch.cursor}\n"
    payload = json.dumps(batch.data, ensure_ascii=False, separators=(",", ":"))
    return f"{prefix}event: {batch.kind}\ndata: {payload}\n\n".encode()


async def _stream(reader: EventReader, batch: EventBatch, trace: UUID) -> AsyncIterator[bytes]:
    """按下游消费速度逐条续读，空闲期间也定期重新认证。

    一批最多一条且限制最小发送间隔。心跳注释不推进事件序号，
    客户端断开或取消协程时不再读取数据库，也不会触发任务的取消命令。
    """
    heartbeat = monotonic() + _HEARTBEAT
    while True:
        if batch.kind is not None:
            yield _frame(batch)
            heartbeat = monotonic() + _HEARTBEAT
        elif not batch.finished and monotonic() >= heartbeat:
            yield b": heartbeat\n\n"
            heartbeat = monotonic() + _HEARTBEAT
        if batch.finished:
            return
        # 暂停和网络写入之间不保留 PG 连接。恢复后重新验签及授权，
        # 慢客户端只会降低查询频率，不会在内存中积压历史数据。
        await asyncio.sleep(_EVENT_INTERVAL if batch.kind else _IDLE_POLL)
        try:
            batch = await run_in_threadpool(reader.read, batch.cursor)
        except Exception:
            # 已经发送成功响应头，不能再返回 HTTP 错误。拒绝详情由 M01 审计，
            # 日志禁止追加异常、访问令牌、原始路径和游标。
            _LOG.info("event operation=stream_closed trace_id=%s", trace)
            return


def event_router(factory: Callable[[str, UUID], "TaskService"]) -> APIRouter:
    """装配任务服务的只读快照和 SSE 路由。

    工厂由服务端注入。客户端凭据只能通过授权头传递，禁止在 URL 传入。
    """
    router = APIRouter(
        prefix="/api/v1/runs",
        tags=["tasks"],
        route_class=_EventRoute,
        responses=_EventRoute.error_responses(),
    )

    @router.get("/{run_id}/snapshot", response_model=RunSnapshot)
    def snapshot(request: Request, auth: Credential, run_id: UUID) -> dict[str, Any]:
        """读取当前授权的运行和连续序列位置。

        快照只返回状态投影，不含运行内部的输入、输出或审批凭据。
        """
        return EventReader(
            lambda: factory(auth.credentials, request.state.http_trace), run_id
        ).snapshot()

    @router.get(
        "/{run_id}/events",
        response_class=StreamingResponse,
        responses={
            200: {
                "description": "UTF-8 事件流，事件编号为根运行 UUID 与递增序号",
                "content": {
                    "text/event-stream": {
                        "schema": {"type": "string"},
                        "examples": {
                            "state": {
                                "value": f"id: {_EXAMPLE_ROOT}:3\nevent: run.state\n"
                                f"data: {json.dumps(_EXAMPLE_STATE)}\n\n"
                            },
                            "reset": {
                                "value": "event: reset.required\n"
                                f"data: {json.dumps(_EXAMPLE_RESET)}\n\n"
                            },
                            "heartbeat": {"value": ": heartbeat\n\n"},
                        },
                    }
                },
            }
        },
    )
    def events(
        request: Request,
        auth: Credential,
        run_id: UUID,
        last: Annotated[
            str | None, Header(alias="Last-Event-ID", description="最近收到的 root:seq")
        ] = None,
    ) -> StreamingResponse:
        """订阅当前有权访问的持久运行事件。

        每条事件含 event_id、seq、event_version、type、root_run_id、run_id、task_id、
        parent_run_id、step_id、attempt_id、agent_release_id、trace_id、occurred_at 和脱敏 data。
        run.state、step.state、human.waiting、human.decision 分别表示运行、步骤和人工处理进度。
        data 包含 status、row_version 和 error_code，待办标识只对相应角色和可读主体显示。
        按 Last-Event-ID 之后的序号续读。若收到 reset.required，先请求 snapshot_url 获取快照，
        再以其 cursor 续读。终态送达或授权失效时关闭连接。
        """
        if len(request.headers.getlist("last-event-id")) > 1:
            raise HTTPException(status_code=400)
        try:
            after = parse_cursor(last)
        except ValueError:
            raise HTTPException(status_code=400) from None
        trace = request.state.http_trace
        reader = EventReader(lambda: factory(auth.credentials, trace), run_id)
        first = reader.read(after)
        return StreamingResponse(
            _stream(reader, first, trace),
            media_type="text/event-stream",
            headers={"X-Accel-Buffering": "no"},
        )

    return router
