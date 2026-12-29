"""TC-022-POS 和 TC-022-NEG 的输入与结构化输出校验。

覆盖 M05 所有已准入的结构、字段约束以及同构的输入和输出安全边界。
不使用提供商、真实客户资料或业务权限。
"""

from copy import deepcopy

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.agent_runtime.schema import validate_payload

pytestmark = pytest.mark.unit
_SCHEMA = {
    "type": "object",
    "properties": {
        "line": {"type": "string", "enum": ["A", "B"], "minLength": 1, "maxLength": 1},
        "name": {"type": "string", "minLength": 1, "maxLength": 3},
        "days": {"type": "integer", "minimum": 1, "maximum": 31},
        "checked": {"type": "boolean"},
        "values": {
            "type": "array",
            "minItems": 1,
            "maxItems": 2,
            "items": {
                "type": "object",
                "properties": {"minutes": {"type": "number", "minimum": 0, "maximum": 10.5}},
                "required": ["minutes"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["line", "values"],
    "additionalProperties": False,
}
_SAMPLE = {
    "line": "A",
    "name": "设备甲",
    "days": 1,
    "checked": False,
    "values": [{"minutes": 0}, {"minutes": 10.5}],
}


def _reject(data: object, schema: object) -> None:
    """所有非法值统一转换为不可重试的领域错误。

    不依赖底层校验器的报错路径，以避免不可信业务字段名和原文泄漏。
    """
    with pytest.raises(DomainError) as caught:
        validate_payload(data, schema)
    assert caught.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert not caught.value.retryable
    assert "不应回显" not in str(caught.value.to_problem())


def test_declared_schema_accepts_boundaries_without_mutation() -> None:
    """各类型上下限、非必填项和多层数组均能通过已登记结构。

    不改写输入内容或已固定的登记结构，避免两个智能体复用时互相污染。
    """
    data, schema = deepcopy(_SAMPLE), deepcopy(_SCHEMA)
    assert validate_payload(data, schema) is None
    assert validate_payload({"line": "B", "values": [{"minutes": 1}]}, schema) is None
    assert validate_payload({**data, "days": 31, "name": "甲"}, schema) is None
    assert data == _SAMPLE and schema == _SCHEMA


@pytest.mark.parametrize(
    "override",
    [
        {"line": "C"},
        {"name": ""},
        {"name": "超过三字"},
        {"days": True},
        {"days": 1.0},
        {"days": 0},
        {"days": 32},
        {"checked": 0},
        {"checked": "false"},
        {"values": []},
        {"values": [{"minutes": 1}] * 3},
        {"values": [{}]},
        {"values": [{"minutes": False}]},
        {"values": [{"minutes": None}]},
        {"values": [{"minutes": -1}]},
        {"values": [{"minutes": 10.51}]},
        {"values": [{"minutes": 2, "extra": "不应回显"}]},
        {"values": {"minutes": 2}},
        {"不应回显": 0},
    ],
)
def test_schema_enforces_declared_fields_and_ranges(override: dict) -> None:
    """缺少必填、类型不符、越界、枚举不匹配和未声明字段均拒绝。

    特别核对布尔数值混淆以及嵌套对象的额外属性规则。
    """
    _reject({**_SAMPLE, **override}, _SCHEMA)


@pytest.mark.parametrize(
    "key",
    [
        "Tenant-ID",
        "ｕｓｅｒ＿ｉｄ",
        "PRINCIPAL",
        "roles",
        "auth_revision",
        "agentId",
        "budget_ref",
        "runStatus",
        "traceId",
        "X-Api-Key",
        "clientSecret",
        "Password",
        "Access_Token",
        "authorization",
        "凭据密钥",
        "密钥",
        "systemPrompt",
        " tool_refs",
    ],
)
def test_no_nested_scope_or_credential_override(key: str) -> None:
    """检查未显式限制附加字段的对象，防止通过嵌套、全角或大小写变体越权。

    同时核验输出结构本身，不能把敏感字段作为可选属性请求模型返回。
    """
    _reject({"rows": [{key: "不应回显"}]}, {"type": "object"})
    _reject({}, {"type": "object", "properties": {key: {"type": "string"}}})


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        [],
        True,
        {"bad": b"bytes"},
        {1: "不应回显"},
        {"x": (1, 2)},
        {"x": float("nan")},
        {"x": float("inf")},
        {"x": 1 << 4096},
        {"x": "Bearer " + "f" * 18},
        {"x": "sk-" + "z" * 24},
        {"x": "不应回显\x00"},
        {"x": "a" * 1_048_577},
        {"x": "字" * 350_000},
        {"x": "\n" * 524_288},
        {"x": [0] * 4096},
    ],
)
def test_non_json_secrets_and_limits(invalid: object) -> None:
    """拒绝非 JSON 类型、敏感凭据、过大对象及编码后超限的文本。

    缺省开放的普通对象也必须经过相同的安全边界，不允许任意对象序列化。
    """
    _reject(invalid, {"type": "object"})


def test_cycle_fails_before_recursive_serialization() -> None:
    """循环对象和过深嵌套必须确定性拒绝，不能把递归错误交给 HTTP 层。

    另核对普通业务扩展值仍可处理，保持缺省附加字段的标准语义。
    """
    data = {}
    data["loop"] = data
    _reject(data, {"type": "object"})
    validate_payload({"value": [None, 1.5, False]}, {"type": "object"})


@pytest.mark.parametrize(
    "schema",
    [
        {},
        True,
        {"type": "object", "$ref": "https://example.invalid/ref"},
        {"type": "object", "required": ["missing"]},
        {"type": "object", "properties": {"field": {"type": "array"}}},
        {"type": "object", "properties": {"field": {"type": "string", "pattern": "."}}},
        {
            "type": "object",
            "properties": {"field": {"type": "string", "enum": ["Bearer " + "f" * 18]}},
        },
    ],
)
def test_schema_cannot_bypass_registration_rules(schema: object) -> None:
    """不接纳超出 M05 登记范围的引用、正则、缺少元素类型和不合法必填声明。

    即便载荷本身为空，也必须先校验结构，拒绝隐藏在可选约束中的凭据。
    """
    _reject({}, schema)
