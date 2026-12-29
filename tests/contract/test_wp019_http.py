"""WP-019 智能体注册 HTTP 契约的离线负例。

只使用无业务表的本地测试配置。拒绝路径不得依赖真实身份、测试放行或客户资料，
成功写入与授权后的查询由独立 PostgreSQL 集成轨证明。
"""

import logging
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail

pytestmark = pytest.mark.contract
BASE = "/api/v1/agents"
REF = str(uuid4())
HEADERS = {"Authorization": "Bearer fixture.only"}


def _client(access=None) -> TestClient:
    """装配本地默认关闭的注册表入口。

    传入解析器只用于故障、无效返回和拒绝路径，绝不发放测试权限。
    """
    return TestClient(create_app(Settings(_env_file=None, environment="test"), agent_access=access))


def _problem(response, status: int, code: str) -> None:
    """核对通用问题结构和服务端生成的追踪标识。

    错误信息不得反射凭据、正文、数据库异常或私有字段。
    """
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"code", "message", "trace_id", "retryable", "details"}
    assert body["code"] == code and body["details"] == []
    assert isinstance(body["retryable"], bool) and body["message"]
    assert UUID(body["trace_id"]) == UUID(response.headers["X-Trace-Id"])
    assert response.headers["Cache-Control"] == "no-store"
    for value in ("fixture.only", "private-value", "private-path"):
        assert value not in response.text


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Basic fixture.only"},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer a b"},
        {"X-Tenant-Id": REF, "X-User-Id": REF},
        [("Authorization", "Bearer first"), ("Authorization", "Bearer second")],
    ],
)
def test_only_single_bearer_credential_is_accepted(headers) -> None:
    """M05-EDGE 不接受客户端自报身份、空凭据或歧义请求。

    即使没有配置上游身份服务，缺失凭据也先返回未认证。
    """
    response = _client().get(BASE, headers=headers)
    _problem(response, 401, "AUTH_INVALID")
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_missing_issuer_and_wrong_resolver_type_cannot_grant_access() -> None:
    """M05-EDGE 缺少身份依赖或返回自报身份时禁止继续操作。

    无法解析凭据不能隐式启用离线模式。
    """
    _problem(_client().get(BASE, headers=HEADERS), 503, "DEPENDENCY_UNAVAILABLE")
    wrong = _client(lambda _engine, _token, trace: {"trace_id": trace, "roles": ["admin"]})
    _problem(wrong.get(BASE, headers=HEADERS), 401, "AUTH_INVALID")


@pytest.mark.parametrize(
    "code,status",
    [
        (ErrorCode.AUTH_INVALID, 401),
        (ErrorCode.ACL_DENIED, 403),
        (ErrorCode.REVOKED, 403),
        (ErrorCode.VERSION_CONFLICT, 409),
        (ErrorCode.DEPENDENCY_UNAVAILABLE, 503),
    ],
)
def test_boundaries_reject_without_leaking_payload(code: ErrorCode, status: int) -> None:
    """TC-019-NEG 将分类错误映射到固定状态与脱敏文案。

    服务端生成追踪号，身份解析器只收到令牌内容与新号。
    """
    traces = []

    def _deny(engine, token, trace):
        assert engine.dialect.name == "sqlite" and token == "fixture.only"
        traces.append(trace)
        raise DomainError(code, "private-path", [ErrorDetail(type="raw", message="private-value")])

    client = _client(_deny)
    for _ in range(2):
        response = client.get(BASE, headers={**HEADERS, "X-Trace-Id": REF})
        _problem(response, status, code.value)
        assert str(traces[-1]) == response.json()["trace_id"]
    assert len(set(traces)) == 2 and UUID(REF) not in traces


def test_unknown_error_is_redacted() -> None:
    """解析器的内部错误不得暴露凭据或堆栈。

    不允许失败后构造匿名主体重试。
    """

    def _failed(_engine, token, _trace):
        raise RuntimeError("private-path " + token)

    _problem(_client(_failed).get(BASE, headers=HEADERS), 503, "DEPENDENCY_UNAVAILABLE")


@pytest.mark.parametrize(
    "path",
    [
        "",
        f"/{REF}/revisions",
        f"/{REF}/releases",
        f"/{REF}/retire",
    ],
)
def test_all_writes_require_one_idempotency_key(path: str) -> None:
    """所有修改操作必须携带唯一一项幂等键。

    拒绝缺失、重复或仅空白的幂等键，不进入服务层。
    """
    client = _client()
    for keys in ([], [" "], ["first", "second"]):
        headers = list(HEADERS.items()) + [("Idempotency-Key", key) for key in keys]
        response = client.post(BASE + path, headers=headers, json={"label": "private-value"})
        _problem(response, 400, "MODEL_SCHEMA_INVALID")


@pytest.mark.parametrize(
    "path",
    [
        "?limit=0",
        "?limit=101",
        "?cursor=private-value",
        f"/{REF}/resolve",
        f"/private-value/revisions/{REF}",
        f"/{REF}/resolve?purpose=qa&release_id=private-value",
        "?query=%20",
    ],
)
def test_query_and_path_validation_are_redacted(path: str) -> None:
    """分页、路径和必需用途的校验错误均采用脱敏问题结构。

    不把 FastAPI 的原始输入或字段枚举回显给客户端。
    """
    _problem(_client().get(BASE + path, headers=HEADERS), 422, "MODEL_SCHEMA_INVALID")


def test_json_and_unknown_fields_are_rejected() -> None:
    """拒绝不完整 JSON、伪造身份字段及歧义查询。

    失败后不得把解析器内部错误或输入片段写入响应。
    """
    client = _client()
    headers = {**HEADERS, "Content-Type": "application/json", "Idempotency-Key": "fixture-019"}
    _problem(
        client.post(BASE, headers=headers, content='{"private-value":'), 400, "MODEL_SCHEMA_INVALID"
    )
    _problem(
        client.post(BASE, headers=headers, json={"tenant_id": "private-value"}),
        422,
        "MODEL_SCHEMA_INVALID",
    )
    for query in ("?limit=1&limit=2", "?tenant=private-value", "?access_token=private-value"):
        _problem(client.get(BASE + query, headers=HEADERS), 400, "MODEL_SCHEMA_INVALID")


def test_agent_openapi_and_nonmutating_revision_contract() -> None:
    """M05-FUNC 检查请求模型、认证方式与写操作的幂等键声明。

    修订通过追加产生。WP-024 只增加独立运行提交，尚未实现的调试入口仍不公开。
    """
    schema = _client().app.openapi()
    paths = {
        path[len(BASE) :]: methods
        for path, methods in schema["paths"].items()
        if path.startswith(BASE)
    }
    assert {path: set(methods) for path, methods in paths.items()} == {
        "": {"get", "post"},
        "/{agent_id}/revisions": {"post"},
        "/{agent_id}/revisions/{revision_id}": {"get"},
        "/{agent_id}/revisions/{revision_id}/validate": {"post"},
        "/{agent_id}/releases": {"get", "post"},
        "/{agent_id}/resolve": {"get"},
        "/{agent_id}/retire": {"post"},
        "/{agent_id}/runs": {"post"},
    }
    assert {p["name"] for p in paths[""]["get"]["parameters"]} == {"cursor", "limit", "query"}
    fields = {
        "AgentSummary": {
            "agent_id",
            "agent_key",
            "name",
            "owner_id",
            "visibility",
            "status",
            "row_version",
        },
        "AgentPage": {"items", "next_cursor"},
        "RevisionSummary": {"agent_id", "revision_id", "version", "digest", "row_version"},
        "RevisionDetail": {"definition"},
        "RevisionValidation": {"valid", "manifest"},
        "ReleaseBinding": {
            "agent_id",
            "release_id",
            "manifest_id",
            "revision_id",
            "purpose",
            "scope_type",
            "scope_id",
            "traffic_weight",
        },
        "ReleaseHistory": {"items"},
        "ResolvedAgent": {"version", "digest", "definition"},
        "RunReceipt": {"task_id", "run_id", "status_url", "events_url"},
    }
    success_models = set()
    for path, methods in paths.items():
        for method, spec in methods.items():
            assert spec["security"]
            status = (
                "201"
                if method == "post"
                and path in {"", "/{agent_id}/revisions", "/{agent_id}/releases"}
                else "200"
            )
            if path == "/{agent_id}/runs":
                status = "202"
            response = spec["responses"][status]["content"]["application/json"]["schema"]
            model = response["$ref"].split("/")[-1]
            success_models.add(model)
            properties = schema["components"]["schemas"][model]["properties"]
            assert fields[model].issubset(properties)
            for error in ("400", "401", "403", "409", "422", "503"):
                problem = spec["responses"][error]["content"]["application/json"]["schema"]
                assert problem["$ref"].endswith("/AgentProblem")
            if method == "post" and not path.endswith("/validate"):
                assert spec["requestBody"]["required"]
                request = spec["requestBody"]["content"]["application/json"]["schema"]
                dto = schema["components"]["schemas"][request["$ref"].split("/")[-1]]
                assert dto["required"] and dto["additionalProperties"] is False
                assert any(
                    p["name"] == "Idempotency-Key" and p["required"] for p in spec["parameters"]
                )
    assert success_models == set(fields)


@pytest.mark.parametrize(
    "suffix,body",
    [
        ("", {"agent_key": "qa", "name": "测试智能体"}),
        (f"/{REF}/retire", {"expected_revision": 1}),
        (f"/{REF}/releases", {"revision_id": REF, "manifest_id": REF, "purpose": "qa"}),
        (
            f"/{REF}/revisions",
            {
                "expected_revision": 0,
                "definition": {
                    "type": "configured",
                    "role_key": "consultant",
                    "execution_strategy": "qa",
                    "input_schema": {"type": "object"},
                    "output_schema": {"type": "object"},
                    "prompt_ref": {"resource_key": "prompt", "version": "1"},
                    "model_profile_ref": {"resource_key": "llm", "version": "1"},
                },
            },
        ),
        (f"/{REF}/revisions/{REF}/validate", None),
    ],
)
def test_valid_body_still_requires_trusted_identity(suffix: str, body: dict | None) -> None:
    """正向字段必须能通过 FastAPI 校验，但无可信身份时无法写入。

    使用真实请求体验证 UUID 反序列化和幂等头，不依赖后端测试放行。
    """
    headers = HEADERS if body is None else {**HEADERS, "Idempotency-Key": "sample-1"}
    response = _client().post(BASE + suffix, headers=headers, json=body)
    _problem(response, 503, "DEPENDENCY_UNAVAILABLE")


def test_duplicate_json_keys_and_nonstandard_numbers_fail_closed() -> None:
    """歧义字段或非标准 JSON 数字需返回统一格式错误。

    解析失败不能把前一个值或最后一个值作为真实请求继续执行。
    """
    headers = {**HEADERS, "Content-Type": "application/json", "Idempotency-Key": "fixture-019"}
    client = _client()
    for payload in ('{"name":"a","name":"b"}', '{"name":NaN}', '{"name":Infinity}'):
        _problem(client.post(BASE, headers=headers, content=payload), 400, "MODEL_SCHEMA_INVALID")


def test_access_log_has_only_server_operation_status_and_trace(caplog) -> None:
    """M05-EDGE 查询条件和身份令牌均不能出现在智能体操作日志中。

    只检查服务端记录，测试客户端产生的本地请求日志与此断言无关。
    """
    name = "industrial_ai.interfaces.agents"
    with caplog.at_level(logging.INFO, logger=name):
        response = _client().get(BASE, params={"query": "private-value"}, headers=HEADERS)
    _problem(response, 503, "DEPENDENCY_UNAVAILABLE")
    messages = [record.getMessage() for record in caplog.records if record.name == name]
    trace = response.headers["X-Trace-Id"]
    assert messages == [f"agent operation=list_agents status=503 trace_id={trace}"]
