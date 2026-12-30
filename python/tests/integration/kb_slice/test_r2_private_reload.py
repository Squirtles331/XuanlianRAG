"""R2独立进程的私有登记启动与重载验证。

目的：以真实HTTP确认ACL拒绝和原子替换恢复；约束：只用本次临时随机凭据、环回端口。
"""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from tests.unit.kb_slice.private_support import protect_private
from tests.unit.kb_slice.support import BASE, SUBJECTS, Harness

pytestmark = pytest.mark.integration


def test_r2_process_startup_and_live_reload(tmp_path, monkeypatch):
    """真实进程拒绝宽ACL启动，合法启动后逐请求复核替换文件。

    约束：启动轮询和进程清理有界；边界：日志不含正文、路径、主体或秘密。
    """
    h = Harness(tmp_path, monkeypatch)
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
        PYTHONPATH=str(Path(__file__).resolve().parents[3] / "src"),
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONIOENCODING="utf-8",
        INDUSTRIAL_ENVIRONMENT="dev",
        INDUSTRIAL_DATABASE_URL="sqlite:///:memory:",
        INDUSTRIAL_BROKER_URL="memory://",
        KB_DEV_ENABLED="true",
        KB_DEV_REGISTRY_PATH=str(h.registry_path),
    )
    protect_private(h.registry_path, public=True)
    failed = subprocess.run(
        [sys.executable, "-c", script], env=env, cwd=tmp_path, capture_output=True, timeout=10
    )
    assert failed.returncode != 0
    assert "开发切片配置未就绪" in failed.stderr.decode("utf-8")
    print("private-registry startup broad-acl exit=1")
    h.save()
    log = tmp_path / "runtime.log"
    with log.open("wb") as stream:
        process = subprocess.Popen(
            [sys.executable, "-c", script],
            env=env,
            cwd=tmp_path,
            stdout=stream,
            stderr=stream,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=0.5
            ) as client:
                for _ in range(40):
                    assert process.poll() is None
                    try:
                        if client.get("/healthz").status_code == 200:
                            break
                    except (httpx.ConnectError, httpx.ConnectTimeout):
                        time.sleep(0.1)
                else:
                    pytest.fail("isolated startup timeout")
                headers = dict(h.headers(), Host="127.0.0.1:8000")
                assert client.get(BASE, headers=headers).status_code == 200
                replacement = tmp_path / "replacement.json"
                replacement.write_bytes(h.registry_path.read_bytes())
                protect_private(replacement, public=True)
                replacement.replace(h.registry_path)
                denied = client.get(BASE, headers=headers)
                assert denied.status_code == 503
                assert denied.json()["code"] == "UPSTREAM_UNAVAILABLE"
                assert denied.json()["details"] == []
                h.save()
                assert client.get(BASE, headers=headers).status_code == 200
                h.data["credentials"][0]["enabled"] = False
                h.save()
                assert client.get(BASE, headers=headers).status_code == 401
                print("private-registry live statuses=200,503,200,401")
        finally:
            process.terminate()
            process.wait(timeout=8)
    output = failed.stderr.decode("utf-8") + log.read_text(encoding="utf-8")
    assert all(secret not in output for secret in (*h.tokens, *SUBJECTS, str(h.registry_path)))
