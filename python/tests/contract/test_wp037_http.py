"""WP-037 资料目录 HTTP 的离线契约及访问边界。

使用无业务表的应用验证公开协议，绝不为测试绕开真实签名检查。
授权后的资料存取、发布和审计另由 PostgreSQL 集成轨核验。
"""

import json
import logging
from collections.abc import AsyncIterator
from typing import Never, cast
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient, Response
from pydantic import ValidationError
from pydantic_settings import SettingsConfigDict
from sqlalchemy import Engine

from industrial_ai.bootstrap.agents import AgentAccess
from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import (
    TEST_ONLY_BROKER_URL,
    TEST_ONLY_DATABASE_URL,
    Environment,
    Settings,
)
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.contracts import (
    AddVersion,
    CreateSpace,
    ShareSpace,
    Upload,
    VersionCommand,
)

pytestmark = pytest.mark.contract
_SPACES = "/api/v1/knowledge-spaces"
_UPLOADS = "/api/v1/documents/uploads"
_DOC = "/api/v1/documents/{document_id}"
_VERSION = _DOC + "/versions/{version_id}"
_BIND = _SPACES + "/{space_id}/bindings"
_IDS = {"space_id": str(uuid4()), "document_id": str(uuid4()), "version_id": str(uuid4())}
_AUTH = {"Authorization": "Bearer private.fixture"}
_HEADERS = {**_AUTH, "Idempotency-Key": "private-command", "Content-Type": "application/json"}
_FILE = {
    "filename": "private.txt",
    "media_type": "text/plain",
    "source_ref": str(uuid4()),
    "content_base64": "5L2g5aW9",
}
_UPLOAD = {**_FILE, "space_id": _IDS["space_id"]}
_ACTION = {"version_id": _IDS["version_id"], "expected_revision": 1}
_SCOPE = {"name": "private-space", "kind": "personal"}
_SHARE = {"subject_id": str(uuid4()), "active": True, "expected_revision": 1}


class _OfflineSettings(Settings):
    """关闭离线测试对环境配置文件的读取。

    测试套件显式使用内存数据库及消息服务。
    """

    model_config = SettingsConfigDict(env_file=None)


def _settings() -> Settings:
    """为每个应用建立隔离配置。

    显式传入的值优先于主机上的集成测试环境变量。
    """
    return _OfflineSettings(
        environment=Environment.TEST,
        database_url=TEST_ONLY_DATABASE_URL,
        broker_url=TEST_ONLY_BROKER_URL,
    )


def _client(access: AgentAccess | None = None) -> TestClient:
    """构建隔离应用，避免环境变量触发真实存储依赖。

    可指定仅用于拒绝验证的入口解析器。
    """
    return TestClient(create_app(_settings(), agent_access=access))


def _problem(response: Response, status: int, code: str) -> None:
    """逐项验证脱敏错误合同和不可缓存响应头。

    无论校验在哪一步失败，都不应回显名称、原文、凭据或资源标识。
    """
    assert response.status_code == status
    error = response.json()
    assert set(error) == {"code", "message", "trace_id", "retryable", "details"}
    assert error["code"] == code and error["details"] == []
    assert UUID(error["trace_id"]) == UUID(response.headers["X-Trace-Id"])
    assert response.headers["Cache-Control"] == "no-store"
    for sensitive in ("private", _FILE["content_base64"], _FILE["source_ref"], *_IDS.values()):
        assert sensitive not in response.text


@pytest.mark.parametrize("kind", ["public", "enterprise", "project", "personal", "agent"])
def test_space_commands_bind_only_agent_spaces(kind: str) -> None:
    """M11-FUNC 五种空间允许显式声明的范围，只有智能体空间需要额外绑定。

    项目编号由服务端会话提供，任何范围都不能接受客户端指定的项目。
    """
    target = uuid4()
    fields = {"name": "资料空间", "kind": kind}
    valid = {**fields, "agent_id": target if kind == "agent" else None}
    command = CreateSpace.model_validate(valid)
    assert CreateSpace.model_validate_json(command.model_dump_json()) == command
    with pytest.raises(ValidationError):
        CreateSpace.model_validate({**fields, "agent_id": None if kind == "agent" else target})
    with pytest.raises(ValidationError):
        CreateSpace.model_validate({**valid, "project_id": uuid4()})


def test_invalid_names_and_untrusted_fields_are_rejected() -> None:
    """TC-037-NEG 目录名称须规范，可信标识与审批状态不接收客户端赋值。

    共享决策要求明确的布尔值，禁止将字符串自动转换为授权。
    """
    for name in ("", " 首部空白", "尾部空白 ", "换\n行", "资" * 129):
        with pytest.raises(ValidationError):
            CreateSpace.model_validate({**_SCOPE, "name": name})
    for field in ("blob_id", "tenant_id", "owner_id", "source_path", "classification", "digest"):
        with pytest.raises(ValidationError):
            Upload.model_validate({**_UPLOAD, field: "private"})
    for field in ("approved", "verified", "clean", "generation_id", "approval_id"):
        with pytest.raises(ValidationError):
            VersionCommand.model_validate({**_ACTION, field: True})
    for active in ("true", 1, None):
        with pytest.raises(ValidationError):
            ShareSpace.model_validate({**_SHARE, "active": active})


def test_originals_require_canonical_base64() -> None:
    """TC-037-POS 和 TC-037-NEG 两类上传命令共享严格的原件解码约束。

    验证格式错误、额外空白和未归零的填充位，不允许多种编码映射到同一字节。
    """
    for model, fields in ((Upload, _UPLOAD), (AddVersion, {**_FILE, "expected_revision": 1})):
        command = model.model_validate(fields)
        assert command.decode() == "你好".encode()
        assert _FILE["content_base64"] not in repr(command)
        assert model.model_validate({**fields, "content_base64": "Zg=="}).decode() == b"f"
        for encoded in ("????", "Zg==\n", "Zh==", "中文原件"):
            invalid = model.model_validate({**fields, "content_base64": encoded})
            with pytest.raises(DomainError) as exc:
                invalid.decode()
            assert exc.value.code == ErrorCode.DOC_CORRUPT


def test_all_revision_commands_require_positive_int64() -> None:
    """M11-EDGE 并发命令必须指定明确的正整数修订号。

    严禁隐式使用当前版本，数据库有符号整数边界和 JSON 输入类型保持一致。
    """
    for model, fields in ((VersionCommand, _ACTION), (AddVersion, _FILE), (ShareSpace, _SHARE)):
        with pytest.raises(ValidationError):
            model.model_validate(
                {key: value for key, value in fields.items() if key != "expected_revision"}
            )
        for good in (1, 2**63 - 1):
            body = {**fields, "expected_revision": good}
            assert model.model_validate_json(json.dumps(body)).expected_revision == good
        for invalid in (True, 0, -1, 2**63, "1", 1.0, None):
            with pytest.raises(ValidationError):
                model.model_validate({**fields, "expected_revision": invalid})


def test_knowledge_openapi_exposes_only_protected_catalog_actions() -> None:
    """M11-FUNC 核对同步操作、批次进度、分页、命令和受保护二进制下载。

    客户端没有直接提交身份、扫描结论或索引就绪标识的字段。
    """
    app = create_app(_settings())
    spec = app.openapi()
    operations = {
        (path, method): operation
        for path, methods in spec["paths"].items()
        if path.startswith((_SPACES, "/api/v1/documents"))
        for method, operation in methods.items()
    }
    expected = {
        (_SPACES, "get"): (None, "200", "SpacePage"),
        (_SPACES, "post"): ("CreateSpace", "201", "KnowledgeSpace"),
        (_BIND, "post"): ("ShareSpace", "200", "Binding"),
        (_UPLOADS, "post"): ("Upload", "201", "DocumentVersion"),
        ("/api/v1/documents/progress", "get"): (None, "200", "BatchProgress"),
        (_DOC + "/versions", "post"): ("AddVersion", "201", "DocumentVersion"),
        (_DOC + "/process", "post"): ("VersionCommand", "200", "DocumentVersion"),
        (_DOC + "/publish", "post"): ("VersionCommand", "200", "DocumentVersion"),
        (_DOC + "/reindex", "post"): ("ReindexCommand", "200", "DocumentVersion"),
        (_DOC + "/revoke", "post"): ("VersionCommand", "200", "DocumentVersion"),
        (_DOC + "/quality", "get"): (None, "200", "ParseQuality"),
        (_DOC + "/chunks", "get"): (None, "200", "ChunkPage"),
        (_DOC + "/cleaning", "get"): (None, "200", "QualityReport"),
        (_DOC + "/cleaning/changes/{index}", "get"): (None, "200", "FieldComparison"),
        (_DOC + "/cleaning/review", "post"): ("ReviewCommand", "200", "QualityReport"),
        (_DOC, "delete"): ("VersionCommand", "200", "DocumentVersion"),
        (_VERSION, "get"): (None, "200", "DocumentVersion"),
        (_VERSION + "/content", "get"): (None, "200", None),
    }
    assert set(operations) == set(expected)
    params = operations[_SPACES, "get"]["parameters"]
    assert {p["name"] for p in params} == {"limit", "cursor"}
    for key, (command, status, result) in expected.items():
        operation = operations[key]
        assert operation["security"] == [{"AgentBearer": []}]
        if command:
            headers = [p for p in operation["parameters"] if p["in"] == "header"]
            assert len(headers) == 1 and headers[0]["name"] == "Idempotency-Key"
            assert headers[0]["required"] and headers[0]["schema"]["maxLength"] == 128
            schema = operation["requestBody"]["content"]["application/json"]["schema"]
            assert schema["$ref"].endswith("/" + command)
            model = spec["components"]["schemas"][command]
            assert model["additionalProperties"] is False
            assert set(model["properties"]).isdisjoint(
                {"tenant_id", "owner_id", "classification", "state", "generation_id", "approved"}
            )
        responses = operation["responses"]
        assert set(responses) == {status, "400", "401", "403", "409", "422", "429", "503"}
        for error_status in responses.keys() - {status}:
            error = responses[error_status]["content"]["application/json"]["schema"]
            assert error["$ref"].endswith("/ApiProblem")
        content = responses[status]["content"]
        if result:
            assert content["application/json"]["schema"]["$ref"].endswith("/" + result)
        else:
            assert set(content) == {"application/octet-stream"}
            assert content["application/octet-stream"]["schema"]["format"] == "binary"
    fields = spec["components"]["schemas"]["DocumentVersion"]["properties"]
    assert set(fields).isdisjoint({"blob_id", "digest", "path", "content_base64"})


@pytest.mark.parametrize(
    "method,path,data",
    [
        ("GET", _SPACES, None),
        ("GET", "/api/v1/documents/progress?version_ids={version_id}", None),
        ("GET", _DOC + "/quality?version_id={version_id}", None),
        ("GET", _DOC + "/chunks?version_id={version_id}", None),
        ("GET", _DOC + "/cleaning?version_id={version_id}", None),
        ("GET", _DOC + "/cleaning/changes/1?version_id={version_id}&clean_id={version_id}", None),
        (
            "POST",
            _DOC + "/cleaning/review",
            {"version_id": _IDS["version_id"], "clean_id": str(uuid4()), "decision": "acknowledge"},
        ),
        ("GET", _VERSION, None),
        ("GET", _VERSION + "/content", None),
        ("POST", _SPACES, _SCOPE),
        ("POST", _BIND, _SHARE),
        ("POST", _UPLOADS, _UPLOAD),
        ("POST", _DOC + "/versions", {**_FILE, "expected_revision": 1}),
        ("POST", _DOC + "/process", _ACTION),
        ("POST", _DOC + "/publish", _ACTION),
        ("POST", _DOC + "/reindex", {**_ACTION, "target_generation_id": str(uuid4())}),
        ("POST", _DOC + "/revoke", _ACTION),
        ("DELETE", _DOC, _ACTION),
    ],
)
def test_knowledge_commands_fail_closed(
    method: str, path: str, data: dict[str, object] | None
) -> None:
    """M11-EDGE 验证每个操作都需要可信凭据和服务端依赖。

    所有状态变更必须提供幂等键，不接受客户端透传可信字段。
    """
    client = _client()
    url = path.format(**_IDS)
    _problem(client.request(method, url, json=data), 401, "AUTH_INVALID")
    _problem(
        client.request(method, url, headers=_HEADERS, json=data), 503, "DEPENDENCY_UNAVAILABLE"
    )
    if data:
        _problem(client.request(method, url, headers=_AUTH, json=data), 400, "MODEL_SCHEMA_INVALID")
        forged = {**data, "tenant_id": str(uuid4()), "state": "PUBLISHED"}
        _problem(
            client.request(method, url, headers=_HEADERS, json=forged), 422, "MODEL_SCHEMA_INVALID"
        )


def test_unverified_context_and_revocation_cannot_reach_catalog(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """未验签对象及已撤销的凭据不得触发资料操作。

    包括错误路径在内，日志只暴露操作名、状态和服务器生成的追踪号。
    """
    # 刻意注入返回普通字典的错误解析器，确保运行时不依赖静态类型放行。
    forged = cast(AgentAccess, lambda _engine, _token, trace: {"trace_id": trace})
    client = _client(forged)
    # 两次请求的日志均须逐条核对，不能依赖上一个用例留下的全局日志级别。
    logger = "industrial_ai.interfaces.knowledge"
    with caplog.at_level(logging.INFO, logger=logger):
        invalid = client.get(_SPACES, headers=_AUTH)
    _problem(invalid, 401, "AUTH_INVALID")
    traces: list[UUID] = []

    def _reject(_engine: Engine, token: str, trace: UUID) -> Never:
        """记录解析器收到的本次追踪号，并模拟撤销拒绝。

        特意在异常中包含敏感参数以验证脱敏。
        """
        traces.append(trace)
        raise DomainError(ErrorCode.REVOKED, token)

    supplied = str(uuid4())
    with caplog.at_level(logging.INFO, logger=logger):
        response = _client(_reject).post(
            _UPLOADS, headers={**_HEADERS, "X-Trace-Id": supplied}, json=_UPLOAD
        )
    _problem(response, 403, "REVOKED")
    assert traces == [UUID(response.json()["trace_id"])] and str(traces[0]) != supplied
    records = [r.getMessage() for r in caplog.records if r.name == logger]
    assert records == [
        f"knowledge operation=list_spaces status=401 trace_id={invalid.json()['trace_id']}",
        f"knowledge operation=upload status=403 trace_id={traces[0]}",
    ]


def test_metadata_limit_headers_and_request_ambiguity() -> None:
    """TC-037-NEG 检查元数据的大小约束以及请求歧义。

    同时覆盖重复头、重复字段、长度不一致和未约定的内容编码。
    """
    client = _client()
    for suffix, status in (("?limit=101", 422), ("?limit=0", 422), ("?tenant_id=private", 400)):
        _problem(client.get(_SPACES + suffix, headers=_AUTH), status, "MODEL_SCHEMA_INVALID")
    for extra in (
        [("Idempotency-Key", "private-second")],
        [("Content-Length", "-1")],
        [("Content-Length", "2"), ("Content-Length", "2")],
        [("Transfer-Encoding", "chunked"), ("Content-Length", "2")],
        [("Content-Encoding", "gzip")],
        [("Content-Length", "7")],
    ):
        response = client.post(_SPACES, headers=[*_HEADERS.items(), *extra], content=b"{}")
        _problem(response, 400, "MODEL_SCHEMA_INVALID")
    duplicate = '{"name":"private","name":"other","kind":"personal"}'
    _problem(client.post(_SPACES, headers=_HEADERS, content=duplicate), 400, "MODEL_SCHEMA_INVALID")
    oversized = b" " * (64 * 1024 + 1)
    _problem(client.post(_SPACES, headers=_HEADERS, content=oversized), 422, "DOC_LIMIT")


@pytest.mark.parametrize(
    "path,data",
    [(_UPLOADS, _UPLOAD), (_DOC + "/versions", {**_FILE, "expected_revision": 1})],
)
def test_upload_boundaries_before_json_parsing(path: str, data: dict[str, object]) -> None:
    """TC-037-POS/NEG 上传及追加版本都以原始请求字节计算上限。

    恰好 12 MiB 的合法请求进入凭据解析，超出一字节即被阻断。
    """
    url = path.format(**_IDS)
    client = _client()
    payload = json.dumps(data).encode().ljust(12 * 1024 * 1024)
    _problem(client.post(url, headers=_HEADERS, content=payload), 503, "DEPENDENCY_UNAVAILABLE")
    _problem(client.post(url, headers=_HEADERS, content=payload + b" "), 422, "DOC_LIMIT")


@pytest.mark.asyncio
async def test_chunked_upload_stops_reading_at_first_oversize_chunk() -> None:
    """TC-037-NEG 未提供长度时验证逐块累加且超限即停。

    使用 ASGI 实际分块请求，最后一块不得被读取。
    """
    pulls = []

    async def _chunks() -> AsyncIterator[bytes]:
        """按需发送分块并记录读取次数。

        第十三次读取将总量推过上限，最后一块用于检测过度读取。
        """
        chunk = b" " * (1024 * 1024)
        for index in range(14):
            pulls.append(index)
            yield chunk

    transport = ASGITransport(app=_client().app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(_UPLOADS, headers=_HEADERS, content=_chunks())
    _problem(response, 422, "DOC_LIMIT")
    assert pulls == list(range(13))
