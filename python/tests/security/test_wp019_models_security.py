"""M05-EDGE 的请求、策略与 Schema 边界测试。

使用完全虚构的资源键和版本，所有拒绝路径都在注册前完成，不调用外部服务。
"""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.agent_registry.contracts import (
    BindRelease,
    CreateAgent,
    CreateRevision,
    ResourceRef,
    RetireAgent,
    RevisionSpec,
)

pytestmark = pytest.mark.security


def _payload() -> dict:
    """返回某个请求的原始 JSON 等价数据，供各个反例单独变异。

    角色与执行策略分离，模拟调用方不能自行指定审核结果的边界。
    """
    return {
        "type": "registered",
        "role_key": "factory",
        "execution_strategy": "controlled.v1",
        "input_schema": {"type": "object"},
        "output_schema": {"type": "object"},
        "prompt_ref": {"resource_key": "prompt", "version": "1"},
        "model_profile_ref": {"resource_key": "model", "version": "2"},
    }


def test_m05_rejects_requester_supplied_authority_and_unknown_fields() -> None:
    """定义、修订、引用、绑定和注销请求均拒绝额外字段与调用者自报权限。

    即使其他字段完全合法，注入审批、租户或资源种类也不得被悄悄忽略。
    """
    for model, payload in (
        (CreateAgent, {"agent_key": "a", "name": "顾问"}),
        (CreateRevision, {"expected_revision": 0, "definition": _payload()}),
        (RevisionSpec, _payload()),
        (ResourceRef, {"resource_key": "p", "version": "1"}),
        (BindRelease, {"revision_id": uuid4(), "manifest_id": uuid4(), "purpose": "consult"}),
        (RetireAgent, {"expected_revision": 1}),
    ):
        model.model_validate(payload)
        with pytest.raises(ValidationError, match="extra_forbidden"):
            model.model_validate({**payload, "tenant_id": str(uuid4())})
    with pytest.raises(ValidationError):
        RevisionSpec.model_validate({**_payload(), "approved": True})
    with pytest.raises(ValidationError):
        RevisionSpec.model_validate(
            {
                **_payload(),
                "prompt_ref": {"resource_kind": "tool", "resource_key": "p", "version": "1"},
            }
        )


@pytest.mark.parametrize(
    ("mode", "strategy", "registered"),
    [
        ("configured", "controlled.v1", frozenset({"controlled.v1"})),
        ("registered", "qa", frozenset()),
        ("registered", "controlled.v1", frozenset({"controlled.v2"})),
        ("registered", "os.system", frozenset()),
    ],
)
def test_strategy_allowlists_are_separate(
    mode: str, strategy: str, registered: frozenset[str]
) -> None:
    """内置策略和已审核代码策略互不借用，未登记、退役或错版键均拒绝。

    执行策略只允许精确命中，失败不可自动重试且错误不得泄露原始输入。
    """
    spec = RevisionSpec.model_validate({**_payload(), "type": mode, "execution_strategy": strategy})
    with pytest.raises(DomainError) as caught:
        spec.check_strategy(registered)
    assert caught.value.code == ErrorCode.NODE_DISABLED
    assert not caught.value.retryable
    assert strategy not in str(caught.value)


@pytest.mark.parametrize(
    "version", ["", "LATEST", "current", "active", "*", "v1.x", ">=1", "1.0.*", "^2", "1" * 65]
)
def test_no_floating_release_references(version: str) -> None:
    """禁止当前版本指针、模糊版本范围和过长版本。

    资源引用必须可以在同一租户下精确重放。
    """
    with pytest.raises(ValidationError):
        ResourceRef(resource_key="model", version=version)


@pytest.mark.parametrize("field", ["prompt_ref", "model_profile_ref"])
def test_mandatory_dependencies(field: str) -> None:
    """提示词和模型画像为必需资源，不能由网关暗中选择默认资源。

    删除其一或显式传空都必须在接收修订时拒绝。
    """
    data = _payload()
    data.pop(field)
    with pytest.raises(ValidationError):
        RevisionSpec.model_validate(data)
    with pytest.raises(ValidationError):
        RevisionSpec.model_validate({**data, field: None})


@pytest.mark.parametrize(
    "schema",
    [
        {},
        {"type": ["object"]},
        {"type": "object", "$ref": "https://example.invalid/schema"},
        {"type": "object", "additionalProperties": True},
        {"type": "object", "required": ["absent"]},
        {"type": "object", "properties": {"x": {"type": "string"}}, "required": ["x", "x"]},
        {"type": "object", "properties": {"x": {"type": "string", "pattern": ".*"}}},
        {"type": "object", "properties": {"x": {"type": "string", "enum": ["a", "a"]}}},
        {"type": "object", "properties": {"x": {"type": "number", "minimum": float("nan")}}},
        {"type": "object", "properties": {"x": {"type": "integer", "maximum": True}}},
        {"type": "object", "properties": {"x": {"type": "string", "maxLength": -1}}},
        {"type": "object", "properties": {"x": {"type": "array"}}},
        {"type": "object", "properties": {"x": {"type": "array", "items": {"$ref": "#"}}}},
        {"type": "object", "properties": {"x": {"type": "number", "minimum": 2, "maximum": 1}}},
        {"type": "object", "properties": {str(n): {"type": "string"} for n in range(129)}},
    ],
)
def test_unknown_or_inconsistent_schema_fails_closed(schema: dict) -> None:
    """两端的 Schema 同样拒绝外部解析、未声明约束、类型混淆和不可能的边界。

    不支持的关键字不能被运行时静默跳过。
    """
    for key in ("input_schema", "output_schema"):
        with pytest.raises(ValidationError):
            RevisionSpec.model_validate({**_payload(), key: schema})


def test_depth_cycles_and_size_limits() -> None:
    """拒绝深度超限、循环容器、过宽树及超出字节上限的修订。

    使用有界小样本构造各个反例，不访问磁盘或网络。
    """
    nested = {"type": "string"}
    for _ in range(8):
        nested = {"type": "array", "items": nested}
    cycle = {"type": "object"}
    cycle["properties"] = {"cycle": cycle}
    group = {"type": "object", "properties": {str(n): {"type": "string"} for n in range(128)}}
    enum = {"type": "string", "enum": [str(n) + "工" * 200 for n in range(64)]}
    for props in (
        {"deep": nested},
        {"cycle": cycle},
        {"a": group, "b": group},
        {"a": enum, "b": enum},
    ):
        with pytest.raises(ValidationError):
            RevisionSpec.model_validate(
                {**_payload(), "output_schema": {"type": "object", "properties": props}}
            )


@pytest.mark.parametrize("value", ["", " ", "a\x00", "x\n", "x" * 129])
def test_identifiers_and_purpose_reject_unsafe_values(value: str) -> None:
    """拒绝空标识、控制字符和超长字段，避免写库时才暴露错误。

    用途字段比显示名称更短，须独立验证其列宽。
    """
    with pytest.raises(ValidationError):
        CreateAgent(agent_key=value, name="顾问")
    with pytest.raises(ValidationError):
        CreateAgent(agent_key="a", name=value)
    with pytest.raises(ValidationError):
        BindRelease(revision_id=uuid4(), manifest_id=uuid4(), purpose=value)
    with pytest.raises(ValidationError):
        BindRelease(revision_id=uuid4(), manifest_id=uuid4(), purpose="a" * 65)
