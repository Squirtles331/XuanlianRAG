"""WP-024 独立智能体运行的离线 HTTP 合同。

使用无上游凭据的应用验证请求和拒绝路径。真实任务入库、成本和执行事件
由独立的集成与端到端用例验证，离线测试不向执行端发放示例身份。
"""

import json
import logging
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.agent_runs import Body, RunReceipt
from industrial_ai.runtime.task_engine.contracts import CreateTask

pytestmark = pytest.mark.contract
_AGENT = uuid4()
_PATH = f"/api/v1/agents/{_AGENT}/runs"
_AUTH = {"Authorization": "Bearer fixture.private"}
_HEADERS = {**_AUTH, "Idempotency-Key": "private-key"}
_BODY = {
    "release_id": str(uuid4()),
    "purpose": "private-purpose",
    "input_ref": str(uuid4()),
    "input_digest": "b" * 64,
    "deadline": "2030-01-01T08:00:00.123456+08:00",
}


def _client(**kwargs):
    """准备没有业务数据库或执行适配器的应用。

    显式关闭环境文件，避免离线测试隐式使用外部凭据。
    """
    return TestClient(create_app(Settings(_env_file=None, environment="test"), **kwargs))


def _problem(response, status, code):
    """拒绝消息不得携带请求内容或凭据。

    所有鉴权和输入失败均使用服务器生成的追踪号。
    """
    assert response.status_code == status
    problem = response.json()
    assert problem["code"] == code and problem["details"] == []
    assert UUID(problem["trace_id"]) == UUID(response.headers["X-Trace-Id"])
    assert response.headers["Cache-Control"] == "no-store"
    for item in ("private", _BODY["input_ref"], _BODY["input_digest"]):
        assert item not in response.text


def test_run_contract_requires_fixed_references_and_async_receipt():
    """TC-024-POS 确认组合运行只提交固定输入和发布引用。

    认证与幂等头必需，结果仅公开任务标识、运行标识和查询地址。
    """
    schema = _client().app.openapi()
    path = schema["paths"]["/api/v1/agents/{agent_id}/runs"]
    assert set(path) == {"post"}
    operation = path["post"]
    assert operation["security"] == [{"AgentBearer": []}]
    params = {p["name"]: p for p in operation["parameters"]}
    assert set(params) == {"agent_id", "Idempotency-Key"} and all(
        p["required"] for p in params.values()
    )
    assert params["Idempotency-Key"]["schema"]["maxLength"] == 128
    models = schema["components"]["schemas"]
    request = operation["requestBody"]["content"]["application/json"]["schema"]
    model = models[request["$ref"].split("/")[-1]]
    assert model["additionalProperties"] is False
    assert set(model["required"]) == set(model["properties"]) == set(_BODY)
    assert model["properties"]["deadline"]["format"] == "date-time"
    assert model["properties"]["input_digest"]["pattern"] == "^[0-9a-f]{64}$"
    responses = operation["responses"]
    assert "200" not in responses and "201" not in responses
    receipt = responses["202"]["content"]["application/json"]["schema"]
    assert set(models[receipt["$ref"].split("/")[-1]]["properties"]) == {
        "task_id",
        "run_id",
        "status_url",
        "events_url",
    }
    for status in ("400", "401", "403", "409", "422", "429", "503"):
        error = responses[status]["content"]["application/json"]["schema"]
        assert error["$ref"].endswith("/AgentProblem")


def test_body_passes_only_path_agent_and_canonical_task_fields():
    """统一用 M09 的时间精度和字段校验规则创建任务。

    路径智能体不能由请求体覆写，带时区的输入按同一时刻归一化。
    """
    expected = CreateTask.model_validate({"agent_id": _AGENT, **_BODY})
    actual = Body.model_validate(_BODY).task(_AGENT)
    assert actual == expected
    assert actual.deadline == datetime(2030, 1, 1, microsecond=123456, tzinfo=UTC)


def test_receipt_is_bound_to_run_without_credentials_or_internal_fields():
    """回执只允许与本次运行标识对应的相对地址。

    不能意外转发上游附加信息、指向其他任务或把凭据加入订阅地址。
    """
    run = uuid4()
    status = f"/api/v1/runs/{run}"
    receipt = {
        "task_id": str(uuid4()),
        "run_id": str(run),
        "status_url": status,
        "events_url": status + "/events",
    }
    public = RunReceipt.model_validate({**receipt, "debug": "private"})
    assert public.model_dump(mode="json") == receipt
    for bad in (
        {"status_url": f"/api/v1/runs/{uuid4()}"},
        {"events_url": status + "/events?access_token=private"},
    ):
        with pytest.raises(ValidationError):
            RunReceipt.model_validate({**receipt, **bad})


@pytest.mark.parametrize(
    "extra",
    [
        "agent_id",
        "tenant_id",
        "principal_id",
        "project_id",
        "roles",
        "permissions",
        "budget_ref",
        "budget",
        "session_id",
        "session_version",
        "input",
        "strategy",
        "release_alias",
        "trace_id",
        "idempotency_key",
    ],
)
def test_implicit_client_scope_or_strategy_override_is_not_accepted(extra):
    """TC-024-NEG 拒绝替换服务端的预算、会话、授权或发布解析。

    即使客户端提交与路径相同的智能体标识，也不是合法请求体字段。
    """
    data = {**_BODY, extra: str(_AGENT) if extra == "agent_id" else "private-input"}
    _problem(_client().post(_PATH, headers=_HEADERS, json=data), 422, "MODEL_SCHEMA_INVALID")


@pytest.mark.parametrize(
    "name,value",
    [
        ("purpose", ""),
        ("purpose", " leading"),
        ("purpose", "a" * 65),
        ("purpose", "raw\nvalue"),
        ("purpose", 7),
        ("input_ref", "private"),
        ("release_id", None),
        ("release_id", "latest"),
        ("input_digest", "a" * 63),
        ("input_digest", "B" * 64),
        ("input_digest", 123),
        ("deadline", "2030-01-01T00:00:00"),
        ("deadline", 1900000000),
        ("deadline", "2030-01-01T00:00:00.1234567Z"),
        ("deadline", "0001-01-01T00:00:00+08:00"),
    ],
)
def test_invalid_inputs_are_redacted_before_identity_lookup(name, value):
    """严格检查请求中的用途、引用、摘要和明确时区的截止时间。

    异常值只触发统一的字段错误，不应退化为依赖故障。
    """
    bad = {**_BODY, name: value}
    _problem(_client().post(_PATH, headers=_HEADERS, json=bad), 422, "MODEL_SCHEMA_INVALID")


def test_missing_fields_malformed_path_and_ambiguous_request_rejected():
    """路径、参数、幂等头及请求体必须具有唯一解释。

    缺少任何运行字段时不得从别名、会话或默认策略补全。
    """
    client = _client()
    for field in _BODY:
        missing = {key: value for key, value in _BODY.items() if key != field}
        _problem(client.post(_PATH, headers=_HEADERS, json=missing), 422, "MODEL_SCHEMA_INVALID")
    _problem(
        client.post("/api/v1/agents/private/runs", headers=_HEADERS, json=_BODY),
        422,
        "MODEL_SCHEMA_INVALID",
    )
    for headers in (
        _AUTH,
        [*_HEADERS.items(), ("Idempotency-Key", "private-other")],
        {**_AUTH, "Idempotency-Key": " "},
        {**_AUTH, "Idempotency-Key": "k" * 129},
    ):
        _problem(client.post(_PATH, headers=headers, json=_BODY), 400, "MODEL_SCHEMA_INVALID")
    payload = json.dumps(_BODY)[:-1] + ',"purpose":"private"}'
    _problem(
        client.post(
            _PATH, headers={**_HEADERS, "Content-Type": "application/json"}, content=payload
        ),
        400,
        "MODEL_SCHEMA_INVALID",
    )
    _problem(
        client.post(_PATH + "?budget=private", headers=_HEADERS, json=_BODY),
        400,
        "MODEL_SCHEMA_INVALID",
    )


def test_missing_identity_or_service_does_not_create_run():
    """没有受信身份时拒绝启动，格式合法的请求也不会伪造受理结果。

    配置工厂不能代替身份验证，拒绝路径不能提前构造业务服务。
    """
    client = _client()
    _problem(client.post(_PATH, json=_BODY), 401, "AUTH_INVALID")
    _problem(
        client.post(_PATH, headers=list(_HEADERS.items()) * 2, json=_BODY), 401, "AUTH_INVALID"
    )
    _problem(client.post(_PATH, headers=_HEADERS, json=_BODY), 503, "DEPENDENCY_UNAVAILABLE")
    calls = []

    def _factory(*args):
        calls.append(args)
        raise AssertionError("不得在身份通过前创建执行器")

    forged = _client(
        agent_access=lambda _engine, _token, trace: {"trace_id": trace}, agent_runs=_factory
    )
    _problem(forged.post(_PATH, headers=_HEADERS, json=_BODY), 401, "AUTH_INVALID")
    assert not calls


def test_rejected_identity_is_resolved_once_and_never_logged(caplog):
    """解析器只接收令牌和服务端追踪号，拒绝时不记录原始凭据和业务引用。

    调用者提供的追踪标识不会替换授权与审计使用的本次追踪号。
    """
    traces = []

    def _deny(engine, token, trace):
        assert token == "fixture.private" and engine.dialect.name == "sqlite"
        traces.append(trace)
        raise DomainError(ErrorCode.REVOKED, "private-denial")

    supplied = uuid4()
    with caplog.at_level(logging.INFO, logger="industrial_ai.interfaces.agent_runs"):
        response = _client(agent_access=_deny).post(
            _PATH, headers={**_HEADERS, "X-Trace-Id": str(supplied)}, json=_BODY
        )
    _problem(response, 403, "REVOKED")
    assert traces == [UUID(response.json()["trace_id"])] and traces[0] != supplied
    messages = [
        r.getMessage() for r in caplog.records if r.name == "industrial_ai.interfaces.agent_runs"
    ]
    assert messages == [f"agent operation=submit_run status=403 trace_id={traces[0]}"]
