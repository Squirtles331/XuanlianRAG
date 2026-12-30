"""WP-023 在 PostgreSQL 验证订阅、断流、游标和恢复快照。

复用已验签的虚构任务，直接向真实 ASGI 应用发送断开信号。所有流均有超时边界，
不启动常驻服务，不接入外部网络，不触发模型执行。
"""

import asyncio
import json
import os
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.runtime.task_engine.contracts import ControlRun
from tests.integration.test_wp020_tasks import setup_task as setup_task

pytestmark = pytest.mark.integration


def _app(fx, resolve=None):
    """将服务端鉴权器接到本次临时租户和测试库。

    使用生产路径的注册表、清单和任务服务，令牌只通过 HTTP 头传递。
    """
    settings = Settings(
        _env_file=None, environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]
    )
    return create_app(settings, agent_access=resolve or fx.authenticate)


def _url(run):
    """返回测试创建的运行地址。

    只用本次生成的标识，不接受 URL 中的凭据或游标。
    """
    return f"/api/v1/runs/{run}"


def _cancel(svc, run):
    """对尚未领取的虚构任务正常取消，形成可自然结束的历史流。

    必须通过权威控制命令生成事件，不能靠插入假的终态结束测试。
    """
    result = svc.control(UUID(run), "cancel", ControlRun(expected_revision=2), "stop")
    assert result["status"] == "cancelled"


def _frames(raw):
    """按 SSE 帧解析多行元数据和单行脱敏 JSON。

    注释不会覆盖游标，重置通知不得作为已消费的记录。
    """
    frames = []
    for block in raw.strip().split("\n\n"):
        if not block or block.startswith(":"):
            continue
        fields = dict(line.split(": ", 1) for line in block.splitlines())
        body = json.loads(fields["data"])
        if fields["event"] == "reset.required":
            assert "id" not in fields
        else:
            assert fields["id"] == body["event_id"] and fields["event"] == body["type"]
        frames.append(body)
    return frames


async def _subscribe(app, fx, run, *, after=None, on_chunk=None):
    """通过 ASGI 传输真实应用输出，允许接收方在指定帧后主动断开。

    通过接收队列发出 http.disconnect，等待服务端关闭任务，测试最长运行八秒。
    """
    path = _url(run) + "/events"
    headers = [(b"authorization", ("Bearer " + fx.jti).encode())]
    if after is not None:
        headers.append((b"last-event-id", after.encode()))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": headers,
        "http_version": "1.1",
        "server": ("localhost", 80),
        "client": ("127.0.0.1", 1),
    }
    incoming = asyncio.Queue()
    await incoming.put({"type": "http.request", "body": b"", "more_body": False})
    start = {}
    chunks = []

    async def _send(message):
        """模拟客户端逐块接收和回压。

        等回调完成后才从应用接收下一块，便于精确触发凭据撤销或客户端掉线。
        """
        if message["type"] == "http.response.start":
            start.update(message)
        elif message.get("body"):
            chunks.append(message["body"].decode())
            if on_chunk is not None and await on_chunk(chunks):
                await incoming.put({"type": "http.disconnect"})

    await asyncio.wait_for(app(scope, incoming.get, _send), timeout=8)
    return start, "".join(chunks)


def test_disconnect_resume_and_snapshot_delivery(setup_task):
    """TC-023-INTEGRATION-1 断开后凭最后收到的编号恢复，无重复关键事件。

    检查订阅不领取任务，暂停发送时无预读，业务取消后终态事件完整可见。
    """
    fx, svc, req = setup_task
    run = svc.create(req, "create")["run_id"]
    calls = []

    def _resolve(engine, token, trace):
        calls.append(trace)
        return fx.authenticate(engine, token, trace)

    app = _app(fx, _resolve)

    async def _disconnect(chunks):
        """等待超过正常发送间隔后断开，确认服务端没有预取。

        只接收第一条事件，重新连接后核对完整序号。
        """
        assert len(chunks) == 1
        await asyncio.sleep(0.12)
        assert len(calls) == 1
        return True

    start, raw = asyncio.run(_subscribe(app, fx, run, on_chunk=_disconnect))
    assert start["status"] == 200
    headers = dict(start["headers"])
    assert headers[b"content-type"].startswith(b"text/event-stream")
    assert headers[b"x-accel-buffering"] == b"no" and headers[b"cache-control"] == b"no-store"
    first = _frames(raw)
    assert [f["seq"] for f in first] == [1]
    assert svc.get_run(UUID(run))["status"] == "queued"
    with TestClient(app, headers={"Authorization": "Bearer " + fx.jti}) as client:
        snap = client.get(_url(run) + "/snapshot").json()
    assert snap["cursor"] == f"{run}:3" and snap["run"] == svc.get_run(UUID(run))
    _cancel(svc, run)
    calls.clear()
    start, rest = asyncio.run(_subscribe(app, fx, run, after=first[0]["event_id"]))
    events = first + _frames(rest)
    assert start["status"] == 200 and len(calls) == 4 and len(set(calls)) == 1
    assert [f["event_id"] for f in events] == [f"{run}:{seq}" for seq in range(1, 6)]
    assert [f["type"] for f in events] == [
        "run.state",
        "step.state",
        "run.state",
        "step.state",
        "run.state",
    ]
    assert events[-1]["data"]["status"] == "cancelled"
    for event in events:
        assert event["root_run_id"] == event["run_id"] == run
        assert event["agent_release_id"] == str(req.release_id)
        assert event["occurred_at"].endswith("Z") and UUID(event["trace_id"])
    _, rest = asyncio.run(_subscribe(app, fx, run, after=snap["cursor"]))
    assert [f["seq"] for f in _frames(rest)] == [4, 5]
    _, rest = asyncio.run(_subscribe(app, fx, run, after=f"{run}:5"))
    assert not rest


@pytest.mark.parametrize("remove", [(1, 2), (2,)])
def test_retention_gap_requires_snapshot(setup_task, remove):
    """过期前缀和中间缺口都返回重置提示，不能悄悄跨过丢失事件。

    删除仅限本次虚构任务的事件，快照用真实状态及当前高水位继续订阅。
    """
    fx, svc, req = setup_task
    run = svc.create(req, "create")["run_id"]
    with fx.engine.begin() as conn:
        for seq in remove:
            deleted = conn.execute(
                text(
                    "DELETE FROM task_event WHERE tenant_id=:tenant "
                    "AND root_run_id=:root AND seq=:s"
                ),
                {"tenant": fx.tenant, "root": UUID(run), "s": seq},
            )
            assert deleted.rowcount == 1
    app = _app(fx)
    start, raw = asyncio.run(_subscribe(app, fx, run, after=f"{run}:0"))
    frames = _frames(raw)
    assert start["status"] == 200 and frames[-1] == {
        "code": "RESET_REQUIRED",
        "cursor": f"{run}:3",
        "snapshot_url": _url(run) + "/snapshot",
    }
    assert [event["seq"] for event in frames[:-1]] == ([] if 1 in remove else [1])
    with TestClient(app, headers={"Authorization": "Bearer " + fx.jti}) as client:
        snapshot = client.get(frames[-1]["snapshot_url"]).json()
    assert snapshot["cursor"] == frames[-1]["cursor"]
    _cancel(svc, run)
    _, raw = asyncio.run(_subscribe(app, fx, run, after=snapshot["cursor"]))
    assert [event["seq"] for event in _frames(raw)] == [4, 5]


def test_cursor_cannot_cross_roots_or_skip_future_events(setup_task):
    """错误根标识和超前游标必须在成功响应之前拒绝。

    授权之前不会根据游标告知客户端运行是否存在。
    """
    fx, svc, req = setup_task
    run = svc.create(req, "create")["run_id"]
    app = _app(fx)
    for cursor in (f"{uuid4()}:2", f"{run}:4"):
        start, raw = asyncio.run(_subscribe(app, fx, run, after=cursor))
        assert start["status"] == 409 and json.loads(raw)["code"] == "VERSION_CONFLICT"
        assert cursor not in raw


def test_idle_heartbeat_and_cancel_while_subscribed(setup_task, monkeypatch):
    """实时订阅在空闲期发送不带序号的注释，任务取消后自然结束。

    缩短测试轮询和心跳间隔，授权与运行状态仍来自 PostgreSQL。
    """
    fx, svc, req = setup_task
    run = svc.create(req, "create")["run_id"]
    monkeypatch.setattr("industrial_ai.interfaces.run_events._IDLE_POLL", 0.03)
    monkeypatch.setattr("industrial_ai.interfaces.run_events._HEARTBEAT", 0.01)

    async def _after_heartbeat(chunks):
        if len(chunks) == 1:
            assert chunks[0] == ": heartbeat\n\n"
            await asyncio.to_thread(_cancel, svc, run)
        return False

    start, raw = asyncio.run(
        _subscribe(_app(fx), fx, run, after=f"{run}:3", on_chunk=_after_heartbeat)
    )
    assert start["status"] == 200 and raw.startswith(": heartbeat\n\n")
    assert [f["seq"] for f in _frames(raw)] == [4, 5]
