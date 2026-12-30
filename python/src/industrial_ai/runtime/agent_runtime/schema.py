"""M06 的业务数据边界和结构化输入输出校验。

沿用 M05 的登记规则及 M03 的确定性实例校验器。这里无网络请求、模型推理、
外部引用解析或脚本执行，错误不包含业务原文和嵌套字段路径。
"""

import json
import math
import re
import unicodedata
from typing import Any

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway.schema_validation import (
    SchemaValidationError,
    validate_instance,
)
from industrial_ai.runtime.agent_registry.contracts import RevisionSpec

_MAX_BYTES = 1_048_576
_MAX_NODES = 4096
_RESERVED = frozenset(
    [
        "tenant",
        "tenantid",
        "principal",
        "principalid",
        "user",
        "userid",
        "actor",
        "actorid",
        "owner",
        "ownerid",
        "subject",
        "subjectid",
        "issuer",
        "roles",
        "role",
        "rolekey",
        "scopes",
        "scope",
        "permissions",
        "permission",
        "auth",
        "authorization",
        "acl",
        "policy",
        "policyref",
        "authrevision",
        "policyrevision",
        "authref",
        "delegation",
        "delegationid",
        "projectid",
        "workspaceid",
        "agentid",
        "sessionid",
        "runid",
        "rootrunid",
        "parentrunid",
        "traceid",
        "releaseid",
        "manifestid",
        "runstatus",
        "taskstatus",
        "deadline",
        "purpose",
        "budget",
        "budgetref",
        "budgetreceiptid",
        "quota",
        "egress",
        "egressgrant",
        "provider",
        "endpoint",
        "executionstrategy",
        "invocationmode",
        "systemprompt",
        "secretref",
        "modelprofileref",
        "promptref",
        "toolrefs",
        "skillrefs",
        "workflowref",
        "approvalref",
        "providerid",
        "租户",
        "租户标识",
        "用户标识",
        "角色",
        "权限",
    ]
)
_SENSITIVE_SUFFIXES = (
    "password",
    "passwd",
    "secret",
    "secretkey",
    "credential",
    "credentials",
    "apikey",
    "accesskey",
    "privatekey",
    "token",
    "密钥",
    "密码",
    "令牌",
    "凭据",
)
_CREDENTIAL = re.compile(
    r"(?i)\b(?:bearer|basic)\s+[-a-z0-9._~+/=]{8,}"
    r"|\b(?:sk-[a-z0-9_-]{16,}|ghp_[a-z0-9]{20,}|AKIA[a-z0-9]{16})"
    r"|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
    r"|\b(?:api[-_]?key|password|passwd|access[-_]?token|client[-_]?secret)\s*[:=]\s*\S+"
)


def check_text(value: str) -> str:
    """拦截高置信度的凭据形式及无效文本，不回显原值。

    本地检查只能识别确定性信号，不能代替 M01 数据分类及审批后的外发授权。
    """
    if "\x00" in value or _CREDENTIAL.search(value):
        raise ValueError("文本包含不可传递内容")
    value.encode("utf-8")
    return value


def _check_name(key: object) -> None:
    """逐层拒绝身份、授权、运行控制和凭据字段，防止业务对象覆盖可信上下文。

    统一全角、大小写、连字符和下划线变体用于识别，绝不改写原始业务字段名。
    """
    if (
        type(key) is not str
        or not 1 <= len(key) <= 128
        or not key.isprintable()
        or key != key.strip()
    ):
        raise ValueError("业务数据字段名无效")
    name = unicodedata.normalize("NFKC", check_text(key)).casefold()
    normalized = "".join(ch for ch in name if ch.isalnum())
    if normalized in _RESERVED or normalized.endswith(_SENSITIVE_SUFFIXES):
        raise ValueError("业务数据包含保留字段")


def snapshot(value: Any) -> dict[str, Any]:
    """检查 JSON 容器、数值和安全边界，返回独立的普通 JSON 副本。

    先遍历真实 Python 类型再序列化，防止非字符串键、非有限数、循环引用、
    自定义对象和超限嵌套绕过业务校验。校验过程不触发任意对象的序列化钩子。
    """
    if type(value) is not dict:
        raise ValueError("业务数据必须是对象")
    pending = [(value, 1)]
    visited = 0
    remaining = _MAX_BYTES
    while pending:
        item, depth = pending.pop()
        visited += 1
        if depth > 8 or visited > _MAX_NODES:
            raise ValueError("业务数据结构超限")
        if type(item) in (dict, list):
            # 同一对象可能被重复引用，扩展栈之前就要核算尚未验证的节点，
            # 防止构造极宽数组或循环容器耗尽内存。
            if len(item) + len(pending) + visited > _MAX_NODES:
                raise ValueError("业务数据节点超限")
            if type(item) is dict:
                for key in item:
                    _check_name(key)
                pending.extend((child, depth + 1) for child in item.values())
            else:
                pending.extend((child, depth + 1) for child in item)
        elif type(item) is str:
            if len(item) > remaining:
                raise ValueError("业务数据文本超限")
            remaining -= len(check_text(item).encode("utf-8"))
            if remaining < 0:
                raise ValueError("业务数据字节超限")
        elif type(item) is float:
            if not math.isfinite(item):
                raise ValueError("业务数据含非有限数")
        elif type(item) is int:
            if item.bit_length() > 4096:
                raise ValueError("整数超出处理范围")
        elif item is not None and type(item) is not bool:
            raise ValueError("不支持的 JSON 类型")

    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > _MAX_BYTES:
        raise ValueError("业务数据总大小超限")
    return json.loads(encoded)


def checked_schema(value: Any) -> dict[str, Any]:
    """核验登记结构与资源安全边界，包含可选属性及未命中的枚举项。

    结构本身也可能成为网关输入。按已准入节点遍历，避免把可选保留字段或
    枚举中的凭据透传到后续执行端口。
    """
    contract = RevisionSpec.validate_schema(value)
    pending = [contract]
    while pending:
        node = pending.pop()
        if node["type"] == "object":
            for key, child in node.get("properties", {}).items():
                _check_name(key)
                pending.append(child)
        elif node["type"] == "array":
            pending.append(node["items"])
        elif node["type"] == "string":
            for item in node.get("enum", ()):
                check_text(item)
    return contract


def validate_payload(payload: dict[str, Any], schema: dict[str, Any]) -> None:
    """按登记时支持的 Schema 子集核查业务对象，拒绝非法结构和未授权覆盖。

    输入与输出共用同一规则。先复核 Schema 再校验实例，禁止将未知关键字或
    外部引用直接交给更宽松的底层校验器。错误统一为不可重试的领域错误。
    """
    try:
        contract = checked_schema(schema)
        data = snapshot(payload)
        if validate_instance(data, contract):
            raise ValueError("业务数据与登记结构不符")
    except (ValueError, TypeError, OverflowError, RecursionError, SchemaValidationError):
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "智能体输入或输出校验失败") from None
