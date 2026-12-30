"""WP-023 快照和事件接入的离线 HTTP 契约。

所有请求都在进入流之前被拒绝，不需要对外服务或模拟执行器。
"""

import json
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings

pytestmark = pytest.mark.contract
BASE = "/api/v1/runs/"
RUN = BASE + str(uuid4())
AUTH = {"Authorization": "Bearer fixture.private"}


def _client():
    """无身份适配器时不得启动任何任务或流。

    使用空白测试配置，避免读取开发机的持久数据。
    """
    return TestClient(create_app(Settings(_env_file=None, environment="test")))


def test_event_api_and_snapshot_documentation():
    """M09-FUNC 验证 SSE 类型、快照、鉴权和恢复游标均显式公开。

    只注册查询入口，不允许通过订阅启动任务。
    """
    schema = _client().app.openapi()
    root = BASE + "{run_id}"
    for endpoint in ("/events", "/snapshot"):
        methods = schema["paths"][root + endpoint]
        assert set(methods) == {"get"}
        op = methods["get"]
        assert op["security"] == [{"AgentBearer": []}]
        assert {"400", "401", "403", "409", "422", "503"} <= op["responses"].keys()
    events = schema["paths"][root + "/events"]["get"]
    assert set(events["responses"]["200"]["content"]) == {"text/event-stream"}
    examples = events["responses"]["200"]["content"]["text/event-stream"]["examples"]
    assert examples["heartbeat"]["value"] == ": heartbeat\n\n"
    for name in ("state", "reset"):
        lines = examples[name]["value"].strip().splitlines()
        payload = json.loads(lines[-1].removeprefix("data: "))
        if name == "state":
            assert payload["event_id"] == lines[0].removeprefix("id: ")
            assert payload["type"] == "run.state" and payload["data"]["status"] == "queued"
        else:
            assert lines[0] == "event: reset.required" and payload["code"] == "RESET_REQUIRED"
    assert any(p["name"] == "Last-Event-ID" and p["in"] == "header" for p in events["parameters"])
    snapshot = schema["paths"][root + "/snapshot"]["get"]["responses"]["200"]
    assert snapshot["content"]["application/json"]["schema"]["$ref"].endswith("/RunSnapshot")
    assert set(schema["components"]["schemas"]["RunSnapshot"]["properties"]) == {"run", "cursor"}


@pytest.mark.parametrize("path", ["/events", "/snapshot"])
def test_stream_routes_require_one_bearer_and_no_query_credentials(path):
    """敏感请求仅允许经受信身份解析器访问。

    请求中的伪造主体、URL 凭据或重复授权头不会进入业务访问路径。
    """
    client = _client()
    for query, headers, status in [
        ("", {}, 401),
        ("", list(AUTH.items()) * 2, 401),
        ("?access_token=private", AUTH, 400),
        ("", AUTH, 503),
    ]:
        result = client.get(RUN + path + query, headers=headers)
        assert result.status_code == status
        assert UUID(result.json()["trace_id"]) == UUID(result.headers["X-Trace-Id"])
        assert "private" not in result.text and result.headers["Cache-Control"] == "no-store"
    assert client.post(RUN + path, headers=AUTH).status_code == 405


def test_invalid_cursor_rejected_before_stream_headers():
    """异常或重复游标返回统一问题结构，不能开始流式响应。

    格式错误和原始游标文本不作为异常详情返回。
    """
    client = _client()
    good = str(uuid4()) + ":1"
    for cursors in (["private"], [good, good], [""], [str(uuid4()) + ":-1"]):
        headers = [*AUTH.items(), *(("Last-Event-ID", c) for c in cursors)]
        result = client.get(RUN + "/events", headers=headers)
        assert result.status_code == 400 and "private" not in result.text
        assert result.json()["code"] == "MODEL_SCHEMA_INVALID"
