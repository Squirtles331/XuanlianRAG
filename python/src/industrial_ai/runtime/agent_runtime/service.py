"""M06 的单一智能体执行入口。

独立、工作流和子任务共用相同的输入输出、租户、会话和预算检查。
只经服务端装配的上下文、受控能力和 M03 网关访问外部，状态提交由 M09 完成。
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID

from pydantic import ValidationError

from industrial_ai.contracts.chat import chat_digest, chat_payload
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.contracts.qa import answer_schema
from industrial_ai.platform.model_gateway.contracts import (
    ModelKind,
    ModelProfile,
    ModelRequest,
    ModelResponse,
)
from industrial_ai.platform.security.contracts import DataLevel
from industrial_ai.runtime.agent_registry.contracts import ResourceRef, RevisionSpec
from industrial_ai.runtime.agent_runtime.contracts import (
    AgentInput,
    AgentResult,
    AgentSession,
    RunContext,
)
from industrial_ai.runtime.agent_runtime.schema import validate_payload

if TYPE_CHECKING:
    from sqlalchemy import Connection


class Gateway(Protocol):
    """仅暴露 M03 已治理的调用签名，外部模型适配器不可直接注入策略。

    预算、费用、模型路由与调用审计由网关统一管理。
    """

    def invoke(
        self,
        request: ModelRequest,
        should_cancel: Callable[[], bool] | None = None,
        *,
        pinned_profile: ModelProfile | None = None,
    ) -> ModelResponse:
        """发起受治理的调用，允许执行期间探测取消。

        不允许选择本地权重或提供隐式回退。
        """
        ...


@dataclass(frozen=True, slots=True, repr=False)
class ContextBinding:
    """绑定一次上下文计量的发布、请求摘要及外发前的复核端口。

    画像中的服务端配置不能进入消息或诊断输出。更换画像必须重新规划预算。
    """

    ref: ResourceRef
    task_ref: tuple[UUID, str]
    model: ModelProfile
    max_tokens: int
    request_digest: str
    recheck: Callable[[], None]
    warnings: tuple[str, ...]
    verify_answer: Callable[[dict[str, Any]], AgentResult] | None = None
    guard_commit: Callable[["Connection"], None] | None = None


@dataclass(frozen=True, slots=True, repr=False)
class NoEvidence:
    """受信检索确认没有可用证据时的本地拒答凭据。

    仍绑定运行、任务和发布，不能把权限失败、依赖中断或预算不足当作空命中。
    """

    run_id: UUID
    release_id: UUID
    task_ref: tuple[UUID, str]
    recheck: Callable[[], None]
    guard_commit: Callable[["Connection"], None]


def _refusal(code: str, receipts: tuple[UUID, ...] = ()) -> AgentResult:
    """只展示服务端拒答文案，丢弃不完整或无法核验的回答正文。

    已发生费用仍保留原回执。正常空命中与核验失败的部分结果分开登记。
    """
    return AgentResult(
        answer="现有证据不足，无法回答。"
        if code == "NO_EVIDENCE"
        else "回答引用未能完整核实，已停止交付。",
        structured_output={"outcome": "NO_ANSWER", "claims": []},
        usage_receipt_refs=receipts,
        partial=code != "NO_EVIDENCE",
        warnings=(code,),
    )


@dataclass(frozen=True, slots=True, repr=False)
class PreparedContext:
    """已通过权限与预算检查的上下文，由上游端口按固定依赖组装。

    固定引用必须与注册内容一致。只将已获准的文本传给网关，不转发运行身份字段。
    """

    release_id: UUID
    profile: ResourceRef
    profile_id: UUID
    prompt: ResourceRef
    instructions: str
    content: str
    level: DataLevel
    citations: tuple[UUID, ...] = ()
    binding: ContextBinding | None = None


type Capability = Callable[[RunContext, ResourceRef, AgentInput], AgentResult]
type Strategy = Callable[[RunContext, AgentInput, "Capabilities"], AgentResult]


@dataclass(frozen=True, slots=True)
class RuntimePorts:
    """受信组合根提供的实时端口，不能用请求参数覆盖。

    resolve 必须复核 M05 固定清单及 M01 权限，authorize 还需检查引用、预算和委派。
    begin 在 M09 内先登记唯一意图，返回本次网关请求标识，重复领取必须拒绝。
    """

    resolve: Callable[[RunContext], RevisionSpec]
    authorize: Callable[[RunContext, tuple[UUID, ...]], bool]
    cancelled: Callable[[RunContext], bool]
    assemble: Callable[[RunContext, RevisionSpec, AgentInput], PreparedContext | NoEvidence]
    begin: Callable[[RunContext, str], UUID] | None = None
    gateway: Gateway | None = None
    session: Callable[[RunContext], AgentSession] | None = None
    skill: Capability | None = None
    tool: Capability | None = None
    receipts: Callable[[RunContext, ModelResponse], tuple[UUID, ...]] | None = None


def _not_bound() -> DomainError:
    """能力缺失或未在发布中启用时拒绝使用。

    不能隐式切换其他策略或将空输出标为成功。
    """
    return DomainError(ErrorCode.NODE_DISABLED, "未绑定所需能力")


def _boundary(ctx: RunContext, ports: RuntimePorts, refs: tuple[UUID, ...]) -> None:
    """每次跨端口和返回结果前复查有效期、身份、委派及引用访问权。

    调用期间会话可被撤销，取消和截止时间也不能由嵌套策略刷新。
    """
    now = datetime.now(UTC)
    if ctx.deadline <= now:
        raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "运行已超过授权期限")
    if not ctx.principal.expires_at or ctx.principal.expires_at <= now:
        raise DomainError(ErrorCode.AUTH_INVALID, "身份过期")
    if ports.cancelled(ctx) is not False:
        raise DomainError(ErrorCode.STALE_FENCE, "运行已取消或租约失效")
    if ports.authorize(ctx, refs) is not True:
        raise DomainError(ErrorCode.ACL_DENIED, "当前授权不足")
    if ctx.session_id is not None:
        if ports.session is None:
            raise _not_bound()
        item = ports.session(ctx)
        if (
            item.session_id != ctx.session_id
            or item.tenant_id != ctx.principal.tenant_id
            or item.project_id != ctx.project_id
            or item.principal_id != ctx.principal.principal_id
            or item.agent_id != ctx.agent_id
            or item.expires_at <= now
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "会话范围不匹配")


class Capabilities:
    """本次执行可用的窄接口，调用方只能选择发布时固定的能力键。

    每个操作都复核实时条件，外部动作仅在持久意图已登记后启动。
    """

    def __init__(
        self,
        ctx: RunContext,
        inp: AgentInput,
        spec: RevisionSpec,
        prepared: PreparedContext,
        ports: RuntimePorts,
    ) -> None:
        """绑定不可替换的本次执行范围。

        不通过全局变量存储当前租户、提示词或模型选择。
        """
        self._ctx = ctx
        self._input = inp
        self._spec = spec
        self._prepared = prepared
        self._ports = ports
        self._refs = (*inp.attachments, *inp.context_refs, *prepared.citations)
        self._checked_digest: bytes | None = None

    def _intent(self, slot: str) -> UUID:
        """在跨边界前向 M09 申请一次有记录的动作。

        没有意图端口时不能执行。未知结果由调用方进入对账，禁止此处自动重试。
        """
        _boundary(self._ctx, self._ports, self._refs)
        if self._ports.begin is None:
            raise _not_bound()
        request_id = self._ports.begin(self._ctx, slot)
        if not isinstance(request_id, UUID):
            raise DomainError(ErrorCode.EFFECT_UNKNOWN, "动作意图无法确认")
        return request_id

    def model(self) -> AgentResult:
        """调用受治理模型，并封存已核验问答的完整输出摘要。

        对话策略可以传递本次结果，不允许核验结束后另行拼接未经核对的内容。
        """
        result = self._model()
        if self._prepared.binding is not None and self._prepared.binding.verify_answer is not None:
            self._checked_digest = sha256(result.model_dump_json().encode()).digest()
        return result

    def require_checked(self, result: AgentResult) -> None:
        """确保策略交付的是本次实际核对过的结果。

        同时覆盖原地修改的嵌套 JSON、正文、来源及费用回执。
        """
        if self._checked_digest != sha256(result.model_dump_json().encode()).digest():
            raise DomainError(ErrorCode.CITATION_INVALID, "策略返回了未经核验的回答")

    def _model(self) -> AgentResult:
        """按固定画像和结构化约束构造 M03 对话请求。

        证据问答只交付核验后的断言。不能把入选资料清单直接当作答案出处。
        """
        gateway = self._ports.gateway
        if gateway is None or self._ports.receipts is None:
            raise _not_bound()
        ctx, prepared = self._ctx, self._prepared
        binding = prepared.binding
        payload = chat_payload(
            prepared.instructions,
            self._input.payload,
            prepared.content,
            max_tokens=binding.max_tokens if binding else None,
        )
        if binding is not None:
            # 策略能持有嵌套的业务字典。重新核对实际封装，拒绝计量后替换任务或结构。
            if (
                binding.model.profile_id != prepared.profile_id
                or chat_digest(payload, self._spec.output_schema) != binding.request_digest
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "上下文与已计量请求不一致")
            binding.recheck()

        def cancelled() -> bool:
            """每次实际发送前复核来源和授权，包括适配器的重试。

            此时网关可能已划拨本次费用，复核不得再次占用预算。
            """
            if datetime.now(UTC) >= ctx.deadline or self._ports.cancelled(ctx) is not False:
                return True
            if binding is not None:
                binding.recheck()
            return False

        request = ModelRequest(
            request_id=self._intent("model"),
            tenant_id=ctx.principal.tenant_id,
            principal_id=ctx.principal.principal_id,
            agent_ref=str(ctx.agent_id),
            profile_id=prepared.profile_id,
            kind=ModelKind.CHAT,
            payload=payload,
            data_level=prepared.level,
            purpose=ctx.purpose,
            object_version=binding.task_ref[1] if binding else str(ctx.release_id),
            reservation_id=ctx.budget_ref,
            json_schema=self._spec.output_schema,
            trace_id=ctx.trace_id,
            root_run_id=ctx.root_run_id,
        )
        response = (
            gateway.invoke(request, should_cancel=cancelled, pinned_profile=binding.model)
            if binding
            else gateway.invoke(request, should_cancel=cancelled)
        )
        if response.request_id != request.request_id or response.profile_id != prepared.profile_id:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "响应与已固定请求不符")
        receipts = self._ports.receipts(ctx, response)
        if not receipts or response.usage_status != "settled":
            raise DomainError(ErrorCode.BUDGET_PENDING, "调用费用尚未确认")
        if binding is not None:
            binding.recheck()
        warnings = binding.warnings if binding else ()
        if binding is not None and binding.verify_answer is not None:
            # 先确定真实费用再处置无法核实的输出，避免已结算的问答被误当成可重试。
            # 拒绝自由文本和截断的 JSON，也不把供应商原始响应转交给上游。
            if response.partial or response.structured is None:
                return _refusal("PARTIAL_OUTPUT", receipts)
            try:
                checked = binding.verify_answer(response.structured)
            except DomainError as exc:
                if exc.code == ErrorCode.CITATION_INVALID:
                    return _refusal("CITATION_INVALID", receipts)
                raise
            if not set(checked.citations) <= set(prepared.citations):
                return _refusal("CITATION_INVALID", receipts)
            return AgentResult(
                answer=checked.answer,
                structured_output=checked.structured_output,
                citations=checked.citations,
                citation_details=checked.citation_details,
                usage_receipt_refs=receipts,
                warnings=tuple(dict.fromkeys((*warnings, *checked.warnings))),
            )
        return AgentResult(
            answer=response.content,
            structured_output=response.structured,
            citations=prepared.citations,
            usage_receipt_refs=receipts,
            partial=response.partial,
            warnings=(*warnings, "PARTIAL_OUTPUT") if response.partial else warnings,
        )

    def _invoke(
        self, kind: str, key: str, refs: tuple[ResourceRef, ...], port: Capability | None
    ) -> AgentResult:
        """只根据清单中的已批准引用向绑定端口传递业务输入。

        没有权限的中间结果不能先交给另一个工具再检查。
        """
        ref = next((r for r in refs if r.resource_key == key), None)
        if not ref or port is None:
            raise _not_bound()
        self._intent(kind + "." + key)
        result = AgentResult.model_validate(port(self._ctx, ref, self._input))
        _boundary(self._ctx, self._ports, _references(result))
        return result

    def skill(self, key: str) -> AgentResult:
        """按固定版本调用技能端口。

        不接收脚本或动态类路径。
        """
        return self._invoke("skill", key, self._spec.skill_refs, self._ports.skill)

    def tool(self, key: str) -> AgentResult:
        """使用已经登记的工具引用。

        主要执行约束、额度与外发权限仍由工具端口再次校验。
        """
        return self._invoke("tool", key, self._spec.tool_refs, self._ports.tool)


def _references(result: AgentResult) -> tuple[UUID, ...]:
    """汇集需要在返回前按实时权限复核的引用。

    候选事实继续保留为候选，不在运行服务内作事实确认。
    """
    return (
        *result.citations,
        *result.fact_candidates,
        *result.artifact_refs,
        *result.usage_receipt_refs,
    )


class AgentRuntime:
    """以同一协议执行独立智能体、工作流节点或子运行。

    仅执行已装配的服务器策略，运行状态与故障恢复由 M09 持有。
    """

    def __init__(
        self, ports: RuntimePorts, strategies: Mapping[str, Strategy] | None = None
    ) -> None:
        """复制已审核策略登记表，隔绝装配后调用方的原地修改。

        配置型内置策略统一走 M03，不能被同名注册策略替换。
        """
        self._ports = ports
        self._strategies = dict(strategies or {})

    def execute(self, ctx: RunContext, inp: AgentInput) -> AgentResult:
        """核对授权、固定版本及输入，校验输出和全部引用后再交给上层提交。

        不回显端口异常的原文，不在本地重试外部调用或自行分配预算。
        """
        try:
            return self._execute(RunContext.model_validate(ctx), AgentInput.model_validate(inp))
        except DomainError:
            raise
        except (ValidationError, ValueError, TypeError, OverflowError):
            code = ErrorCode.MODEL_SCHEMA_INVALID
        except (TimeoutError, OSError):
            code = ErrorCode.EFFECT_UNKNOWN
        except Exception:
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        raise DomainError(code, "智能体执行未完成") from None

    def _execute(self, ctx: RunContext, inp: AgentInput) -> AgentResult:
        """在真实调用之前执行完整的合同边界检查。

        运行由服务端生成。子任务必须绑定父运行，禁止借外层运行身份提升权限。
        """
        if (inp.invocation_mode == "standalone" and ctx.parent_run_id is not None) or (
            inp.invocation_mode == "child" and ctx.parent_run_id is None
        ):
            raise DomainError(ErrorCode.DELEGATION_DENIED, "调用模式与运行关系不符")
        inputs = (*inp.attachments, *inp.context_refs)
        _boundary(ctx, self._ports, inputs)
        spec = RevisionSpec.model_validate(self._ports.resolve(ctx))
        spec.check_strategy(frozenset(self._strategies))
        validate_payload(inp.payload, spec.input_schema)
        if inp.expected_schema != spec.output_schema:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "预期输出与发布不一致")
        prepared = self._ports.assemble(ctx, spec, inp)
        qa = spec.output_schema == answer_schema()
        if isinstance(prepared, NoEvidence):
            if (
                not qa
                or spec.context_profile_ref is None
                or spec.retrieval_profile_ref is None
                or prepared.run_id != ctx.run_id
                or prepared.release_id != ctx.release_id
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "拒答与当前任务不一致")
            prepared.recheck()
            _boundary(ctx, self._ports, inputs)
            return _refusal("NO_EVIDENCE")
        verifier = prepared.binding.verify_answer if prepared.binding else None
        if qa and (not prepared.citations or spec.retrieval_profile_ref is None):
            raise DomainError(ErrorCode.NO_EVIDENCE, "问答缺少本次授权证据")
        if qa != (verifier is not None) or (
            prepared.binding is not None and prepared.citations and verifier is None
        ):
            raise DomainError(ErrorCode.NODE_DISABLED, "证据问答必须绑定引用核验端口")
        if (
            prepared.release_id != ctx.release_id
            or prepared.profile != spec.model_profile_ref
            or prepared.prompt != spec.prompt_ref
            or (prepared.binding.ref if prepared.binding else None) != spec.context_profile_ref
            or not isinstance(prepared.level, DataLevel)
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "组装内容与清单不一致")
        _boundary(ctx, self._ports, (*inputs, *prepared.citations))
        capabilities = Capabilities(ctx, inp, spec, prepared, self._ports)
        if spec.type == "configured":
            result = capabilities.model()
        else:
            strategy = self._strategies[spec.execution_strategy]
            result = AgentResult.model_validate(strategy(ctx, inp, capabilities))
        if qa:
            capabilities.require_checked(result)
        if result.structured_output is not None:
            validate_payload(result.structured_output, spec.output_schema)
        elif result.error is None and not result.partial:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "缺少结构化结果")
        _boundary(ctx, self._ports, (*inputs, *_references(result)))
        return result
