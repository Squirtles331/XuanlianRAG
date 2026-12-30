"""R1独立进程的真实业务日志正反对照。

目的：防止空日志使负例虚假通过；约束：仅回环临时端口；边界：无Java或浏览器证据冒称。
"""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from tests.unit.kb_slice.support import BASE, SUBJECTS, Harness

pytestmark = pytest.mark.integration


def test_r1_real_process_positive_and_denied_trace(tmp_path, monkeypatch):
    """独立进程标准错误必须输出成功与拒绝的安全trace。

    约束：不额外配置业务logger以免掩盖入口缺陷；边界：只保留状态及trace，不留身份秘密。
    """
    h = Harness(tmp_path, monkeypatch)
    source = Path(__file__).resolve().parents[3] / "src"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    script = (
        "import uvicorn; from industrial_ai.bootstrap.app import create_app; "
        f"uvicorn.run(create_app(), host='127.0.0.1', port={port}, "
        "access_log=False, proxy_headers=False)"
    )
    env = dict(
        os.environ,
        PYTHONPATH=str(source),
        PYTHONDONTWRITEBYTECODE="1",
        INDUSTRIAL_ENVIRONMENT="dev",
        INDUSTRIAL_DATABASE_URL="sqlite:///:memory:",
        INDUSTRIAL_BROKER_URL="memory://",
        KB_DEV_ENABLED="true",
        KB_DEV_REGISTRY_PATH=str(h.registry_path),
        PYTHONIOENCODING="utf-8",
    )
    logfile = tmp_path / "python-business.log"
    with logfile.open("wb") as stream:
        process = subprocess.Popen(
            [sys.executable, "-c", script],
            cwd=tmp_path,
            env=env,
            stdout=stream,
            stderr=stream,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=0.3
            ) as client:
                for _ in range(30):
                    assert process.poll() is None, "factory startup failed"
                    try:
                        if client.get("/healthz").status_code == 200:
                            break
                    except (httpx.ConnectError, httpx.ConnectTimeout):
                        time.sleep(0.1)
                else:
                    pytest.fail("factory startup timeout")
                traces = []
                for status in (200, 401, 403):
                    headers = h.headers()
                    trace = str(uuid4())
                    headers.update({"Host": "127.0.0.1:8000", "X-Trace-Id": trace})
                    if status == 401:
                        headers["X-KB-Expected-Subject"] = SUBJECTS[1]
                    if status == 403:
                        headers["X-Forwarded-For"] = "127.0.0.1"
                    response = client.get(BASE, headers=headers)
                    assert response.status_code == status
                    assert response.headers["x-trace-id"] == trace
                    traces.append((trace, status))
        finally:
            process.terminate()
            process.wait(timeout=8)
    output = logfile.read_text(encoding="utf-8")
    for trace, status in traces:
        matching = [line for line in output.splitlines() if f"traceId={trace}" in line]
        assert len(matching) == 1 and f"status={status}" in matching[0]
        print(f"business-log-positive-control status={status} traceId={trace}")
    clean = all(value not in output for value in (*h.tokens, *SUBJECTS))
    assert clean, "business log must exclude credentials and subjects"
