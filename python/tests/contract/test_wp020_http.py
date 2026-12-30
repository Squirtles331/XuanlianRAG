"""WP-020 任务查询与状态控制的 HTTP 合同回归。

使用无业务表的离线应用验证入口和错误结构。实际状态、权限、并发及回执
由 PostgreSQL 集成轨验证，不能用路由测试代替。
"""

import logging
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.contracts.errors import DomainError, ErrorCode

pytestmark = pytest.mark.contract
TASKS = "/api/v1/tasks"
RUNS = "/api/v1/runs"
RUN = f"{RUNS}/{uuid4()}"
READS = (TASKS, RUN, RUN + "/steps", RUN + "/children")
CONTROLS = ("pause", "resume", "cancel", "retry")
AUTH = {"Authorization": "Bearer task.fixture"}
WRITE = {**AUTH, "Idempotency-Key": "task-control-1"}


def _client(access=None) -> TestClient:
    """创建无上游凭据的应用。

    解析器只用于证明拒绝分支，不向调用者发放任何权限。
    """
    return TestClient(create_app(Settings(_env_file=None, environment="test"), agent_access=access))


def _problem(response, status: int, code: str) -> None:
    """核对服务端生成的追踪号和脱敏结构。

    异常参数、请求原文与身份凭据均不能进入响应。
    """
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"code", "trace_id", "message", "details", "retryable"}
    assert body["code"] == code and body["details"] == []
    assert body["message"] and isinstance(body["retryable"], bool)
    assert UUID(body["trace_id"]) == UUID(response.headers["X-Trace-Id"])
    assert response.headers["Cache-Control"] == "no-store"
    for marker in ("private-input", "task.fixture", "private-path", "task-control-1"):
        assert marker not in response.text


def test_task_api_documents_read_and_control_only() -> None:
    """TC-020-POS 验证八个入口及其成功、错误和认证契约。

    明确只有重试返回异步回执，不提供外部任务创建或公开运行入口。
    """
    schema = _client().app.openapi()
    run_path = RUNS + "/{run_id}"
    expected = {
        TASKS: ("get", "200", "RunPage"),
        run_path: ("get", "200", "RunDetail"),
        run_path + "/steps": ("get", "200", "StepPage"),
        run_path + "/children": ("get", "200", "RunPage"),
        **{run_path + "/" + name: ("post", "200", "RunDetail") for name in CONTROLS},
        run_path + "/retry": ("post", "202", "RetryReceipt"),
    }
    assert RUNS not in schema["paths"]
    for path, (method, status, model) in expected.items():
        routes = schema["paths"][path]
        assert set(routes) == {method}
        spec = routes[method]
        assert spec["security"] == [{"AgentBearer": []}]
        responses = spec["responses"]
        assert responses[status]["content"]["application/json"]["schema"]["$ref"].endswith(
            "/" + model
        )
        for error in ("400", "401", "403", "409", "422", "503"):
            problem = responses[error]["content"]["application/json"]["schema"]
            assert problem["$ref"].endswith("/TaskProblem")
        fields = {p["name"]: p for p in spec.get("parameters", [])}
        if method == "post":
            assert fields["Idempotency-Key"]["required"]
            request = spec["requestBody"]["content"]["application/json"]["schema"]
            assert request["$ref"].endswith("/ControlRun")
        elif model.endswith("Page"):
            assert fields["limit"]["schema"]["maximum"] == 100
            assert "cursor" in fields
    models = schema["components"]["schemas"]
    assert set(models["RunDetail"]["properties"]) == {
        "task_id",
        "run_id",
        "root_run_id",
        "parent_run_id",
        "release_id",
        "status",
        "row_version",
        "trace_id",
        "deadline",
        "terminal_at",
        "error_code",
        "retry_of",
    }
    assert set(models["StepDetail"]["properties"]) == {
        "step_id",
        "node_id",
        "occurrence",
        "status",
        "attempts",
        "receipts",
        "input_ref",
        "output_ref",
    }
    assert set(models["RetryReceipt"]["properties"]) == {
        "task_id",
        "run_id",
        "status_url",
        "events_url",
    }
    for page in ("RunPage", "StepPage"):
        assert set(models[page]["properties"]) == {"items", "next_cursor"}


def test_creation_is_not_public() -> None:
    """内部任务创建暂时没有公开入口。

    不能通过任务列表写入数据或绕过智能体及预算校验。
    """
    client = _client()
    assert client.post(TASKS, headers=WRITE, json={}).status_code == 405
    assert client.post(RUNS, headers=WRITE, json={}).status_code == 404
    assert client.post(RUN + "/transition", headers=WRITE, json={}).status_code == 404


def test_run_id_and_control_scope_are_checked_before_lookup() -> None:
    """拒绝非法路径标识和越界参数。

    读取路径不能携带请求体，控制操作不能用查询字段指定新的任务主体。
    """
    client = _client()
    bad = RUNS + "/private-input"
    _problem(client.get(bad, headers=AUTH), 422, "MODEL_SCHEMA_INVALID")
    _problem(
        client.post(bad + "/retry", headers=WRITE, json={"expected_revision": 1}),
        422,
        "MODEL_SCHEMA_INVALID",
    )
    _problem(
        client.request("GET", RUN, headers=AUTH, json={"owner_id": "private-input"}),
        400,
        "MODEL_SCHEMA_INVALID",
    )
    _problem(
        client.post(
            RUN + "/retry?owner_id=private-input", headers=WRITE, json={"expected_revision": 1}
        ),
        400,
        "MODEL_SCHEMA_INVALID",
    )


@pytest.mark.parametrize("path", READS)
def test_task_queries_require_one_verified_credential(path: str) -> None:
    """TC-020-NEG 禁止重复凭据或自报身份。

    合法格式的 Bearer 也不能在缺少上游解析器时获取数据。
    """
    client = _client()
    response = client.get(path, headers={"X-Tenant-Id": str(uuid4())})
    _problem(response, 401, "AUTH_INVALID")
    assert response.headers["WWW-Authenticate"] == "Bearer"
    _problem(client.get(path, headers=list(AUTH.items()) * 2), 401, "AUTH_INVALID")
    _problem(client.get(path, headers=AUTH), 503, "DEPENDENCY_UNAVAILABLE")


@pytest.mark.parametrize("path", (TASKS, RUN + "/steps", RUN + "/children"))
def test_pagination_rejects_unknown_duplicate_or_invalid_fields(path: str) -> None:
    """拒绝语义不明确的分页或额外身份字段。

    合同使用 UUID 游标和有上限的正整数页长。
    """
    client = _client()
    for query, status in [
        ("?limit=0", 422),
        ("?limit=101", 422),
        ("?cursor=private-input", 422),
        ("?limit=3&limit=4", 400),
        ("?owner_id=private-input", 400),
    ]:
        _problem(client.get(path + query, headers=AUTH), status, "MODEL_SCHEMA_INVALID")


@pytest.mark.parametrize("operation", CONTROLS)
def test_control_requires_revision_and_idempotency_key(operation: str) -> None:
    """四种控制动作使用一致的 CAS、幂等键和输入约束。

    不能通过额外状态字段直接改写权威状态，也不接受模糊类型。
    """
    path = RUN + "/" + operation
    valid = {"expected_revision": 1}
    client = _client()
    _problem(client.post(path, json=valid), 401, "AUTH_INVALID")
    for headers in (
        AUTH,
        [*WRITE.items(), ("Idempotency-Key", "another")],
        {**AUTH, "Idempotency-Key": " "},
        {**AUTH, "Idempotency-Key": "a" * 129},
    ):
        _problem(client.post(path, headers=headers, json=valid), 400, "MODEL_SCHEMA_INVALID")
    for data in (
        {},
        {"expected_revision": True},
        {"expected_revision": "1"},
        {"expected_revision": 0},
        {**valid, "status": "private-input"},
    ):
        _problem(client.post(path, headers=WRITE, json=data), 422, "MODEL_SCHEMA_INVALID")
    _problem(
        client.post(
            path,
            headers={**WRITE, "Content-Type": "application/json"},
            content='{"expected_revision":1,"expected_revision":2}',
        ),
        400,
        "MODEL_SCHEMA_INVALID",
    )
    _problem(client.post(path, headers=WRITE, json=valid), 503, "DEPENDENCY_UNAVAILABLE")


def test_resolver_must_return_a_trusted_context() -> None:
    """拒绝伪造的角色和追踪信息。

    解析器返回普通字典或抛出异常时，不允许调用任何任务服务。
    """
    forged = _client(lambda _engine, _token, trace: {"trace_id": trace, "roles": ["admin"]})
    _problem(forged.get(RUN, headers=AUTH), 401, "AUTH_INVALID")

    def _unavailable(_engine, token, _trace):
        raise RuntimeError("private-path " + token)

    client = _client(_unavailable)
    _problem(
        client.post(RUN + "/cancel", headers=WRITE, json={"expected_revision": 1}),
        503,
        "DEPENDENCY_UNAVAILABLE",
    )


def test_authentication_errors_do_not_leak_tokens_or_client_trace(caplog) -> None:
    """验证智能体与任务共享同一个服务端认证入口。

    追踪号每次生成，拒绝消息及日志均不携带令牌或内部异常参数。
    """
    traces = []

    def _deny(_engine, token, trace):
        assert token == "task.fixture"
        traces.append(trace)
        raise DomainError(ErrorCode.REVOKED, "private-path")

    client = _client(_deny)
    supplied = uuid4()
    logger = "industrial_ai.interfaces.tasks"
    with caplog.at_level(logging.INFO, logger=logger):
        for path in (RUN, "/api/v1/agents"):
            response = client.get(path, headers={**AUTH, "X-Trace-Id": str(supplied)})
            _problem(response, 403, "REVOKED")
            assert traces[-1] == UUID(response.json()["trace_id"])
    assert len(set(traces)) == 2 and supplied not in traces
    assert [r.getMessage() for r in caplog.records if r.name == logger] == [
        f"task operation=get_run status=403 trace_id={traces[0]}"
    ]
