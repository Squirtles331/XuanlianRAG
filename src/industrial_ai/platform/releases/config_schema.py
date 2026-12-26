"""配置 schema 的纯校验规则（类型/必需/枚举/范围/白名单/受保护字段）。

供内存 ``ReleaseService`` 与持久化 ``PgReleaseService`` 共用，保证两条
路径行为一致。本模块不访问存储、不抛领域错误，只返回结构化问题列表
（``ConfigIssue``），由服务层统一转换为带关联 ID 的 ``ReleaseError``。

安全边界（M04-R02 / 05 联合发布）：
- 权限、版本、数据分级、预算、审计、外部 API/审核等规则字段属于平台
  强约束，永远不允许进入 Agent 私有覆盖白名单；
- 名称先做 NFKC、去零宽/空白、短横线→下划线、camelCase 拆词并大小写
  折叠，再按受保护语义词根做前缀/后缀/包含匹配（宁严勿漏）；
- schema 字段名只允许小写下划线标识符；受保护语义名（含变体、嵌套路径
  的任一段）不得进入 ``fields`` 或 ``overridable_fields``；
- 私有覆盖递归遍历所有嵌套 dict/list 键，任何一层命中受保护语义即拒；
  object/array 字段默认不允许嵌套覆盖（未递归声明的嵌套键一律拒绝）；
- 字符串/数组/配置 JSON 有硬上限，危险回溯正则（嵌套量词/分支量词）
  在 schema 注册阶段拒绝；
- 校验失败信息只包含字段名与原因，不包含配置值原文。
"""
import json
import math
import re
import unicodedata
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from industrial_ai.platform.releases.contracts import ConfigFieldSpec, ConfigSchema

# 原有精确顶层根名（全部保留；语义词根见 PROTECTED_KEYWORDS）。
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
# 平台命名空间（``system``/``platform`` 及下划线开头）不可被业务覆盖。
PROTECTED_NAMESPACE_ROOTS = frozenset({"system", "platform", "admin", "internal", "superuser"})
# 受保护语义词根：按 token 前缀/后缀/包含（len>=5）判定，覆盖同义/后缀/变体。
PROTECTED_KEYWORDS = frozenset(
    {
        # 预算/配额/费用/限流
        "budget", "budgets", "quota", "quotas", "cost", "costs", "price", "prices",
        "pricing", "spend", "spending", "billing", "bill", "charge", "charges",
        "credit", "credits", "limit", "limits", "limiter", "rate", "rates",
        "ratelimit", "throttle", "throttling", "allowance", "allowances",
        # 权限/访问/角色/工具授权
        "permission", "permissions", "perm", "perms", "acl", "acls", "rbac", "role",
        "roles", "grant", "grants", "auth", "authorization", "authorize", "allowed",
        "allow", "allowlist", "whitelist", "blacklist", "denylist", "forbidden",
        "deny", "denied", "privilege", "privileges", "capability", "capabilities",
        "tool", "tools", "executor", "executors", "command", "commands", "shell",
        # 审计
        "audit", "audits", "auditing", "auditor", "auditors",
        # 版本/发布
        "version", "versions", "versioned", "versioning", "revision", "revisions",
        "release", "releases", "generation", "generations", "ver", "vers",
        # 外发/外部 API
        "egress", "external", "api", "apis", "endpoint", "endpoints", "url", "urls",
        "uri", "webhook", "webhooks", "proxy", "outbound", "remote", "domain", "host",
        # 数据分级/敏感
        "classification", "classifications", "classify", "sensitivity", "sensitive",
        "level", "levels", "grade", "grades", "grading", "tier", "tiers",
        "dataclass", "secret", "secrets", "confidential", "restricted",
        # 安全/策略/审批/审核
        "security", "secure", "policy", "policies", "approval", "approvals",
        "approve", "approver", "approvers", "approved", "review", "reviews",
        "gate", "gates", "compliance", "governance", "signoff", "signature",
        # 凭据
        "credential", "credentials", "password", "passwords", "passwd", "token",
        "tokens", "apikey", "private",
        # 平台命名空间
        "system", "platform", "admin", "admins", "internal", "superuser",
    }
)
# 中文字段名同样按受保护语义词拒绝（宁严勿漏）。
PROTECTED_CJK_TERMS = (
    "预算", "配额", "费用", "价格", "计费", "成本", "限流", "限额", "额度",
    "权限", "角色", "授权", "审计", "版本", "发布", "数据分级", "分级", "密级",
    "敏感", "安全", "策略", "审批", "审核", "外部", "接口", "密钥", "凭证", "令牌",
)

# 输入上限（schema/配置/正则），防止资源耗尽与超列宽 DataError。
MAX_SCHEMA_FIELDS = 128
MAX_FIELD_NAME_LENGTH = 64
DEFAULT_MAX_STRING_LENGTH = 4096
DEFAULT_MAX_ARRAY_ITEMS = 256
DEFAULT_MAX_OBJECT_KEYS = 256
MAX_CONFIG_JSON_CHARS = 262144
MAX_PATTERN_LENGTH = 256
MAX_REGEX_REPETITION = 1000
_FIELD_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# 危险正则：组后接量词且组内含量词/分支；或相邻/重复量词。
_MAX_BRACE_RE = re.compile(r"\{(\d+)(?:,(\d*))?\}")


@dataclass(frozen=True)
class ConfigIssue:
    """一条脱敏的配置校验问题（字段名 + 原因 + 分类）。

    kind 取值：value（取值不合规）、protected（受保护字段）、
    not_whitelisted（不在私有覆盖白名单）、schema（schema 定义非法）。
    """

    field: str
    message: str
    kind: str = "value"


def normalize_field_name(name: str) -> str:
    """归一化字段名：NFKC → 去空白/零宽 → 分隔符→下划线 → camelCase 拆词。

    参数:
        name: 原始字段名（可含点分路径、短横线、camelCase、全角/零宽字符）。
    返回:
        str: 小写下划线形式；同一语义的不同写法归一为同一结果。
    """
    text = unicodedata.normalize("NFKC", str(name))
    text = "".join(
        ch for ch in text if not ch.isspace() and unicodedata.category(ch) not in ("Cf", "Cc")
    )
    text = text.replace("-", "_").replace(".", "_").replace("/", "_")
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    text = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", text)
    text = text.casefold()
    text = re.sub(r"_+", "_", text).strip("_")
    return text


def _token_is_protected(token: str) -> bool:
    """判断归一化后的单个 token 是否命中受保护语义（前缀/后缀/包含）。"""
    if not token:
        return True
    if token in PROTECTED_FIELD_ROOTS or token in PROTECTED_KEYWORDS:
        return True
    for kw in PROTECTED_KEYWORDS:
        if token.startswith(kw) or token.endswith(kw):
            return True
        if len(kw) >= 5 and kw in token:
            return True
    return False


def is_protected_field(name: str) -> bool:
    """判断配置字段名是否属于平台强约束、禁止局部覆盖的受保护语义。

    参数:
        name: 原始字段名（支持点分路径、camelCase、全角/零宽/空白变体）。
    返回:
        bool: True 表示受保护（权限/版本/数据分级/预算/审计/外部 API 等）；
            空名、下划线开头及整个归一化 token 命中均视为受保护（宁严勿漏）。
    """
    raw = str(name)
    if not raw.strip() or raw.strip().startswith("_"):
        return True
    if any(term in raw for term in PROTECTED_CJK_TERMS):
        return True
    normalized = normalize_field_name(raw)
    if not normalized:
        return True
    for token in normalized.split("_"):
        if token in PROTECTED_NAMESPACE_ROOTS or _token_is_protected(token):
            return True
    return False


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
    """校验一个字段取值是否满足字段规格（类型/上限/枚举/范围/模式/元素类型）。

    参数:
        field: 字段名（仅用于诊断，不回显取值）。
        spec: 字段规格（含 max_length/max_items 上限）。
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
    if spec.type == "string":
        limit = (
            spec.max_length if spec.max_length is not None else DEFAULT_MAX_STRING_LENGTH
        )
        if len(value) > limit:
            issues.append(ConfigIssue(field, f"字符串长度超过上限 {limit}", "value"))
            return issues
        if spec.pattern is not None:
            try:
                matched = re.fullmatch(spec.pattern, value) is not None
            except re.error:
                matched = False
            if not matched:
                issues.append(ConfigIssue(field, "字符串不匹配 pattern", "value"))
    if spec.type == "object" and len(value) > DEFAULT_MAX_OBJECT_KEYS:
        issues.append(ConfigIssue(field, f"对象键数超过上限 {DEFAULT_MAX_OBJECT_KEYS}", "value"))
    if spec.type == "array":
        limit = spec.max_items if spec.max_items is not None else DEFAULT_MAX_ARRAY_ITEMS
        if len(value) > limit:
            issues.append(ConfigIssue(field, f"数组元素数超过上限 {limit}", "value"))
            return issues
        for index, item in enumerate(value):
            if spec.items_type is not None:
                item_spec = ConfigFieldSpec(type=spec.items_type)
                if not _type_ok(item_spec, item):
                    message = f"数组元素 [{index}] 类型应为 {spec.items_type}"
                    issues.append(ConfigIssue(field, message, "value"))
            if isinstance(item, float) and not math.isfinite(item):
                issues.append(ConfigIssue(field, f"数组元素 [{index}] 必须为有限数", "value"))
    return issues


def iter_protected_paths(value: Any, prefix: str = "") -> Iterator[str]:
    """递归产出配置/覆盖中所有命中受保护语义的键路径。

    参数:
        value: dict/list/标量；dict 键与 list 内 dict 键都会被检查。
        prefix: 当前路径前缀（用于诊断路径名，不回显取值）。
    返回:
        迭代器: 命中的字段路径文本。
    """
    if isinstance(value, Mapping):
        for raw_key, child in value.items():
            key = str(raw_key)
            path = f"{prefix}.{key}" if prefix else key
            if is_protected_field(key) or (prefix and is_protected_field(path)):
                yield path
            yield from iter_protected_paths(child, path)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from iter_protected_paths(item, f"{prefix}[{index}]")


def _config_json_chars(config: Mapping[str, Any]) -> int:
    """估算配置的 JSON 文本字符数（脱敏诊断用，不抛异常）。"""
    try:
        text = json.dumps(config, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return MAX_CONFIG_JSON_CHARS + 1
    return len(text)


def validate_config_issues(schema: ConfigSchema, config: Mapping[str, Any]) -> list[ConfigIssue]:
    """按配置 schema 校验完整配置（必填、类型、上限、枚举/范围/模式、未知字段）。

    同时递归拒绝配置中任何受保护语义键（即使 ``allow_extra_fields=True``）；
    整个配置 JSON 超过 ``MAX_CONFIG_JSON_CHARS`` 直接拒绝（资源上限）。

    参数:
        schema: 已注册的配置 schema。
        config: 待校验配置映射。
    返回:
        list[ConfigIssue]: 全部不合规项（不短路，便于一次诊断多个字段）。
    """
    issues: list[ConfigIssue] = []
    if _config_json_chars(config) > MAX_CONFIG_JSON_CHARS:
        issues.append(ConfigIssue("<config>", "配置 JSON 超过大小上限", "value"))
        return issues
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
    for path in iter_protected_paths(config):
        issues.append(ConfigIssue(path, "配置包含受保护语义字段，禁止覆盖平台规则", "protected"))
    return issues


def _pattern_has_dangerous_quantifier(pattern: str) -> bool:
    """识别灾难性回溯常见结构：嵌套量词、分支量词、相邻量词、超大重复。

    参数:
        pattern: 正则表达式文本。
    返回:
        bool: True 表示判定为危险结构（注册阶段拒绝）。
    """
    if len(pattern) > MAX_PATTERN_LENGTH:
        return True
    # 相邻/重复量词（例如 ++、**、*+、{2,}+）。
    if re.search(r"[+*?}]\s*[+*{]", pattern):
        return True
    # 扫描括号组：组内含量词/分支，且组后紧跟量词 → 回溯风险。
    stack: list[int] = []
    index = 0
    while index < len(pattern):
        ch = pattern[index]
        if ch == "\\":
            index += 2
            continue
        if ch == "(":
            stack.append(index)
        elif ch == ")" and stack:
            start = stack.pop()
            content = pattern[start + 1 : index]
            following = pattern[index + 1] if index + 1 < len(pattern) else ""
            if following in ("*", "+", "{") and (
                any(op in content for op in ("*", "+", "{", "|"))
            ):
                return True
        index += 1
    # 超大重复次数（即使输入有长度上限也避免大编译/展开）。
    for match in _MAX_BRACE_RE.finditer(pattern):
        values = [int(v) for v in match.groups() if v]
        if values and max(values) > MAX_REGEX_REPETITION:
            return True
    return False


def validate_schema_issues(schema: ConfigSchema) -> list[ConfigIssue]:
    """校验 schema 自身合法性（名称/白名单/正则/上限定义）。

    参数:
        schema: 待注册的配置 schema。
    返回:
        list[ConfigIssue]: protected 类问题必须以 ACL_DENIED 拒绝，其余为
            MODEL_SCHEMA_INVALID。
    """
    issues: list[ConfigIssue] = []
    if not schema.schema_id or len(schema.schema_id) > 128:
        issues.append(ConfigIssue("schema_id", "schema_id 为空或超过 128 字符", "schema"))
    if not schema.version or len(schema.version) > 64:
        issues.append(ConfigIssue("version", "schema version 为空或超过 64 字符", "schema"))
    if len(schema.fields) > MAX_SCHEMA_FIELDS:
        issues.append(
            ConfigIssue("fields", f"schema 字段数超过上限 {MAX_SCHEMA_FIELDS}", "schema")
        )
    for name in schema.fields:
        if is_protected_field(name):
            issues.append(
                ConfigIssue(str(name), "受保护语义字段名不得出现在 schema 中", "protected")
            )
        elif not _FIELD_NAME_RE.fullmatch(name):
            issues.append(
                ConfigIssue(str(name), "字段名必须为小写 snake_case 标识符", "schema")
            )
    for name in schema.overridable_fields:
        if is_protected_field(name):
            issues.append(
                ConfigIssue(str(name), "受保护字段不得进入 Agent 私有覆盖白名单", "protected")
            )
        elif name not in schema.fields:
            issues.append(ConfigIssue(str(name), "覆盖白名单字段未在 schema 中声明", "schema"))
    for name, spec in schema.fields.items():
        if spec.pattern is not None:
            try:
                re.compile(spec.pattern)
            except re.error:
                issues.append(ConfigIssue(name, "pattern 不是合法正则", "schema"))
            else:
                if _pattern_has_dangerous_quantifier(spec.pattern):
                    issues.append(
                        ConfigIssue(name, "pattern 含危险回溯结构或超过复杂度上限", "schema")
                    )
        if (
            spec.minimum is not None
            and spec.maximum is not None
            and spec.minimum > spec.maximum
        ):
            issues.append(ConfigIssue(name, "minimum 不得大于 maximum", "schema"))
        if spec.items_type is not None and spec.type != "array":
            issues.append(ConfigIssue(name, "items_type 仅适用于 array 字段", "schema"))
        if spec.max_items is not None and spec.type != "array":
            issues.append(ConfigIssue(name, "max_items 仅适用于 array 字段", "schema"))
        if spec.max_length is not None and spec.type != "string":
            issues.append(ConfigIssue(name, "max_length 仅适用于 string 字段", "schema"))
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
    """校验 Agent 私有覆盖：递归受保护路径→白名单→取值/嵌套声明。

    参数:
        schema: 已注册的配置 schema。
        overrides: 私有覆盖（允许部分顶层字段）。
    返回:
        list[ConfigIssue]: protected/not_whitelisted 类必须以 ACL_DENIED 拒绝，
            取值问题以 MODEL_SCHEMA_INVALID 拒绝。
    """
    issues: list[ConfigIssue] = []
    whitelist = set(schema.overridable_fields)
    for path in iter_protected_paths(overrides):
        issues.append(ConfigIssue(path, "受保护规则不得通过局部配置覆盖", "protected"))
    for raw_name, value in overrides.items():
        name = str(raw_name)
        if is_protected_field(name):
            continue  # 已由递归路径检查记录（避免重复）
        if name not in whitelist:
            issues.append(ConfigIssue(name, "字段不在 Agent 私有覆盖白名单", "not_whitelisted"))
            continue
        spec = schema.fields.get(name)
        if spec is None:
            issues.append(ConfigIssue(name, "白名单字段未在 schema 中声明", "schema"))
            continue
        issues.extend(check_value_issues(name, spec, value))
        if isinstance(value, (Mapping, list, tuple)):
            message = "嵌套对象/数组覆盖未在 schema 中递归声明，拒绝"
            issues.append(ConfigIssue(name, message, "not_whitelisted"))
    return issues
