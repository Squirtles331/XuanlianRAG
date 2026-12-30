"""工具调用的首次发起、业务连接器合同和只读对账。

只由已登记 M09 动作驱动。网络地址、身份凭据、允许的接口及其实现完全
由部署端提供，连接器不会收到调用者自行选择的 URL 或原始身份上下文。
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING, Any, Literal, Never
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.capabilities.tools.catalog import ToolCatalog
from industrial_ai.capabilities.tools.contracts import (
    Admission,
    Connector,
    Digest,
    EffectReceipt,
    Key,
    ToolCall,
    fingerprint,
)
from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.platform.security.contracts import Action, DataLevel

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


class _Envelope(BaseModel):
    """只接收封闭的数据合同。

    进入每个端口时重新验证类型，禁止隐式补入缺少的授权。
    """

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True, revalidate_instances="always"
    )


class RuntimeReceipt(_Envelope):
    """M09 提供的只读回执投影，禁止接受来自业务请求体的实例。

    参数摘要和槽位从原始意图获取。已提交的结果仍须经原运行接口读取。
    """

    receipt: EffectReceipt
    tenant_id: UUID
    project_id: UUID
    root_run_id: UUID
    slot: str
    args_digest: Digest
    status: Literal["intent", "unknown", "committed"]
    response_ref: UUID | None = None


class ReadRequest(_Envelope):
    """固定操作的一次调用合同。

    仅传递已通过目录校验的业务参数和关联摘要。适配器必须对网络访问实施
    总超时，不跟随跳转，不把服务返回的字符串作为下一次调用的目标。
    """

    operation: Key
    effect_key: Digest
    arguments_digest: Digest
    arguments: dict[str, Any] = Field(repr=False)
    timeout_ms: int = Field(strict=True, ge=1, le=60000)


class BusinessResponse(_Envelope):
    """企业接口响应，含可用于对账的业务来源引用。

    受信适配器解析真实响应和版本，不能在缺失资料时推测内容或生成零值。
    """

    effect_key: Digest
    arguments_digest: Digest
    source_ref: UUID
    source_version: str = Field(strict=True, min_length=1, max_length=128, repr=False)
    classification: DataLevel
    payload: dict[str, Any] = Field(repr=False)


class Finding(_Envelope):
    """供 M09 查看和人工复核的只读结果。

    供应方能回查记录不代表 M09 已经提交成功。禁止据此自动重发或代签。
    """

    receipt: EffectReceipt
    observation: Literal["committed", "provider_evidence", "unconfirmed"]
    response_ref: UUID | None = None
    provider_digest: Digest | None = None


@dataclass(frozen=True, slots=True, repr=False)
class Adapter:
    """经部署白名单绑定的处理器，一份目录修订仅能匹配一个入口。

    MES 和 ERP 只能读取数据。候选写仅限经审批的内部候选存储。
    lookup 只根据稳定键查询对方已登记记录，无查证能力时保持未确认。
    """

    system: Literal["MES", "ERP", "internal"]
    connector: Connector
    submit: Callable[[ReadRequest], BusinessResponse]
    lookup: Callable[[str, int], BusinessResponse | None] | None = None
    timeout_ms: int = 10000

    def __post_init__(self) -> None:
        """在装配环节拒绝无法绑定真实目的地的外部操作。

        不接受任意重试策略或将外部写包装成内部候选。
        """
        entry = Connector.model_validate(self.connector)
        if (
            self.system not in ("MES", "ERP", "internal")
            or type(self.timeout_ms) is not int
            or not 1 <= self.timeout_ms <= 60000
            or not callable(self.submit)
            or (self.lookup is not None and not callable(self.lookup))
            or (self.system == "internal") != (entry.target_digest is None)
            or (self.system != "internal" and entry.spec.risk != "read")
        ):
            raise DomainError(ErrorCode.NODE_DISABLED, "工具适配器未获准入")
        object.__setattr__(self, "connector", entry.model_copy(deep=True))


@dataclass(frozen=True, slots=True, repr=False)
class InvocationPorts:
    """每次操作的受信装配。

    admit 为注册表准入端口。receipt 在给定连接锁定并读取 M09 意图，核对
    执行或对账的工作权、主体、额度和发布。对账也须核对实际目的地外发权。
    output 对返回对象检查来源、分级、项目和实时权限，不产生额外调用。
    """

    admit: Callable[[ToolCall], Admission]
    receipt: Callable[[Connection, ToolCall, bool], RuntimeReceipt]
    output: Callable[[Connection, ToolCall, BusinessResponse], bool]


def _conflict() -> DomainError:
    """统一拒绝调用指纹或回执范围不一致。

    不回显源标识、参数和第三方应答。
    """
    return DomainError(ErrorCode.VERSION_CONFLICT, "工具调用关联不一致", retryable=False)


def _timeout() -> DomainError:
    """发起后不能推断超时的动作未执行。

    交 M09 对账，不自动再次尝试。
    """
    return DomainError(ErrorCode.EFFECT_UNKNOWN, "工具应答尚未确认", retryable=False)


def match_receipt(call: ToolCall, value: RuntimeReceipt) -> RuntimeReceipt:
    """将执行回执严格绑定到当前操作、租户和不可变参数。

    状态只由 M09 读取端提供。未提交回执不能提前暴露结果。
    """
    current = RuntimeReceipt.model_validate(value)
    if (
        current.receipt.effect_key != call.effect_key
        or current.receipt.run_id != call.run_id
        or current.tenant_id != call.tenant_id
        or current.project_id != call.project_id
        or current.root_run_id != call.root_run_id
        or current.slot != "tool." + call.tool_key
        or current.args_digest != fingerprint(call.arguments)
        or (current.status == "committed") != (current.response_ref is not None)
    ):
        raise _conflict()
    return current


def _call_digest(call: ToolCall) -> str:
    """固定工具、版本、智能体、作用域和批准下的全部参数。

    恢复或对账时允许新请求的追踪号，不能借此更换动作范围和预算引用。
    """
    return fingerprint(call.model_dump(mode="json", exclude={"trace_id"}))


class ToolInvocations:
    """受信运行端口只能在唯一发起关联提交后调用一次处理器。

    对象映射和返回结果均不做缓存。失联、超时和应用崩溃时只查证已有动作，
    恢复工作由 M09 接管。
    """

    def __init__(
        self,
        engine: Engine,
        access: "PgAccess",
        catalog: ToolCatalog,
        ports: InvocationPorts,
        adapters: Iterable[Adapter],
    ) -> None:
        """按完整连接器摘要建立部署端白名单。

        不把请求传入的操作键映射到任意网络或脚本。
        """
        self._engine = engine
        self._access = access
        self._catalog = catalog
        self._ports = ports
        self._entries: dict[str, Adapter] = {}
        for adapter in adapters:
            item = adapter.connector
            key = item.digest()
            if (
                key in self._entries
                or self._catalog.resolve(item.tool_key, item.spec).digest() != key
            ):
                raise _conflict()
            self._entries[key] = adapter

    def _adapter(self, identifier: str) -> Adapter:
        """复核装配后的部署配置未被替换。

        找不到受审版本时阻断操作，不能切换到其他处理器。
        """
        adapter = self._entries.get(identifier)
        if adapter is None or adapter.connector.digest() != identifier:
            raise DomainError(ErrorCode.NODE_DISABLED, "业务连接器尚未启用")
        return adapter

    def _receipt(self, conn: Connection, call: ToolCall, *, review: bool) -> RuntimeReceipt:
        """在业务事务中读取已登记动作并核对当前权限。

        对账端口负责重新取得对原动作的读取和查询授权，不借用旧租约。
        """
        if (
            call.principal_id != self._access.principal.principal_id
            or call.tenant_id != self._access.principal.tenant_id
            or call.project_id != self._access.project_id
            or call.trace_id != self._access.trace_id
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "调用范围不符")
        self._access.authorize(
            conn, call.project_id, Action.READ if review else Action.EXECUTE, "1"
        )
        return match_receipt(call, self._ports.receipt(conn, call.model_copy(deep=True), review))

    def _reserve(self, call: ToolCall, admission: Admission) -> EffectReceipt:
        """原子记录本次发起与既有意图的关联。

        即使两名工作进程同时持有同一份意图副本，也只有一方能提交登记。
        若在提交后、请求前崩溃，同样保守地转入对账。
        """
        with self._engine.begin() as conn:
            current = self._receipt(conn, call, review=False)
            if current.status != "intent":
                raise _timeout()
            params = dict(
                tenant=call.tenant_id,
                project=call.project_id,
                run=call.run_id,
                receipt=current.receipt.receipt_id,
                effect=call.effect_key,
                tool=admission.tool_id,
                version=call.version,
                manifest=admission.manifest_id,
                connector=admission.connector.digest(),
                request=_call_digest(call),
                trace=call.trace_id,
            )
            row = conn.scalar(
                text("""
                INSERT INTO tool_invocation_ref(tenant_id,project_id,run_id,receipt_id,
                    effect_key,tool_id,version,manifest_id,connector_digest,call_digest,trace_id)
                SELECT tenant_id,project_id,:run,:receipt,:effect,tool_id,version,
                    manifest_id,connector_digest,:request,:trace FROM tool_revision
                WHERE tenant_id=:tenant AND project_id=:project AND tool_id=:tool
                  AND version=:version AND manifest_id=:manifest AND connector_digest=:connector
                  AND NOT revoked
                ON CONFLICT DO NOTHING RETURNING receipt_id
            """),
                params,
            )
            if row != current.receipt.receipt_id:
                raise _timeout()
            self._access.audit(
                conn, "tool.dispatch", row, allowed=True, reason="ALLOW", version=call.effect_key
            )
            self._access.assert_live(conn)
            return current.receipt

    def _validate(
        self, entry: Connector, call: ToolCall, value: BusinessResponse
    ) -> BusinessResponse:
        """核验业务结果的操作、参数、分类和输出协议。

        使用原版本目录检查，避免供应端混交不同批次或返回越权内容。
        """
        result = BusinessResponse.model_validate(value)
        if result.effect_key != call.effect_key or result.arguments_digest != fingerprint(
            call.arguments
        ):
            raise _conflict()
        if result.classification > entry.spec.classification:
            raise DomainError(ErrorCode.DATA_RESTRICTED, "工具结果超出分级")
        self._catalog.check_output(entry, result.payload)
        return result

    def _authorize_output(self, conn: Connection, call: ToolCall, result: BusinessResponse) -> None:
        """校验真实来源和所有返回对象读取权限。

        授权回调只接收完整响应的副本，不能更改被批准的结果。
        """
        self._access.authorize(conn, result.source_ref, Action.READ, result.source_version)
        if (
            self._ports.output(conn, call.model_copy(deep=True), result.model_copy(deep=True))
            is not True
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "工具结果未获授权")
        self._access.assert_live(conn)

    def invoke(self, call: ToolCall) -> BusinessResponse:
        """执行单次业务动作并返回候选结果。

        异常交给 M09 的 fail 或 unknown 处理。禁止将迟到、超限的应答直接提交。
        """
        call = ToolCall.model_validate(call).model_copy(deep=True)
        try:
            admission = Admission.model_validate(self._ports.admit(call.model_copy(deep=True)))
            entry = admission.connector
            adapter = self._adapter(entry.digest())
            if (
                admission.effect_key != call.effect_key
                or admission.version != call.version
                or admission.arguments_digest != self._catalog.check_call(entry, call)
            ):
                raise _conflict()
            receipt = self._reserve(call, admission)
            if self._ports.admit(call.model_copy(deep=True)) != admission:
                raise _conflict()
            remaining = min(
                adapter.timeout_ms, int((call.deadline - datetime.now(UTC)).total_seconds() * 1000)
            )
            if remaining <= 0:
                raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "工具工作权到期")
            request = ReadRequest(
                operation=entry.spec.operation,
                effect_key=call.effect_key,
                arguments_digest=admission.arguments_digest,
                arguments=call.model_copy(deep=True).arguments,
                timeout_ms=remaining,
            )
            # 请求在数据库事务之外执行。即使适配器超时后返回有效数据，也不能交付。
            started = monotonic()
            raw = adapter.submit(request)
            if (monotonic() - started) * 1000 >= remaining:
                raise _timeout()
            result = self._validate(entry, call, raw)
            if self._ports.admit(call.model_copy(deep=True)) != admission:
                raise _conflict()
            with self._engine.begin() as conn:
                current = self._receipt(conn, call, review=False)
                if current.status != "intent" or current.receipt != receipt:
                    raise _timeout()
                self._authorize_output(conn, call, result)
                if call.deadline <= datetime.now(UTC):
                    raise _timeout()
                self._access.audit(
                    conn,
                    "tool.return",
                    receipt.receipt_id,
                    allowed=True,
                    reason="ALLOW",
                    version=call.effect_key,
                )
            return result
        except DomainError as exc:
            code = exc.code
        except SQLAlchemyError:
            code = ErrorCode.RECOVERY_REQUIRED
        except Exception:
            code = ErrorCode.EFFECT_UNKNOWN
        self._reject(call, code)

    def _reject(self, call: ToolCall, code: ErrorCode) -> Never:
        """拒绝记录不可包含参数、供应方错误或认证信息。

        向上层只返回错误类别和受信关联号，禁止自动发起重复操作。
        """
        self._access.reject(self._engine, "tool.invocation", call.run_id, code)
        detail = ErrorDetail(type="correlation_id", message=str(self._access.trace_id))
        raise DomainError(code, "工具动作未能确认", [detail], retryable=False) from None

    def _history(
        self, call: ToolCall, result: BusinessResponse | None = None
    ) -> tuple[RuntimeReceipt, str]:
        """按持久关联读取目标，不猜测无发起记录的动作结果。

        外部查询前后必须核对受信历史权限，已撤销工具不能继续查阅供应方。
        """
        with self._engine.begin() as conn:
            current = self._receipt(conn, call, review=True)
            row = (
                conn.execute(
                    text("""
                SELECT i.connector_digest,i.call_digest,i.receipt_id,i.manifest_id,
                       i.tool_id,t.row_version
                  FROM tool_invocation_ref i JOIN tool_revision r
                    ON (i.tenant_id,i.project_id,i.tool_id,i.version)=
                       (r.tenant_id,r.project_id,r.tool_id,r.version)
                  JOIN tool_definition t
                    ON (t.tenant_id,t.project_id,t.id)=(i.tenant_id,i.project_id,i.tool_id)
                 WHERE i.tenant_id=:tenant AND i.project_id=:project AND i.run_id=:run
                   AND i.effect_key=:key AND i.version=:version AND NOT r.revoked
                   AND r.manifest_id=i.manifest_id AND r.connector_digest=i.connector_digest
                 FOR SHARE OF r,t
            """),
                    dict(
                        tenant=call.tenant_id,
                        project=call.project_id,
                        run=call.run_id,
                        key=call.effect_key,
                        version=call.version,
                    ),
                )
                .mappings()
                .first()
            )
            if (
                row is None
                or row["receipt_id"] != current.receipt.receipt_id
                or row["call_digest"] != _call_digest(call)
            ):
                raise _conflict()
            self._access.authorize(conn, row["manifest_id"], Action.READ, str(call.version))
            self._access.authorize(conn, row["tool_id"], Action.READ, str(row["row_version"]))
            # 对账不得凭旧的执行权限发起网络请求。按原始连接器版本复核访问及外发，
            # 返回结果时同样重验，不重复申请业务执行权或重新登记动作。
            if current.status == "unknown":
                adapter = self._adapter(str(row["connector_digest"]))
                if adapter.lookup is not None:
                    item = adapter.connector
                    ref = item.spec.connector_id
                    version = str(item.spec.connector_version)
                    self._access.authorize(conn, ref, Action.READ, version)
                    if item.target_digest is not None:
                        self._access.authorize(conn, ref, Action.EGRESS, version)
            if result is not None:
                self._authorize_output(conn, call, result)
            self._access.assert_live(conn)
            self._access.audit(
                conn,
                "tool.reconcile",
                current.receipt.receipt_id,
                allowed=True,
                reason="ALLOW",
                version=call.effect_key,
            )
            return current, str(row["connector_digest"])

    def reconcile(self, call: ToolCall) -> Finding:
        """只查询已有动作，绝不重复业务请求或自行更改 M09 终态。

        已提交时返回已授权引用。结果不明时允许按本次独立查询授权寻找证据，
        只保留指纹供后续人工对账。未知或缺少回查能力时继续保持未确认。
        """
        call = ToolCall.model_validate(call).model_copy(deep=True)
        try:
            current, identifier = self._history(call)
            if current.status == "committed":
                return Finding(
                    receipt=current.receipt,
                    observation="committed",
                    response_ref=current.response_ref,
                )
            if current.status == "unknown":
                adapter = self._adapter(identifier)
                if adapter.lookup is not None:
                    started = monotonic()
                    response = adapter.lookup(call.effect_key, adapter.timeout_ms)
                    if response is not None and (monotonic() - started) * 1000 < adapter.timeout_ms:
                        result = self._validate(adapter.connector, call, response)
                        if self._history(call, result) != (current, identifier):
                            raise _conflict()
                        return Finding(
                            receipt=current.receipt,
                            observation="provider_evidence",
                            provider_digest=fingerprint(result.model_dump(mode="json")),
                        )
            return Finding(receipt=current.receipt, observation="unconfirmed")
        except DomainError as exc:
            code = exc.code
        except SQLAlchemyError:
            code = ErrorCode.RECOVERY_REQUIRED
        except Exception:
            code = ErrorCode.EFFECT_UNKNOWN
        self._reject(call, code)
