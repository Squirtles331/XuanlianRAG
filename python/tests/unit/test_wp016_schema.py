"""S02/WP-016 JSON Schema 校验器测试（TC-016-POS/NEG 结构化输出分支）。

覆盖内置子集校验器的类型/必需/约束/组合关键字与失败诊断：
- type/required/properties/additionalProperties（嵌套递归）；
- enum/const/minimum/maximum/exclusive*/multipleOf/minLength/maxLength/pattern；
- items/minItems/maxItems/uniqueItems、anyOf/oneOf/allOf、布尔 schema；
- 违规描述只含「路径+规则名」不含实例值（无原文泄露）；
- 未知 type/非法 pattern 显式失败（schema 本身非法可诊断）。
"""

import pytest

from industrial_ai.platform.model_gateway import (
    SchemaValidationError,
    validate_instance,
)

pytestmark = pytest.mark.unit


def test_object_required_and_types_pass() -> None:
    """POS：合法对象实例（类型+必需字段+嵌套）通过校验。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    schema = {
        "type": "object",
        "required": ["diagnosis", "parts"],
        "properties": {
            "diagnosis": {"type": "string"},
            "parts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["name"],
                    "properties": {"name": {"type": "string"}},
                },
            },
        },
    }
    instance = {"diagnosis": "正常", "parts": [{"name": "泵"}, {"name": "阀"}]}
    assert validate_instance(instance, schema) == []


def test_missing_required_field_violation() -> None:
    """NEG：缺失必需字段 → 违规（路径 + required，不含值）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    violations = validate_instance(
        {"diagnosis": "ok"},
        {"type": "object", "required": ["diagnosis", "severity"]},
    )
    assert any(v.endswith(" required") for v in violations)
    assert "ok" not in " ".join(violations)


def test_type_mismatch_integer_rejects_float() -> None:
    """NEG：integer 类型拒绝浮点值（1.5 不匹配）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    violations = validate_instance(1.5, {"type": "integer"})
    assert any("type_integer" in v for v in violations)
    assert validate_instance(2, {"type": "integer"}) == []


def test_numeric_bounds_and_multiple_of() -> None:
    """POS/NEG：minimum/maximum/exclusive/multipleOf 边界判定正确。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    schema = {
        "type": "number",
        "minimum": 0,
        "maximum": 1,
        "exclusiveMaximum": 1,
        "multipleOf": 0.1,
    }
    assert validate_instance(0.5, schema) == []
    assert any("minimum" in v for v in validate_instance(-1, schema))
    assert any("exclusiveMaximum" in v for v in validate_instance(1, schema))
    assert any("multipleOf" in v for v in validate_instance(0.15, schema))


def test_string_length_and_pattern() -> None:
    """POS/NEG：minLength/maxLength/pattern 判定正确（非法 pattern 显式失败）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    schema = {"type": "string", "minLength": 2, "maxLength": 5, "pattern": "^[A-Z]+$"}
    assert validate_instance("ABC", schema) == []
    assert any("minLength" in v for v in validate_instance("A", schema))
    assert any("maxLength" in v for v in validate_instance("ABCDEF", schema))
    assert any("pattern" in v for v in validate_instance("abc", schema))
    with pytest.raises(SchemaValidationError):
        validate_instance("x", {"type": "string", "pattern": "([bad"})
    with pytest.raises(SchemaValidationError):
        validate_instance("x", {"type": "nonsense"})


def test_array_items_and_unique() -> None:
    """POS/NEG：items/minItems/maxItems/uniqueItems 判定正确。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    schema = {
        "type": "array",
        "items": {"type": "integer"},
        "minItems": 1,
        "maxItems": 3,
        "uniqueItems": True,
    }
    assert validate_instance([1, 2], schema) == []
    assert any("minItems" in v for v in validate_instance([], schema))
    assert any("maxItems" in v for v in validate_instance([1, 2, 3, 4], schema))
    assert any("uniqueItems" in v for v in validate_instance([1, 1], schema))


def test_enum_and_const() -> None:
    """POS/NEG：enum/const 判定正确。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert validate_instance("ok", {"enum": ["ok", "warn"]}) == []
    assert any("enum" in v for v in validate_instance("bad", {"enum": ["ok"]}))
    assert validate_instance(3, {"const": 3}) == []
    assert any("const" in v for v in validate_instance(4, {"const": 3}))


def test_additional_properties_closed() -> None:
    """NEG：additionalProperties=false 拒绝未声明字段。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    schema = {
        "type": "object",
        "properties": {"a": {"type": "string"}},
        "additionalProperties": False,
    }
    assert validate_instance({"a": "x"}, schema) == []
    violations = validate_instance({"a": "x", "b": 1}, schema)
    assert any("additionalProperties" in v for v in violations)


def test_anyof_oneof_allof() -> None:
    """POS/NEG：anyOf（≥1 命中）/oneOf（恰 1 命中）/allOf（全命中）判定正确。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    any_of = {"anyOf": [{"type": "string"}, {"type": "integer"}]}
    assert validate_instance("s", any_of) == []
    assert validate_instance(3, any_of) == []
    assert any("anyOf" in v for v in validate_instance(1.5, any_of))
    one_of = {"oneOf": [{"type": "string"}, {"type": "string"}]}
    assert any("oneOf" in v for v in validate_instance("s", one_of))
    all_of = {"allOf": [{"type": "number"}, {"minimum": 0}]}
    assert validate_instance(5, all_of) == []
    assert any("minimum" in v for v in validate_instance(-5, all_of))


def test_boolean_schema_and_depth_guard() -> None:
    """POS/NEG：布尔 schema（false 拒绝一切）；嵌套深度上限防失控。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert validate_instance({"a": 1}, True) == []
    assert any("schema_false" in v for v in validate_instance({"a": 1}, False))
    # 深度上限：properties 嵌套 20 层触发 schema_depth（递归失控防护）。
    schema: dict = {"type": "object"}
    node = schema
    for _ in range(20):
        child: dict = {"type": "object"}
        node["properties"] = {"a": child}
        node = child
    value: dict = {}
    inner = value
    for _ in range(20):
        inner["a"] = {}
        inner = inner["a"]
    assert any("schema_depth" in v for v in validate_instance(value, schema))


def test_pattern_nested_unbounded_quantifier_rejected() -> None:
    """NEG（F10 整改）：嵌套无界量词（(a+)+、(a*)*、(ab){1,}）拒绝（ReDoS）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for bad in ("(a+)+$", "(a*)*$", "(ab){1,}$", "(a|b){,}$"):
        with pytest.raises(SchemaValidationError):
            validate_instance("aaaa", {"type": "string", "pattern": bad})


def test_pattern_bounded_group_quantifier_allowed() -> None:
    """POS（F10 整改）：组后有界量词（(ab){1,3}）合法放行（非 ReDoS 形态）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert validate_instance("abab", {"type": "string", "pattern": "^(ab){1,3}$"}) == []


def test_pattern_backreference_rejected() -> None:
    """NEG（F10 整改）：反向引用（\\1）拒绝（回溯引擎 ReDoS 风险）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(SchemaValidationError):
        validate_instance("aa", {"type": "string", "pattern": r"^(a)\1+$"})


def test_pattern_length_and_complexity_limited() -> None:
    """NEG（F10 整改）：超长 pattern 与无界量词过多 → 显式 schema 非法失败。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(SchemaValidationError):
        validate_instance("x", {"type": "string", "pattern": "a" * 300})
    with pytest.raises(SchemaValidationError):
        validate_instance("x", {"type": "string", "pattern": "a*a*a*a*a*a*a*a*a*a*a*a*a*a*a*a*a*"})
    with pytest.raises(SchemaValidationError):
        validate_instance("x", {"type": "string", "pattern": 42})
