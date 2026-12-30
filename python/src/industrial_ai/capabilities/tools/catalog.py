"""只读的部署白名单与业务参数验证。

注册 API 只能引用受审核的目录条目。网络路由、凭据和可执行对象由部署方持有，
请求和模型输出均无法添加处理器。
"""

import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any
from unicodedata import normalize
from uuid import UUID

from industrial_ai.capabilities.tools.contracts import (
    Connector,
    Template,
    ToolCall,
    ToolSpec,
    fingerprint,
)
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.contracts import ReleaseManifest, ReleaseState
from industrial_ai.platform.security.contracts import DataLevel

_CONTROL = frozenset(
    {
        "url",
        "uri",
        "host",
        "port",
        "endpoint",
        "destination",
        "baseurl",
        "proxy",
        "path",
        "redirect",
        "method",
        "headers",
        "sql",
        "query",
        "script",
        "python",
        "shell",
        "command",
        "cmd",
        "code",
        "executor",
        "executorkey",
        "executorversion",
        "connector",
        "connectorid",
        "connectorversion",
        "targetdigest",
        "toolkey",
        "toolid",
        "effectkey",
        "risk",
        "classification",
        "approvedby",
        "approvedat",
        "approvedigest",
        "approveddigest",
        "approvaldigest",
        "approvalexpiresat",
        "args",
        "kwargs",
        "prompt",
        "system",
        "messages",
    }
)
# 外部只读查询参数仅允许短业务标识符、日期和明确的业务枚举。
# 不允许命令分隔符、地址、空白、转义层或将自由文本作为可执行表达式。
_IDENTIFIER = re.compile(r"[\w][\w-]{0,127}")


def _validate_shape(schema: dict[str, Any]) -> None:
    """拒绝可由业务字段重新指定路由、代码或调用方式的输入结构。

    调用前已通过项目的有限 Schema 解析器。这里只允许封闭的对象结构。
    """
    pending = [schema]
    while pending:
        node = pending.pop()
        if node["type"] == "array":
            pending.append(node["items"])
        if node["type"] == "object":
            if node.get("additionalProperties") is not False:
                raise DomainError(
                    ErrorCode.MODEL_SCHEMA_INVALID, "工具输入对象必须明确关闭附加字段"
                )
            for name, child in node.get("properties", {}).items():
                # 只拒绝控制字段的规范全名，保留业务字段如 risk_level 和 operation_code。
                key = normalize("NFKC", name).casefold().replace("_", "").replace("-", "")
                if key in _CONTROL or not _IDENTIFIER.fullmatch(name):
                    raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "工具参数含控制字段")
                pending.append(child)


class ToolCatalog:
    """从部署配置建立一次性白名单快照，不持有或调用外部执行器。

    只保存规范 JSON，防止调用者就地改写嵌套参数结构。替换目录时要重新装配
    请求级服务，运行时仍须查询实时撤权策略。
    """

    def __init__(
        self,
        connectors: Iterable[Connector],
        *,
        checked_schema: Callable[[Any], dict[str, Any]],
        validate_payload: Callable[[dict[str, Any], dict[str, Any]], None],
    ) -> None:
        """按连接器、版本和操作唯一登记服务端允许的处理器。

        复用 M06 使用的有限协议校验器，拒绝未批准的外写和分级。
        """
        self._check = checked_schema
        self._validate = validate_payload
        self._entries: dict[tuple[UUID, int, str], str] = {}
        for record in connectors:
            item = Connector.model_validate(record)
            spec = item.spec
            self._schema(spec)
            if item.target_digest is not None and (
                spec.risk != "read" or spec.classification >= DataLevel.D3_RESTRICTED
            ):
                raise DomainError(ErrorCode.EGRESS_DENIED, "连接器不能按此风险或分级外发")
            key = (spec.connector_id, spec.connector_version, spec.operation)
            if key in self._entries:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "连接器操作重复登记")
            self._entries[key] = item.model_dump_json()

    def _schema(self, spec: ToolSpec) -> None:
        """在登记时和运行时使用同一输入输出校验规则。

        不允许出现引用远程协议、凭据或覆盖可信字段的结构。
        """
        if spec.classification == DataLevel.D4_PROHIBITED:
            raise DomainError(ErrorCode.DATA_RESTRICTED, "禁止通过工具处理该分级")
        try:
            _validate_shape(self._check(spec.input_schema))
            self._check(spec.output_schema)
        except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "工具结构不受支持") from None

    def resolve(self, tool_key: str, spec: ToolSpec) -> Connector:
        """验证整个协议，禁止已知操作套用较宽松的用途、风险或参数模式。

        不使用输入对象的处理器或动态类路径。返回受信配置的独立实例。
        """
        spec = ToolSpec.model_validate(spec)
        self._schema(spec)
        raw = self._entries.get((spec.connector_id, spec.connector_version, spec.operation))
        if raw is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "工具连接器未登记")
        item = Connector.model_validate_json(raw)
        if item.tool_key != tool_key or fingerprint(
            item.spec.model_dump(mode="json")
        ) != fingerprint(spec.model_dump(mode="json")):
            raise DomainError(ErrorCode.ACL_DENIED, "工具与受审协议不一致")
        return item

    def check_call(self, item: Connector, call: ToolCall) -> str:
        """在准入事务内检查分级、用途、参数和截止时间。

        精确校验后只产生参数指纹，调用端必须在实际执行前核对指纹和目的地。
        """
        reviewed = self.resolve(item.tool_key, item.spec)
        if reviewed.digest() != item.digest():
            raise DomainError(ErrorCode.VERSION_CONFLICT, "连接器已更换")
        spec = reviewed.spec
        if call.tool_key != item.tool_key or call.purpose not in spec.purposes:
            raise DomainError(ErrorCode.ACL_DENIED, "本用途未获授权")
        if call.classification > spec.classification:
            raise DomainError(ErrorCode.DATA_RESTRICTED, "输入分级超过工具范围")
        if call.deadline <= datetime.now(UTC):
            raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "工具请求已到期")
        self._validate(call.arguments, spec.input_schema)
        # 类型与额外字段先由已登记的结构拒绝。P0 只允许传递数据引用和标量，
        # 不接收整段自然语言，真正的业务查询由受审适配器按固定操作映射。
        pending: list[Any] = [call.arguments]
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
            elif isinstance(value, str) and not _IDENTIFIER.fullmatch(value):
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "工具只接受受限标识值")
        return fingerprint(call.arguments)

    def check_output(self, item: Connector, payload: dict[str, Any]) -> None:
        """校验执行结果协议，不能用任意连接器的响应替换工具输出。

        输出对外提供前仍须完成数据对象级的授权和分类。
        """
        verified = self.resolve(item.tool_key, item.spec)
        if verified.digest() != item.digest():
            raise DomainError(ErrorCode.VERSION_CONFLICT, "连接器已更换")
        self._validate(payload, verified.spec.output_schema)


def require_manifest(tenant: UUID, template: Template, release: ReleaseManifest) -> None:
    """拒绝错误租户、审批过期及清单内容被改写的工具。

    M04 负责锁定发布及其传递依赖。此处再核实本次 M20 修订和 M17 使用的
    结构确实出自同一份审批，避免已有编号被用来发布不同工具。
    """
    if release.tenant_id != tenant:
        raise DomainError(ErrorCode.ACL_DENIED, "审批租户不一致")
    now = datetime.now(UTC)
    if (
        release.state != ReleaseState.PUBLISHED
        or not release.approved_by
        or not isinstance(release.approved_at, datetime)
        or release.approved_at.utcoffset() is None
        or not isinstance(release.approval_expires_at, datetime)
        or release.approval_expires_at.utcoffset() is None
        or not release.approved_at <= now < release.approval_expires_at
        or release.approved_digest != release.content_digest
        or release.compute_digest() != release.content_digest
    ):
        raise DomainError(ErrorCode.APPROVAL_REQUIRED, "工具依赖缺少有效审批")
    if (
        release.resource_kind != "tool"
        or release.resource_key != template.resource_key
        or release.version != template.version
        or fingerprint(release.config) != fingerprint(template.config)
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "工具审批与实际版本不符")
