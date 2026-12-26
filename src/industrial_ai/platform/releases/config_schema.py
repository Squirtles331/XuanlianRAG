"""配置 schema 的纯校验规则（类型/必需/枚举/范围/白名单/受保护字段）。

供内存 ``ReleaseService`` 与持久化 ``PgReleaseService`` 共用，保证两条
路径行为一致。本模块不访问存储、不抛领域错误，只返回结构化问题列表
（``ConfigIssue``），由服务层统一转换为带关联 ID 的 ``ReleaseError``。

安全边界（M04-R02 / 05 联合发布）：
- 权限、版本、数据分级、预算、审计、外部 API/审核等规则字段属于平台
  强约束，永远不允许进入 Agent 私有覆盖白名单；
- 私有覆盖只允许 schema 显式声明的白名单字段，其余一律拒绝；
- 校验失败信息只包含字段名与原因，不包含配置值原文。
"""
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from industrial_ai.platform.releases.contracts import ConfigFieldSpec, ConfigSchema

# 受保护字段的顶层名（归一化为小写、短横线转下划线后比较）。
# 覆盖：权限、版本、数据分级、预算、审计、外部 API/外发、审核/审批规则。
PROTECTED_FIELD_ROOTS = frozenset(
    {
        "security",
        "permission",
        "permissions",
        "acl",
        "data_classification",
        "data_level",
        "classification",
        "budget",
        "quota",
        "audit",
        "audit_policy",
        "external_api",
        "external_api_rules",
        "egress",
        "egress_policy",
        "approval",
        "approval_policy",
        "review_policy",
        "version",
        "version_policy",
        "release_policy",
        "policy_revision",
        "schema_version",
        "schema_ref",
    }
)
# 平台命名空间（``system.*``/``platform.*``/``_*``）同样不可被业务覆盖。
PROTECTED_NAMESPACE_ROOTS = frozenset({"system", "platform"})


@dataclass(frozen=True)
class ConfigIssue:
    """一条脱敏的配置校验问题（字段名 + 原因 + 分类）。

    kind 取值：value（取值不合规）、protected（受保护字段）、
    not_whitelisted（不在私有覆盖白名单）、schema（schema 定义非法）。
    """

    field: str
    message: str
    kind: str = "value"


def is_protected_field(name: str) -> bool:
    """判断配置字段名是否属于平台强约束、禁止局部覆盖的受保护字段。

    参数:
        name: 原始字段名（支持点分路径，取顶层名判断）。
    返回:
        bool: True 表示受保护（权限/版本/数据分级/预算/审计/外部 API 等）。
    """
    root = name.strip().lower().split(".")[0].replace("-", "_")
    if not root or name.strip().startswith("_"):
        return True
    return root in PROTECTED_FIELD_ROOTS or root in PROTECTED_NAMESPACE_ROOTS


def _type_ok(spec: ConfigFieldSpec, value: Any) -> bool:
    """判断单个值是否符合字段声明的 JSON 类型（严格区分 bool 与 int）。"""
    kind = spec.type
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    return False


def check_value_issues(field: str, spec: ConfigFieldSpec, value: Any) -> list[ConfigIssue]:
    """校验一个字段取值是否满足字段规格（类型/枚举/范围/模式/元素类型）。

    参数:
        field: 字段名（仅用于诊断，不回显取值）。
        spec: 字段规格。
        value: 待校验的配置值。
    返回:
        list[ConfigIssue]: 空列表表示通过；否则为具体不合规原因。
    """
    issues: list[ConfigIssue] = []
    if not _type_ok(spec, value):
        issues.append(ConfigIssue(field, f"类型应为 {spec.type}", "value"))
        return issues
    if spec.type == "number" and isinstance(value, float) and not math.isfinite(value):
        issues.append(ConfigIssue(field, "数值必须为有限值（拒绝 NaN/Infinity）", "value"))
        return issues
    if spec.enum is not None and not any(
        type(value) is type(allowed) and value == allowed for allowed in spec.enum
    ):
        issues.append(ConfigIssue(field, "取值不在允许枚举内", "value"))
    if spec.type in ("integer", "number"):
        if spec.minimum is not None and float(value) < spec.minimum:
            issues.append(ConfigIssue(field, f"取值小于最小值 {spec.minimum}", "value"))
        if spec.maximum is not None and float(value) > spec.maximum:
            issues.append(ConfigIssue(field, f"取值大于最大值 {spec.maximum}", "value"))
    if spec.type == "string" and spec.pattern is not None:
        try:
            matched = re.fullmatch(spec.pattern, value) is not None
        except re.error:
            matched = False
        if not matched:
            issues.append(ConfigIssue(field, "字符串不匹配 pattern", "value"))
    if spec.type == "array":
        for index, item in enumerate(value):
            if spec.items_type is not None:
                item_spec = ConfigFieldSpec(type=spec.items_type)
                if not _type_ok(item_spec, item):
                    message = f"数组元素 [{index}] 类型应为 {spec.items_type}"
                    issues.append(ConfigIssue(field, message, "value"))
            if isinstance(item, float) and not math.isfinite(item):
                issues.append(ConfigIssue(field, f"数组元素 [{index}] 必须为有限数", "value"))
    return issues


def validate_config_issues(schema: ConfigSchema, config: Mapping[str, Any]) -> list[ConfigIssue]:
    """按配置 schema 校验完整配置（必填、类型、枚举/范围/模式、未知字段）。

    参数:
        schema: 已注册的配置 schema。
        config: 待校验配置映射。
    返回:
        list[ConfigIssue]: 全部不合规项（不短路，便于一次诊断多个字段）。
    """
    issues: list[ConfigIssue] = []
    for name, spec in schema.fields.items():
        if name not in config:
            if spec.required:
                issues.append(ConfigIssue(name, "缺失必需字段", "value"))
            continue
        issues.extend(check_value_issues(name, spec, config[name]))
    if not schema.allow_extra_fields:
        for name in config:
            if name not in schema.fields:
                issues.append(ConfigIssue(str(name), "未在 schema 中声明的字段", "value"))
    return issues


def validate_schema_issues(schema: ConfigSchema) -> list[ConfigIssue]:
    """校验 schema 自身合法性（白名单不得含受保护/未声明字段，规则可执行）。

    参数:
        schema: 待注册的配置 schema。
    返回:
        list[ConfigIssue]: protected 类问题必须以 ACL_DENIED 拒绝，其余为
            MODEL_SCHEMA_INVALID。
    """
    issues: list[ConfigIssue] = []
    for name in schema.overridable_fields:
        if is_protected_field(name):
            issues.append(ConfigIssue(name, "受保护字段不得进入 Agent 私有覆盖白名单", "protected"))
        elif name not in schema.fields:
            issues.append(ConfigIssue(name, "覆盖白名单字段未在 schema 中声明", "schema"))
    for name, spec in schema.fields.items():
        if spec.pattern is not None:
            try:
                re.compile(spec.pattern)
            except re.error:
                issues.append(ConfigIssue(name, "pattern 不是合法正则", "schema"))
        if (
            spec.minimum is not None
            and spec.maximum is not None
            and spec.minimum > spec.maximum
        ):
            issues.append(ConfigIssue(name, "minimum 不得大于 maximum", "schema"))
        if spec.items_type is not None and spec.type != "array":
            issues.append(ConfigIssue(name, "items_type 仅适用于 array 字段", "schema"))
        if spec.type in ("string", "boolean", "object", "array") and (
            spec.minimum is not None or spec.maximum is not None
        ):
            issues.append(ConfigIssue(name, "范围约束仅适用于数值字段", "schema"))
        if spec.type == "array" and spec.enum is not None:
            issues.append(ConfigIssue(name, "array 字段不支持顶层枚举约束", "schema"))
    return issues


def validate_override_issues(
    schema: ConfigSchema, overrides: Mapping[str, Any]
) -> list[ConfigIssue]:
    """校验 Agent 私有覆盖：受保护字段→白名单→字段存在→取值类型。

    参数:
        schema: 已注册的配置 schema。
        overrides: 私有覆盖（允许部分字段）。
    返回:
        list[ConfigIssue]: protected/not_whitelisted 类必须以 ACL_DENIED 拒绝，
            取值问题以 MODEL_SCHEMA_INVALID 拒绝。
    """
    issues: list[ConfigIssue] = []
    whitelist = set(schema.overridable_fields)
    for raw_name, value in overrides.items():
        name = str(raw_name)
        if is_protected_field(name):
            issues.append(ConfigIssue(name, "受保护规则不得通过局部配置覆盖", "protected"))
            continue
        if name not in whitelist:
            issues.append(ConfigIssue(name, "字段不在 Agent 私有覆盖白名单", "not_whitelisted"))
            continue
        spec = schema.fields.get(name)
        if spec is None:
            issues.append(ConfigIssue(name, "白名单字段未在 schema 中声明", "schema"))
            continue
        issues.extend(check_value_issues(name, spec, value))
    return issues
