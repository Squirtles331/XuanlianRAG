"""有界表达式和引用的静态类型规则及确定性求值。

仅识别明确声明的 JSON 节点和根命名空间，不解析任意表达式。
路径求值只遍历普通字典和数组，缺失与空值分别处理。
"""

import math
import re
from collections.abc import Callable
from typing import Any

from industrial_ai.contracts.errors import DomainError, ErrorCode

_TOKEN = r"[A-Za-z][A-Za-z_0-9]{0,63}"
_PATH = re.compile(
    rf"(?:input|vars|nodes\.{_TOKEN}\.output)\.{_TOKEN}(?:\[(?:0|[1-9][0-9]{{0,2}})\])?"
)
MISSING = object()


def value_type(value: Any) -> str:
    """只接受普通 JSON 字面量，区分布尔和整数。

    非有限数和过大字面量均在比较前拒绝。
    """
    kind = {
        bool: "boolean",
        str: "string",
        int: "integer",
        float: "number",
        type(None): "null",
        dict: "object",
        list: "array",
    }.get(type(value))
    if (
        not kind
        or type(value) is int
        and value.bit_length() > 256
        or type(value) is float
        and not math.isfinite(value)
        or type(value) is str
        and len(value) > 4096
    ):
        raise DomainError(ErrorCode.FLOW_INVALID, "表达式常量超限")
    return kind


def compatible(expected: str, actual: str) -> bool:
    """只允许精确类型及整数到数值的安全兼容。

    不把字符串、空值或布尔量隐式转换为数字。
    """
    return expected == actual or expected == "number" and actual == "integer"


def path(ref: str) -> tuple[str, ...]:
    """限定路径的根、层级和数组索引。

    禁止负下标、通配和对象属性访问。
    """
    if type(ref) is not str or not _PATH.fullmatch(ref):
        raise DomainError(ErrorCode.FLOW_INVALID, "变量引用路径非法")
    return tuple(ref.replace("[", ".").removesuffix("]").split("."))


def lookup(ref: str, scope: dict[str, Any]) -> Any:
    """安全读取一个允许的业务字段。

    下标越界或来源缺失仅返回专用哨兵，不自动回退到其他命名空间。
    """
    current: Any = scope
    for token in path(ref):
        if type(current) is dict:
            current = current.get(token, MISSING)
        elif type(current) is list and token.isdecimal() and int(token) < len(current):
            current = current[int(token)]
        else:
            return MISSING
    return current


def expression(
    tree: object, resolve: Callable[[str, bool], str], scope: dict[str, Any] | None = None
) -> bool:
    """统一限制条件树的类型、节点数和深度，避免编译与执行语义漂移。

    静态阶段传入引用类型解析器，运行阶段按不可变的变量快照求值。
    exists 专门处理缺失引用，is_null 不能把缺失当成 null。
    """
    count = 0

    def invalid() -> DomainError:
        """失败时不回显表达式或业务值。

        编译端单独补齐节点及边标识。
        """
        return DomainError(ErrorCode.FLOW_INVALID, "条件表达式结构或类型不合法")

    def visit(item: Any, depth: int, allow_missing: bool = False) -> tuple[str, Any]:
        """一次遍历同时计算节点类型和可选的求值结果。

        不执行代码、不进行字符串求值或对象反射。
        """
        nonlocal count
        count += 1
        if depth > 8 or count > 128 or type(item) is not dict:
            raise invalid()
        if item.keys() == {"ref"}:
            ref = item["ref"]
            path(ref)
            if scope is None:
                return resolve(ref, allow_missing), None
            value = lookup(ref, scope)
            if value is MISSING:
                if not allow_missing:
                    raise invalid()
                return "missing", value
            return value_type(value), value
        if item.keys() == {"const"}:
            value = item["const"]
            kind = value_type(value)
            if (
                kind == "object"
                or kind == "array"
                and (
                    not 1 <= len(value) <= 64
                    or len({value_type(x) for x in value}) != 1
                    or value_type(value[0]) in {"array", "object", "null"}
                )
            ):
                raise invalid()
            return kind, value
        if item.keys() != {"op", "args"}:
            raise invalid()
        op, args = item["op"], item["args"]
        if type(op) is not str or type(args) is not list or not 1 <= len(args) <= 16:
            raise invalid()
        if op in ("exists", "is_null", "not") and len(args) == 1:
            kind, child = visit(args[0], depth + 1, op == "exists")
            if op == "not" and kind == "boolean":
                return "boolean", not child
            if op == "exists" and "ref" in args[0]:
                return "boolean", child is not MISSING
            if op == "is_null":
                return "boolean", child is None
            raise invalid()
        parts = [visit(child, depth + 1) for child in args]
        if op in ("and", "or") and len(args) >= 2 and all(t == "boolean" for t, _ in parts):
            return "boolean", (all if op == "and" else any)(v for _, v in parts)
        if len(args) != 2:
            raise invalid()
        (left, x), (right, y) = parts
        if op == "in":
            if right != "array" or "const" not in args[1] or left != value_type(y[0]):
                raise invalid()
            return "boolean", x in y
        if left in {"object", "array"} or not (compatible(left, right) or compatible(right, left)):
            raise invalid()
        if op in ("eq", "ne"):
            return "boolean", (x == y if op == "eq" else x != y)
        if op not in ("lt", "le", "gt", "ge") or left not in {"integer", "number", "string"}:
            raise invalid()
        if scope is None:
            return "boolean", False
        return "boolean", {"lt": x < y, "le": x <= y, "gt": x > y, "ge": x >= y}[op]

    kind, value = visit(tree, 1)
    if kind != "boolean":
        raise invalid()
    return bool(value)
