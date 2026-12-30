"""真实回环 HTTP 的本机切片集成验证。

目的：证明进程内应用可经网络服务；约束：无外部调用和企业资料；边界：Java端另由A12取证。
"""

import socket
import threading
import time
from contextlib import contextmanager
from uuid import uuid4

import httpx
import pytest
import uvicorn
from tests.unit.kb_slice.support import BASE, KB, Harness

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Environment, Settings

pytestmark = pytest.mark.integration


@contextmanager
def _serve(app):
    """在临时回环端口启动真实服务并有界停服。

    约束：测试头仍按固定内部Host契约；边界：不占用开发默认端口。
    """
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False, log_level="warning")
    )
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.01)
        assert server.started
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(4)
        listener.close()
        assert not thread.is_alive()


def test_real_http_eight_operations_and_restart(tmp_path, monkeypatch):
    """真实服务完成八项操作与来源检索，重启清空内存。

    约束：保留脱敏状态及trace证据；边界：不能称为浏览器Java全链路。
    """
    h = Harness(tmp_path, monkeypatch)
    with _serve(h.app) as base, httpx.Client(base_url=base, trust_env=False, timeout=3) as client:

        def call(method, path, **kwargs):
            headers = h.headers(key=str(uuid4()) if method == "POST" else None)
            headers["Host"] = "127.0.0.1:8000"
            response = client.request(method, path, headers=headers, **kwargs)
            assert response.headers["x-trace-id"] == headers["X-Trace-Id"]
            assert response.headers["cache-control"] == "no-store"
            print(
                f"loopback method={method} status={response.status_code} "
                f"traceId={response.headers['x-trace-id']}"
            )
            return response

        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 200
        assert call("GET", BASE).status_code == 200
        assert call("GET", f"{BASE}/{KB}").json()["canAsk"] is True
        session = call("POST", f"{BASE}/{KB}/sessions", json={}).json()["sessionId"]
        assert len(call("GET", f"{BASE}/{KB}/sessions").json()["items"]) == 1
        assert call("GET", f"{BASE}/{KB}/retrieval-settings").json()["revision"] == 1
        assert (
            call(
                "PUT", f"{BASE}/{KB}/retrieval-settings", json={"topK": 2, "expectedRevision": 1}
            ).json()["revision"]
            == 2
        )
        path = f"{BASE}/{KB}/sessions/{session}/messages"
        response = call("POST", path, json={"question": "冷却检查"})
        assert response.status_code == 201 and len(response.json()["segments"]) == 2
        assert call("GET", path).json()["items"][0] == response.json()
        h.data["credentials"][0]["enabled"] = False
        h.save()
        assert call("GET", BASE).status_code == 401
    with (
        pytest.raises((httpx.ConnectError, httpx.ConnectTimeout)),
        httpx.Client(trust_env=False, timeout=1) as client,
    ):
        client.get(base + "/healthz")
    h.data["credentials"][0]["enabled"] = True
    h.save()
    restarted = create_app(
        Settings(
            environment=Environment.DEV, database_url="sqlite:///:memory:", broker_url="memory://"
        )
    )
    with (
        _serve(restarted) as base,
        httpx.Client(base_url=base, trust_env=False, timeout=3) as client,
    ):
        headers = h.headers()
        headers["Host"] = "127.0.0.1:8000"
        assert client.get(f"{BASE}/{KB}/sessions", headers=headers).json()["items"] == []
        assert (
            client.get(f"{BASE}/{KB}/retrieval-settings", headers=headers).json()["revision"] == 1
        )
