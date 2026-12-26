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
- 字符串/数组/配置 JSON 有硬上限；pattern 只允许 R3 严格安全正则子集
  （单字符原子 + 量词序列，无分组/交替/反向引用/环视/内联标志/? 量词；
  拒绝显式零次/可选量词，跨可空链量词字符集不相交，固定分隔与两侧不交），
  其余在 schema 注册与值校验阶段拒绝；Python re 非形式化线性引擎，仍需
  长度/重复上限及独立安全复核，不能据此豁免残余风险；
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
        "budget",
        "budgets",
        "quota",
        "quotas",
        "cost",
        "costs",
        "price",
        "prices",
        "pricing",
        "spend",
        "spending",
        "billing",
        "bill",
        "charge",
        "charges",
        "credit",
        "credits",
        "limit",
        "limits",
        "limiter",
        "rate",
        "rates",
        "ratelimit",
        "throttle",
        "throttling",
        "allowance",
        "allowances",
        # 权限/访问/角色/工具授权
        "permission",
        "permissions",
        "perm",
        "perms",
        "acl",
        "acls",
        "rbac",
        "role",
        "roles",
        "grant",
        "grants",
        "auth",
        "authorization",
        "authorize",
        "allowed",
        "allow",
        "allowlist",
        "whitelist",
        "blacklist",
        "denylist",
        "forbidden",
        "deny",
        "denied",
        "privilege",
        "privileges",
        "capability",
        "capabilities",
        "tool",
        "tools",
        "executor",
        "executors",
        "command",
        "commands",
        "shell",
        # 审计
        "audit",
        "audits",
        "auditing",
        "auditor",
        "auditors",
        # 版本/发布
        "version",
        "versions",
        "versioned",
        "versioning",
        "revision",
        "revisions",
        "release",
        "releases",
        "generation",
        "generations",
        "ver",
        "vers",
        # 外发/外部 API
        "egress",
        "external",
        "api",
        "apis",
        "endpoint",
        "endpoints",
        "url",
        "urls",
        "uri",
        "webhook",
        "webhooks",
        "proxy",
        "outbound",
        "remote",
        "domain",
        "host",
        # 数据分级/敏感
        "classification",
        "classifications",
        "classify",
        "sensitivity",
        "sensitive",
        "level",
        "levels",
        "grade",
        "grades",
        "grading",
        "tier",
        "tiers",
        "dataclass",
        "secret",
        "secrets",
        "confidential",
        "restricted",
        # 安全/策略/审批/审核
        "security",
        "secure",
        "policy",
        "policies",
        "approval",
        "approvals",
        "approve",
        "approver",
        "approvers",
        "approved",
        "review",
        "reviews",
        "gate",
        "gates",
        "compliance",
        "governance",
        "signoff",
        "signature",
        # 凭据
        "credential",
        "credentials",
        "password",
        "passwords",
        "passwd",
        "token",
        "tokens",
        "apikey",
        "private",
        # 平台命名空间
        "system",
        "platform",
        "admin",
        "admins",
        "internal",
        "superuser",
    }
)
# 中文字段名同样按受保护语义词拒绝（宁严勿漏）。
PROTECTED_CJK_TERMS = (
    "预算",
    "配额",
    "费用",
    "价格",
    "计费",
    "成本",
    "限流",
    "限额",
    "额度",
    "权限",
    "角色",
    "授权",
    "审计",
    "版本",
    "发布",
    "数据分级",
    "分级",
    "密级",
    "敏感",
    "安全",
    "策略",
    "审批",
    "审核",
    "外部",
    "接口",
    "密钥",
    "凭证",
    "令牌",
)

# R2-01 语义黑名单扩充（纵深防御）：权限/限流/区域/驻留/保留/权益/脱敏等近义词。
PROTECTED_KEYWORDS = PROTECTED_KEYWORDS | frozenset(
    {
        "access",
        "control",
        "controls",
        "network",
        "entitlement",
        "entitlements",
        "scope",
        "scopes",
        "login",
        "sso",
        "mfa",
        "rpm",
        "qps",
        "rps",
        "concurrency",
        "concurrent",
        "parallel",
        "throughput",
        "retention",
        "retentions",
        "region",
        "regions",
        "residency",
        "geo",
        "zone",
        "class",
        "classes",
        "pii",
        "masking",
        "mask",
        "redaction",
        "redact",
        "anonymize",
        "anonymization",
        "anonymized",
        "disclosure",
    }
)

# ----------------------------------------------------------------------
# R2-01 平台级正向可覆盖字段目录（主控；只有目录内字段可进白名单/被覆盖）
# 设计理由：安全规则（权限/版本/分级/预算/审计/外发/审核）属平台强约束，
# 不能被 Agent 局部配置改写；可覆盖的只是展示、流程编排与安全无关的调参项。
# 目录外的名字一律不许进入 overridable_fields（不管名字像不像规则），
# is_protected_field 语义黑名单只作为纵深防御第二道。
# ----------------------------------------------------------------------
PLATFORM_OVERRIDABLE_FIELD_CATALOG = frozenset(
    {
        "name",
        "title",
        "label",
        "description",
        "display_name",
        "tags",
        "mode",
        "steps",
        "settings",
        "safe_setting",
        "runtime",
        "enabled",
        "ratio",
        "threshold",
        "temperature",
        "top_k",
        "top_p",
        "timeout_seconds",
        "retry_count",
        "priority",
        "max_attempts",
        "batch_size",
        "chunk_size",
        "overlap",
        "language",
        "format",
    }
)
# 允许组合成可覆盖字段名的安全词根（snake token 全词匹配；与显式目录互为补充，
# 兼容如 only_a / safe_setting / max_steps 等平台测试/业务常见命名）。
PLATFORM_OVERRIDABLE_TOKEN_CATALOG = frozenset(
    {
        "name",
        "title",
        "label",
        "labels",
        "description",
        "display",
        "mode",
        "step",
        "steps",
        "setting",
        "settings",
        "safe",
        "only",
        "a",
        "b",
        "runtime",
        "enabled",
        "ratio",
        "tag",
        "tags",
        "threshold",
        "temperature",
        "top",
        "k",
        "p",
        "timeout",
        "seconds",
        "retry",
        "count",
        "priority",
        "max",
        "attempt",
        "attempts",
        "batch",
        "size",
        "chunk",
        "overlap",
        "language",
        "format",
        "value",
        "values",
        "option",
        "options",
        "feature",
        "features",
    }
)
# 嵌套覆盖深度上限（R2-03：超深输入显式拒绝，避免 RecursionError）。
MAX_NESTING_DEPTH = 16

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
    """判断配置字段名是否属于平台强约束、禁止局部覆盖的受保护语义（纵深防御）。

    在 R1 归一化基础上增加「去分隔/去数字压平」匹配：bud_get / b_u_d_g_e_t /
    bud9get 等拆词或插字符变体压平后都命中预算等语词；同时保留全部旧根名
    （如 schema_ref）的整词与压平匹配。空名、下划线开头同样视为受保护。

    参数:
        name: 原始字段名（支持点分路径、camelCase、全角/零宽/空白变体）。
    返回:
        bool: True 表示受保护（权限/版本/数据分级/预算/审计/外部 API 等）。
    """
    raw = str(name)
    if not raw.strip() or raw.strip().startswith("_"):
        return True
    if any(term in raw for term in PROTECTED_CJK_TERMS):
        return True
    normalized = normalize_field_name(raw)
    if not normalized:
        return True
    if normalized in PROTECTED_FIELD_ROOTS:
        return True
    for token in normalized.split("_"):
        if token in PROTECTED_NAMESPACE_ROOTS or _token_is_protected(token):
            return True
    collapsed = re.sub(r"[^a-z]", "", normalized)
    for root in PROTECTED_FIELD_ROOTS:
        flat = root.replace("_", "")
        if len(flat) >= 4 and flat in collapsed:
            return True
    # 仅对 >=4 字符的关键词做压平包含匹配（避免 ver/rate 等短词误杀 overlap）。
    return any(len(keyword) >= 4 and keyword in collapsed for keyword in PROTECTED_KEYWORDS)


def is_platform_overridable_field(name: str) -> bool:
    """平台级正向目录判定：只有目录内且语义不属规则类的字段才可被局部覆盖。

    判定顺序：先做语义黑名单（纵深防御）→ 归一化后整名在显式目录 → 或全部
    snake token 都在平台安全词根目录内（长度最多 4 段）。目录外一律 False。

    参数:
        name: 待判定字段名（camelCase/短横线等先归一化）。
    返回:
        bool: True 仅表示该名字允许进入 overridable_fields / override。
    """
    if is_protected_field(name):
        return False
    normalized = normalize_field_name(name)
    if normalized in PLATFORM_OVERRIDABLE_FIELD_CATALOG:
        return True
    tokens = [token for token in normalized.split("_") if token]
    if not tokens or len(tokens) > 4:
        return False
    return all(token in PLATFORM_OVERRIDABLE_TOKEN_CATALOG for token in tokens)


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
        limit = spec.max_length if spec.max_length is not None else DEFAULT_MAX_STRING_LENGTH
        if len(value) > limit:
            issues.append(ConfigIssue(field, f"字符串长度超过上限 {limit}", "value"))
            return issues
        if spec.pattern is not None:
            if _pattern_has_dangerous_quantifier(spec.pattern):
                issues.append(ConfigIssue(field, "pattern 不在安全正则子集内，拒绝执行", "value"))
            else:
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


def _exceeds_max_depth(value: Any, limit: int = MAX_NESTING_DEPTH) -> bool:
    """迭代检查 dict/list 嵌套深度是否超过 limit（R2-03：绝不递归）。"""
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(current, Mapping):
            for child in current.values():
                stack.append((child, depth + 1))
        elif isinstance(current, (list, tuple)):
            for item in current:
                stack.append((item, depth + 1))
    return False


def iter_protected_paths(value: Any, prefix: str = "") -> Iterator[str]:
    """迭代产出配置/覆盖中命中受保护语义的键路径（显式深度上限，无递归）。

    参数:
        value: dict/list/标量；dict 键与 list 内 dict 键都会被检查。
        prefix: 当前路径前缀（用于诊断路径名，不回显取值）。
    返回:
        迭代器: 命中的字段路径文本；超过 ``MAX_NESTING_DEPTH`` 的更深层不再
        遍历（由 ``validate_override_issues`` 的深度检查显式报错）。
    """
    stack: list[tuple[Any, str, int]] = [(value, prefix, 0)]
    while stack:
        current, current_prefix, depth = stack.pop()
        if depth > MAX_NESTING_DEPTH:
            continue
        if isinstance(current, Mapping):
            for raw_key, child in current.items():
                key = str(raw_key)
                path = f"{current_prefix}.{key}" if current_prefix else key
                if is_protected_field(key) or (current_prefix and is_protected_field(path)):
                    yield path
                if depth < MAX_NESTING_DEPTH:
                    stack.append((child, path, depth + 1))
        elif isinstance(current, (list, tuple)) and depth < MAX_NESTING_DEPTH:
            for index, item in enumerate(current):
                stack.append((item, f"{current_prefix}[{index}]", depth + 1))


def _config_json_chars(config: Mapping[str, Any]) -> int:
    """估算配置的 JSON 文本字符数（脱敏诊断用，不抛异常）。"""
    try:
        text = json.dumps(config, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError, RecursionError):
        return MAX_CONFIG_JSON_CHARS + 1
    return len(text)


def validate_config_issues(schema: ConfigSchema, config: Mapping[str, Any]) -> list[ConfigIssue]:
    """按配置 schema 校验完整配置（必填、类型、上限、枚举/范围/模式、未知字段）。

    受保护语义只约束「局部覆盖」；但配置中**未在 schema 声明的嵌套受保护键**
    仍拒绝（即使 ``allow_extra_fields=True``，防止对象字段成为规则夹带通道）。
    schema 显式声明的顶层字段（如 system_prompt/log_level）本身允许作为
    非可覆盖字段存在，不再因词根黑名单误杀。整个配置 JSON 超过上限直接拒绝。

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
    if _exceeds_max_depth(config):
        issues.append(ConfigIssue("<config>", f"配置嵌套深度超过上限 {MAX_NESTING_DEPTH}", "value"))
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
        root = path.split(".", 1)[0].split("[", 1)[0]
        if root in schema.fields and path == root:
            # 顶层声明字段（如 system_prompt）可以作为不可覆盖的基础配置存在。
            continue
        issues.append(ConfigIssue(path, "未声明的受保护语义键（禁止作为规则夹带）", "protected"))
    return issues


# R3 安全正则子集：仅允许「单字符原子 + 量词」的线性序列。
_ASCII_CLASS_SETS: dict[str, frozenset[str]] = {
    "d": frozenset("0123456789"),
    "s": frozenset(" \t\n\r\f\v"),
    "w": frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"),
}


def _parse_safe_escape(pattern: str, index: int) -> tuple[frozenset[str], str | None, int] | None:
    r"""解析反斜杠开头的安全原子；返回 (字符集, 单字符字面或 None, 下一索引)。

    仅支持 \d/\w/\s、\xHH（可打印 ASCII）及标点转义字面量；不支持
    \D/\W/\S、反向引用、锚点转义/环视等一切其它转义（返回 None）。
    """
    if index + 1 >= len(pattern):
        return None
    code = pattern[index + 1]
    if code in ("d", "w", "s"):
        return _ASCII_CLASS_SETS[code], None, index + 2
    if code in ("D", "W", "S"):
        return None
    if code == "x":
        digits = pattern[index + 2 : index + 4]
        if len(digits) != 2 or any(char not in "0123456789abcdefABCDEF" for char in digits):
            return None
        value = int(digits, 16)
        if value < 0x20 or value > 0x7E:
            return None
        literal = chr(value)
        return frozenset(literal), literal, index + 4
    if code == "_" or (code.isascii() and not code.isalnum()):
        return frozenset(code), code, index + 2
    return None


def _parse_class_atom(pattern: str, index: int) -> tuple[frozenset[str], str | None, int] | None:
    """解析字符类内的一个原子（转义类或可打印 ASCII 字面量）。"""
    if index >= len(pattern):
        return None
    if pattern[index] == "\\":
        return _parse_safe_escape(pattern, index)
    char = pattern[index]
    if char == "]" or not char.isascii() or ord(char) < 0x20 or ord(char) > 0x7E:
        return None
    return frozenset(char), char, index + 1


def _parse_character_class(pattern: str, index: int) -> tuple[frozenset[str], int] | None:
    """解析正字符类 [...]（不支持 [] 空类、[^...] 取反、嵌套/交集）。

    返回 (字符集, 结束 ] 之后的下一索引)；非法或不支持返回 None。
    """
    if index >= len(pattern) or pattern[index] != "[":
        return None
    cursor = index + 1
    if cursor < len(pattern) and pattern[cursor] == "^":
        return None
    chars: set[str] = set()
    if cursor < len(pattern) and pattern[cursor] == "]":
        return None
    while cursor < len(pattern) and pattern[cursor] != "]":
        first = _parse_class_atom(pattern, cursor)
        if first is None:
            return None
        chars.update(first[0])
        cursor = first[2]
        if cursor + 1 < len(pattern) and pattern[cursor] == "-" and pattern[cursor + 1] != "]":
            second = _parse_class_atom(pattern, cursor + 1)
            if first[1] is None or second is None or second[1] is None:
                return None
            low, high = ord(first[1]), ord(second[1])
            if low > high:
                return None
            chars.update(chr(code) for code in range(low, high + 1))
            cursor = second[2]
    if cursor >= len(pattern) or pattern[cursor] != "]":
        return None
    if not chars:
        return None
    return frozenset(chars), cursor + 1


def _read_safe_quantifier(pattern: str, index: int) -> tuple[int, int | None, int] | None:
    """读取安全量词（* + {m} {m,n} {m,}）；无返回 (1,1,index)；非法返回 None。

    目的：统一注册与直接校验的量词边界。约束：``?`` 及 lazy 后缀不属于
    子集；{m,n} 的 m/n 不得超过 MAX_REGEX_REPETITION，且 n 必须 ≥ m。
    边界：按数值拒绝显式 {0}/{0,1} 及等价写法；* 和 {0,n>1} 交结构检查。
    """
    if index >= len(pattern):
        return 1, 1, index
    char = pattern[index]
    if char == "*":
        return 0, None, index + 1
    if char == "+":
        return 1, None, index + 1
    if char == "?":
        return None
    if char == "{":
        match = _MAX_BRACE_RE.match(pattern, index)
        if match is None:
            return None
        low = int(match.group(1))
        upper_text = match.group(2)
        if low > MAX_REGEX_REPETITION:
            return None
        if upper_text is None:
            high: int | None = low
        elif upper_text == "":
            high = None
        else:
            high = int(upper_text)
            if high > MAX_REGEX_REPETITION or high < low:
                return None
        if low == 0 and high in (0, 1):
            return None
        end = match.end()
        if end < len(pattern) and pattern[end] == "?":
            return None  # lazy 量词不属于子集
        return low, high, end
    return 1, 1, index


def _parse_safe_pattern(
    pattern: str,
) -> tuple[tuple[frozenset[str], int, int | None], ...] | None:
    r"""解析 R3 安全正则子集为 (字符集, 最少次数, 最多次数) 原子序列。

    规则（注册阶段强制，非法/不安全返回 None）：
    - 仅允许单字符原子（ASCII 字面量、\d/\w/\s、正字符类 [...]）与
      量词 * + {m} {m,n} {m,}；允许 ^ 仅开头、$ 仅结尾；
    - 禁止分组、交替 |、未转义 .、反向引用、环视、内联标志 (?i)、? 量词
      （含 lazy *? +?）、取反字符类 [^...]/\D\W\S、非 ASCII；
    - 目的：拒绝可空分隔隐藏的重叠量词；约束：仅隔着可空原子的任意两个
      量词字符集必须不交，必须消费字符的原子才截断可空链；显式零次/可选
      花括号量词由量词解析拒绝。原有固定分隔与两侧量词不交限制仍保留。
    - 边界：只做结构准入，不执行匹配；Python re 的最坏耗时不由此形式化
      保证，长度/重复上限与独立安全复核仍不可省略。
    """
    if len(pattern) > MAX_PATTERN_LENGTH:
        return None
    items: list[tuple[frozenset[str], int, int | None]] = []
    index = 0
    length = len(pattern)
    while index < length:
        char = pattern[index]
        if char == "^" and index == 0:
            index += 1
            continue
        if char == "$" and index == length - 1:
            index += 1
            continue
        if char == "[":
            parsed_class = _parse_character_class(pattern, index)
            if parsed_class is None:
                return None
            chars, index = parsed_class
        elif char == "\\":
            parsed_escape = _parse_safe_escape(pattern, index)
            if parsed_escape is None:
                return None
            chars, _, index = parsed_escape
        elif char in ".|?*+(){}]^$":
            return None
        else:
            if not char.isascii() or ord(char) < 0x20 or ord(char) > 0x7E:
                return None
            chars = frozenset(char)
            index += 1
        quantifier = _read_safe_quantifier(pattern, index)
        if quantifier is None:
            return None
        low, high, index = quantifier
        items.append((chars, low, high))
    reachable_chars: set[str] = set()
    for chars, low, high in items:
        quantified_atom = not (low == 1 and high == 1)
        if quantified_atom and reachable_chars & chars:
            return None
        # 先检查当前量词，再由必消费原子截断链；可空原子不能清空可达集合。
        if low > 0:
            reachable_chars.clear()
        if quantified_atom:
            reachable_chars.update(chars)
    quantified = [
        (position, chars)
        for position, (chars, low, high) in enumerate(items)
        if not (low == 1 and high == 1)
    ]
    for pair in range(1, len(quantified)):
        previous_position, previous_chars = quantified[pair - 1]
        current_position, current_chars = quantified[pair]
        if current_position == previous_position + 1:
            if previous_chars & current_chars:
                return None
        else:
            for fixed_position in range(previous_position + 1, current_position):
                fixed_chars = items[fixed_position][0]
                if fixed_chars & previous_chars or fixed_chars & current_chars:
                    return None
    return tuple(items)


def _pattern_has_dangerous_quantifier(pattern: str) -> bool:
    """R3：pattern 不在安全正则子集（或语法非法/超限）即返回 True（拒绝）。

    保留 R1/R2 的函数名作为兼容入口：调用方在 schema 注册与直接值校验时
    均先经 ``_parse_safe_pattern``；不在子集的结构一律拒绝，不执行回溯。
    """
    return _parse_safe_pattern(pattern) is None


def _collect_quantified_atoms(pattern: str) -> list[tuple[str, str]]:
    """兼容 R2 旧探针的只读诊断：安全子集外 pattern 一律返回空列表。

    仅用于旧探针打印；安全判定与执行完全由 ``_parse_safe_pattern`` 决定。
    """
    parsed = _parse_safe_pattern(pattern)
    if parsed is None:
        return []
    result: list[tuple[str, str]] = []
    for chars, low, high in parsed:
        if low == 1 and high == 1:
            continue
        preview = "".join(sorted(chars))[:24]
        result.append((f"[{preview}]", f"{{{low},{high}}}"))
    return result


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
        issues.append(ConfigIssue("fields", f"schema 字段数超过上限 {MAX_SCHEMA_FIELDS}", "schema"))
    for name in schema.fields:
        # R2-01：字段声明不套用受保护语义黑名单——system_prompt/max_tokens/
        # log_level 等普通字段可正常作为「不可覆盖」基础配置存在；只有白名单
        # 与 override 路径受安全目录与语义黑名单限制。
        if not _FIELD_NAME_RE.fullmatch(name):
            issues.append(ConfigIssue(str(name), "字段名必须为小写 snake_case 标识符", "schema"))
    for name in schema.overridable_fields:
        if is_protected_field(name):
            issues.append(
                ConfigIssue(str(name), "受保护字段不得进入 Agent 私有覆盖白名单", "protected")
            )
        elif name not in schema.fields:
            issues.append(ConfigIssue(str(name), "覆盖白名单字段未在 schema 中声明", "schema"))
        elif not is_platform_overridable_field(name):
            issues.append(
                ConfigIssue(
                    str(name),
                    "字段不在平台级可覆盖安全字段目录（禁止局部覆盖）",
                    "protected",
                )
            )
    for name, spec in schema.fields.items():
        if spec.pattern is not None and _pattern_has_dangerous_quantifier(spec.pattern):
            issues.append(
                ConfigIssue(
                    name,
                    "pattern 不在 R3 安全正则子集内（不支持分组/交替/环视/内联标志/"
                    "?量词等；相邻量词原子字符集不得重叠），拒绝注册",
                    "schema",
                )
            )
        if spec.minimum is not None and spec.maximum is not None and spec.minimum > spec.maximum:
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
    if _exceeds_max_depth(overrides):
        # R2-03：超深嵌套显式拒绝（不递归、不抛 RecursionError）。
        issues.append(
            ConfigIssue(
                "<override>",
                f"嵌套深度超过上限 {MAX_NESTING_DEPTH}，拒绝",
                "not_whitelisted",
            )
        )
    for path in iter_protected_paths(overrides):
        issues.append(ConfigIssue(path, "受保护规则不得通过局部配置覆盖", "protected"))
    for raw_name, value in overrides.items():
        name = str(raw_name)
        if is_protected_field(name):
            continue  # 已由递归路径检查记录（避免重复）
        if not is_platform_overridable_field(name):
            issues.append(
                ConfigIssue(
                    name,
                    "字段不在平台级可覆盖安全字段目录（禁止局部覆盖）",
                    "not_whitelisted",
                )
            )
            continue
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
