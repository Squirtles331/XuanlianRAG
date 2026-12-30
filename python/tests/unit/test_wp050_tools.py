"""WP-050 工具目录离线行为与安全边界。

使用虚构操作和项目现有 Schema 校验器，不执行连接器。
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from industrial_ai.capabilities.tools.catalog import ToolCatalog, require_manifest
from industrial_ai.capabilities.tools.contracts import (
    Connector,
    Template,
    ToolCall,
    ToolSpec,
    fingerprint,
)
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.tools import tools_router
from industrial_ai.platform.releases.contracts import ReleaseManifest
from industrial_ai.platform.security.contracts import DataLevel
from industrial_ai.runtime.agent_runtime.schema import checked_schema, validate_payload

pytestmark = pytest.mark.unit


def sample_connector() -> Connector:
    """生成虚构只读操作。

    只包含目标摘要，没有可访问的 URL、凭据或执行器。
    """
    shape = {
        "type": "object",
        "properties": {"part_id": {"type": "string"}},
        "required": ["part_id"],
        "additionalProperties": False,
    }
    return Connector(
        tool_key="inventory",
        executor_key="stock_read",
        executor_version=1,
        target_digest="a" * 64,
        spec=ToolSpec(
            connector_id=uuid4(),
            connector_version=1,
            operation="stock",
            risk="read",
            classification=DataLevel.D2_INTERNAL,
            purposes=("qa",),
            input_schema=shape,
            output_schema=shape,
        ),
    )


def catalog(*connectors: Connector) -> ToolCatalog:
    """复用智能体运行模块已支持的有限 JSON 协议。

    不放宽输入和输出结构。
    """
    return ToolCatalog(connectors, checked_schema=checked_schema, validate_payload=validate_payload)


def call(**changes: Any) -> ToolCall:
    """构造用于离线判断的合成调用上下文。

    这里的业务标识没有实际工作权。
    """
    values = {
        k: uuid4()
        for k in (
            "tenant_id",
            "project_id",
            "principal_id",
            "agent_id",
            "release_id",
            "run_id",
            "root_run_id",
            "trace_id",
            "budget_ref",
        )
    }
    values.update(changes)
    return ToolCall.model_validate(
        {
            "tool_key": "inventory",
            "version": 1,
            "arguments": {"part_id": "编号-123"},
            "effect_key": "0" * 64,
            "purpose": "qa",
            "deadline": datetime.now(UTC) + timedelta(hours=1),
            "classification": "D2_internal",
            **values,
        }
    )


def test_registered_contract_is_snapshotted() -> None:
    """TC-050-POS 只有完全匹配的处理器和业务结构可以解析。

    修改返回值不能改变下一次解析结果，回传错误结构也应拒绝。
    """
    entry = sample_connector()
    store = catalog(entry)
    first = store.resolve(entry.tool_key, entry.spec)
    invocation = call()
    assert store.check_call(first, invocation) == fingerprint(invocation.arguments)
    store.check_output(first, invocation.arguments)
    first.spec.input_schema.clear()
    assert store.resolve(entry.tool_key, entry.spec) == entry
    with pytest.raises(DomainError):
        store.check_output(entry, {"raw": "unregistered"})


def test_duplicate_unknown_and_rebound_contracts_fail() -> None:
    """TC-050-NEG 拒绝重复登记、未知连接器及协议变更。

    受审目录不会因别名、未批准用途或新目标被自动扩展。
    """
    entry = sample_connector()
    with pytest.raises(DomainError):
        catalog(entry, entry)
    store = catalog(entry)
    for change in (
        {"connector_id": uuid4()},
        {"operation": "other"},
        {"connector_version": 2},
        {"purposes": ("new",)},
        {"risk": "candidate_write"},
    ):
        with pytest.raises(DomainError):
            store.resolve(entry.tool_key, entry.spec.model_copy(update=change))
    with pytest.raises(DomainError):
        store.check_output(entry.model_copy(update={"target_digest": "b" * 64}), {"part_id": "123"})


@pytest.mark.parametrize(
    "name", ["url", "bASe_Url", "sql", "shell", "Python", "prompt", "headers", "ＡＰＩ＿ＫＥＹ"]
)
def test_nested_control_fields_rejected(name: str) -> None:
    """TC-050-SECURITY-1 嵌套结构也不能提供网络或执行控制字段。

    检查大小写、全角字符和下划线变体。
    """
    entry = sample_connector()
    entry.spec.input_schema["properties"]["items"] = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {name: {"type": "string"}},
            "additionalProperties": False,
        },
    }
    with pytest.raises(DomainError):
        catalog(entry)


@pytest.mark.parametrize(
    "part",
    [
        "https://example.invalid",
        "../target",
        "select * from fixture",
        "a|b",
        "$(value)",
        "拒绝 指令",
        False,
        1,
    ],
)
def test_arguments_fail_closed(part: object) -> None:
    """TC-050-SECURITY-1 非结构化文本和非预期标量不能冒充引用。

    即使旧接口接受这些类型，工具也必须按登记结构校验。
    """
    entry = sample_connector()
    with pytest.raises(DomainError) as err:
        catalog(entry).check_call(entry, call(arguments={"part_id": part}))
    assert err.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_risk_classification_purpose_deadline_and_output() -> None:
    """TC-050-SECURITY-1 出站仅允许低分级只读操作。

    候选写可采用本地受控处理器，禁止直接写外部业务系统。
    """
    entry = sample_connector()
    candidate = entry.model_copy(
        update={"spec": entry.spec.model_copy(update={"risk": "candidate_write"})}
    )
    with pytest.raises(DomainError):
        catalog(candidate)
    local = candidate.model_copy(update={"target_digest": None})
    assert catalog(local).resolve(local.tool_key, local.spec) == local
    with pytest.raises(ValidationError):
        ToolSpec.model_validate({**entry.spec.model_dump(), "risk": "approved_external_write"})
    for args, code in [
        ({"purpose": "other"}, ErrorCode.ACL_DENIED),
        ({"classification": "D3_restricted"}, ErrorCode.DATA_RESTRICTED),
        ({"deadline": datetime.now(UTC) - timedelta(seconds=1)}, ErrorCode.DEADLINE_EXCEEDED),
    ]:
        with pytest.raises(DomainError) as err:
            catalog(entry).check_call(entry, call(**args))
        assert err.value.code == code


def test_draft_has_no_release_authority() -> None:
    """TC-050-NEG 同键同版本的草稿仍未审批。

    不用任何签核或真实资源构造通过样本。
    """
    template = Template(resource_key="inventory", version="1", config={})
    draft = ReleaseManifest(tenant_id=uuid4(), **template.model_dump())
    with pytest.raises(DomainError) as err:
        require_manifest(draft.tenant_id, template, draft)
    assert err.value.code == ErrorCode.APPROVAL_REQUIRED


def test_router_does_not_expose_execution_or_accept_identity() -> None:
    """TC-050-SECURITY-1 工具接口不能注入主体、目标或执行参数。

    在解析阶段就要拒绝，不得调用业务工厂。
    """
    app = FastAPI()
    app.include_router(tools_router(lambda *_: pytest.fail("无效参数触发服务调用")))
    paths = app.openapi()["paths"]
    assert "/api/v1/tools/{tool_id}/revisions" in paths
    assert not any("execute" in path for path in paths)
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer fixture", "Idempotency-Key": "fixture"}
        for field in ("principal_id", "tenant_id", "approved", "url"):
            response = client.post(
                "/api/v1/tools", headers=headers, json={"tool_key": "inventory", field: "hidden"}
            )
            assert response.status_code == 422
            assert "hidden" not in response.text
