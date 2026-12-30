"""M03 JSON Schema 子集校验器（WP-016，无第三方依赖的确定性实现）。

支持关键字（05 契约「结构化输出完整校验」口径）：
- 类型：type(object/array/string/number/integer/boolean/null)、enum、const；
- 对象：properties、required、additionalProperties、minProperties；
- 数组：items、minItems、maxItems、uniqueItems；
- 数值：minimum、maximum、exclusiveMinimum、exclusiveMaximum、multipleOf；
- 字符串：minLength、maxLength、pattern（re 语法，非法 pattern 视为校验错误）；
- 组合：anyOf、oneOf、allOf（嵌套递归，深度上限防失控）；
- 布尔 schema（true/false）与 $ref 本地引用（经注入 resolver 解析）。

pattern 执行约束（F10 整改，ReDoS 硬化，保守 fail-closed）：
- pattern 必须为字符串且长度 ≤ MAX_PATTERN_LENGTH；
- 拒绝嵌套无界量词（如 (a+)+、(a*)*、(ab){1,}）与反向引用（\1）；
- 无界量词总数超上限拒绝（防 a*a*…a* 组合爆炸）。
被拒绝的 pattern 抛 SchemaValidationError(invalid_pattern/pattern_*)，调用方
必须简化；生产可注入超时执行器进一步收紧（端口预留，本轮保守启发式）。

违规描述只含「路径 + 规则名」，不含实例值：错误信息不得携带载荷原文
（05 安全约束：日志/错误不记录原文）。
"""

import math
import re
from collections.abc import Callable
from typing import Any

MAX_DEPTH = 16
# F10：pattern 长度上限（超长 pattern 直接判 schema 非法）。
MAX_PATTERN_LENGTH = 256
# F10：单条 pattern 允许的无界量词数量上限（a*a*… 组合可指数回溯）。
MAX_UNBOUNDED_QUANTIFIERS = 16
# F10：嵌套无界量词启发式——组后紧跟 +/*/{n,}/{,}/{,} 视为 ReDoS 风险。
_NESTED_UNBOUNDED = re.compile(r"\)\s*(?:[+*]|\{\s*\d*\s*,\s*\}|\{\s*,\s*\})")
# F10：反向引用（\1-\9 与多位数字），配合无界量词可指数回溯。
_BACKREFERENCE = re.compile(r"\\[1-9]\d*")
# F10：无界量词计数（原子级 +/*/{n,}/{,m} 上限不封顶即计）。
_UNBOUNDED_COUNT = re.compile(r"[+*]|\{\s*\d*\s*,\s*\}|\{\s*,\s*\}")
_RefResolver = Callable[[str], Any]


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """在协议外层、流式帧和内层结构化答案使用同一重复键检查。

    先比较已解码的键名，再合并对象。报错中不附带键名或提供商原始数据。
    """
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("响应字段重复")
        result[key] = value
    return result


class SchemaValidationError(Exception):
    """Schema 校验失败异常：携带违规路径与规则名（不含值）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, violations: list[str]) -> None:
        """构造校验失败（违规列表非空）。

        参数:
            violations: 违规描述（路径 + 规则名，不含实例值）。
        """
        super().__init__("; ".join(violations))
        self.violations = violations


def validate_instance(
    instance: Any,
    schema: Any,
    *,
    resolver: _RefResolver | None = None,
) -> list[str]:
    """校验实例是否符合 JSON Schema 子集（返回违规列表，空列表=通过）。

    参数:
        instance: 待校验实例（已反序列化的 JSON 值）。
        schema: JSON Schema（dict 或布尔 schema）。
        resolver: 可选 $ref 解析器（ref 字符串 → 子 schema）。

    返回:
        list[str]: 违规描述（「路径 规则名」格式，不含实例值）。

    异常:
        SchemaValidationError: schema 本身非法（未知 type/非法 pattern）。
    """
    violations: list[str] = []

    def fail(path: str, rule: str) -> None:
        """登记一条违规（路径 + 规则名，不含值）。

        参数: path: 实例路径。rule: 违反的规则名。
        """
        violations.append(f"{path or '$'} {rule}")

    def walk(value: Any, subschema: Any, path: str, depth: int) -> None:
        """递归校验子实例（深度上限防失控）。

        参数:
            value: 子实例。
            subschema: 子 schema（dict/bool）。
            path: 当前实例路径。
            depth: 递归深度。
        """
        if depth > MAX_DEPTH:
            fail(path, "schema_depth")
            return
        if isinstance(subschema, bool):
            # 布尔 schema：false 拒绝一切实例（fail-closed）。
            if not subschema:
                fail(path, "schema_false")
            return
        if not isinstance(subschema, dict):
            raise SchemaValidationError([f"{path} invalid_schema"])
        if "$ref" in subschema:
            if resolver is None:
                raise SchemaValidationError([f"{path} ref_unresolvable"])
            walk(value, resolver(str(subschema["$ref"])), path, depth + 1)
            return
        expected = subschema.get("type")
        if expected is not None and not _type_matches(value, expected):
            fail(path, f"type_{expected}")
            return
        for keyword, hit_rule in (("anyOf", "anyOf"), ("oneOf", "oneOf")):
            branches = subschema.get(keyword)
            if branches is None:
                continue
            # 组合关键字：各分支独立校验，按命中数判定（anyOf≥1，oneOf=1）。
            hits = 0
            for branch in branches:
                if not validate_instance(value, branch, resolver=resolver):
                    hits += 1
            if keyword == "anyOf":
                if hits == 0:
                    fail(path, hit_rule)
            elif hits != 1:
                fail(path, hit_rule)
        for branch in subschema.get("allOf", []):
            walk(value, branch, path, depth + 1)
        if isinstance(value, dict):
            _validate_object(value, subschema, path, depth, fail, walk)
        elif isinstance(value, list):
            _validate_array(value, subschema, path, depth, fail, walk)
        elif isinstance(value, str):
            _validate_string(value, subschema, path, fail)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            _validate_number(value, subschema, path, fail)
        if "enum" in subschema and value not in subschema["enum"]:
            fail(path, "enum")
        if "const" in subschema and value != subschema["const"]:
            fail(path, "const")

    walk(instance, schema, "$", 0)
    return violations


def validate(
    instance: Any,
    schema: Any,
    *,
    resolver: _RefResolver | None = None,
) -> None:
    """校验实例；违规时抛 SchemaValidationError（调用方转为 MODEL_SCHEMA_INVALID）。

    参数:
        instance: 待校验实例。
        schema: JSON Schema（dict 或布尔 schema）。
        resolver: 可选 $ref 解析器。

    异常:
        SchemaValidationError: 存在违规（violations 列表可读）。
    """
    violations = validate_instance(instance, schema, resolver=resolver)
    if violations:
        raise SchemaValidationError(violations)


def _type_matches(value: Any, expected: str) -> bool:
    """类型判定（integer 拒绝浮点；number 接受整型；object 拒绝数组）。

    参数:
        value: 实例值。
        expected: schema 声明的类型名。

    返回:
        bool: 是否匹配。

    异常:
        SchemaValidationError: 未知类型名（schema 非法）。
    """
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    raise SchemaValidationError([f"unknown_type {expected}"])


def _validate_object(
    value: dict[str, Any],
    subschema: dict[str, Any],
    path: str,
    depth: int,
    fail: Callable[[str, str], None],
    walk: Callable[..., None],
) -> None:
    """对象关键字校验（properties/required/additionalProperties/minProperties）。

    参数:
        value: 对象实例。
        subschema: 对象 schema。
        path: 路径。
        depth: 递归深度。
        fail: 违规登记函数。
        walk: 递归校验函数。
    """
    if "required" in subschema:
        for key in subschema["required"]:
            if key not in value:
                fail(f"{path}.{key}", "required")
    properties = subschema.get("properties") or {}
    for key, sub in properties.items():
        if key in value:
            walk(value[key], sub, f"{path}.{key}", depth + 1)
    additional = subschema.get("additionalProperties", True)
    if additional is not True:
        for key in value:
            if key not in properties:
                if isinstance(additional, bool):
                    fail(f"{path}.{key}", "additionalProperties")
                else:
                    walk(value[key], additional, f"{path}.{key}", depth + 1)
    if "minProperties" in subschema and len(value) < subschema["minProperties"]:
        fail(path, "minProperties")


def _validate_array(
    value: list[Any],
    subschema: dict[str, Any],
    path: str,
    depth: int,
    fail: Callable[[str, str], None],
    walk: Callable[..., None],
) -> None:
    """数组关键字校验（items/minItems/maxItems/uniqueItems）。

    参数:
        value: 数组实例。
        subschema: 数组 schema。
        path: 路径。
        depth: 递归深度。
        fail: 违规登记函数。
        walk: 递归校验函数。
    """
    items = subschema.get("items")
    for index, item in enumerate(value):
        if isinstance(items, dict):
            walk(item, items, f"{path}[{index}]", depth + 1)
        elif isinstance(items, list) and index < len(items):
            walk(item, items[index], f"{path}[{index}]", depth + 1)
    if "minItems" in subschema and len(value) < subschema["minItems"]:
        fail(path, "minItems")
    if "maxItems" in subschema and len(value) > subschema["maxItems"]:
        fail(path, "maxItems")
    if subschema.get("uniqueItems") and len(set(map(repr, value))) != len(value):
        fail(path, "uniqueItems")


def _validate_string(
    value: str,
    subschema: dict[str, Any],
    path: str,
    fail: Callable[[str, str], None],
) -> None:
    """字符串关键字校验（minLength/maxLength/pattern）。

    参数:
        value: 字符串实例。
        subschema: 字符串 schema。
        path: 路径。
        fail: 违规登记函数。

    异常:
        SchemaValidationError: pattern 非法（schema 错误，显式失败）。
    """
    if "minLength" in subschema and len(value) < subschema["minLength"]:
        fail(path, "minLength")
    if "maxLength" in subschema and len(value) > subschema["maxLength"]:
        fail(path, "maxLength")
    if "pattern" in subschema:
        compiled = _compile_pattern(subschema["pattern"], path)
        if not compiled.search(value):
            fail(path, "pattern")


def _compile_pattern(pattern: Any, path: str) -> re.Pattern[str]:
    """编译 pattern 并施加执行约束（F10：超长/嵌套无界量词/反向引用拒绝）。

    保守启发式说明：Python re 为回溯引擎，嵌套无界量词与反向引用可在
    长输入上指数回溯（ReDoS）；本实现直接拒绝该类 pattern（fail-closed），
    合法业务 pattern（如 ^[A-Z]+$）不受影响。

    参数:
        pattern: schema 声明的 pattern 值。
        path: 当前实例路径（违规定位）。

    返回:
        re.Pattern[str]: 编译后的 pattern。

    异常:
        SchemaValidationError: pattern 非字符串/超长/嵌套无界量词/
            反向引用/无界量词过多/语法非法（schema 错误显式失败）。
    """
    if not isinstance(pattern, str):
        raise SchemaValidationError([f"{path} invalid_pattern"])
    if len(pattern) > MAX_PATTERN_LENGTH:
        raise SchemaValidationError([f"{path} pattern_too_long"])
    if _BACKREFERENCE.search(pattern):
        raise SchemaValidationError([f"{path} pattern_backreference"])
    if _NESTED_UNBOUNDED.search(pattern):
        raise SchemaValidationError([f"{path} pattern_nested_quantifier"])
    if len(_UNBOUNDED_COUNT.findall(pattern)) > MAX_UNBOUNDED_QUANTIFIERS:
        raise SchemaValidationError([f"{path} pattern_too_complex"])
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise SchemaValidationError([f"{path} invalid_pattern"]) from exc


def _validate_number(
    value: int | float,
    subschema: dict[str, Any],
    path: str,
    fail: Callable[[str, str], None],
) -> None:
    """数值关键字校验（minimum/maximum/exclusive*/multipleOf）。

    参数:
        value: 数值实例。
        subschema: 数值 schema。
        path: 路径。
        fail: 违规登记函数。
    """
    if "minimum" in subschema and value < subschema["minimum"]:
        fail(path, "minimum")
    if "maximum" in subschema and value > subschema["maximum"]:
        fail(path, "maximum")
    if "exclusiveMinimum" in subschema and value <= subschema["exclusiveMinimum"]:
        fail(path, "exclusiveMinimum")
    if "exclusiveMaximum" in subschema and value >= subschema["exclusiveMaximum"]:
        fail(path, "exclusiveMaximum")
    if "multipleOf" in subschema:
        multiple = subschema["multipleOf"]
        # 浮点余数按容差比较，避免二进制误差误判。
        remainder = value / multiple
        if not math.isclose(remainder, round(remainder), rel_tol=1e-9, abs_tol=1e-12):
            fail(path, "multipleOf")
