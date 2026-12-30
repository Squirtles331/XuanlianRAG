"""M03 模型网关：治理前置、路由回退、结构化校验、流式与成本结算（WP-016）。

实现 M03-R01/R02 与 05/06/07 契约：
- 所有调用前置：M01 外发判定（分级/目的地/用途/版本/主体/区域）与
  M02 预算校验 + 最坏费用原子预占；无授权/无预算/价格未知 fail-closed。
  治理端口注入，不直接 import M01/M02 实现模块。
- 调用后按实际 usage 结算（幂等回执，重复响应不重复计费）；失败释放
  未用预留；流中断/取消 → PENDING 对账（未知费用绝不伪造零）。
- 路由：显式画像白名单 → Agent 默认 → 企业默认，硬限制封顶；回退链
  同能力同授权域（Embedding 仅同已验证向量空间，跨空间绝不隐式替换）；
  有输出后禁止跨模型拼接流；回退经审计可追溯。
- 非流式/流式 chat：流式 SSE 逐块解析、首输出前受控重试（429 尊重
  Retry-After + 指数退避）、断流 partial 明确标识、首输出后绝不换模型
  续流；json_schema 输出完整校验（类型/必需/约束），失败
  MODEL_SCHEMA_INVALID；空/非法响应可诊断失败。
- 输入/输出/批量边界发送前拒绝（避免无效付费调用）；速率/并发配额
  扣减一致；日志/审计无 secret 与 payload 原文。
- 整改闭环（A18 DS-0021）：F1 model 由画像强制注入（载荷同名字段拒绝）；
  F2 生命周期钩子缺失 fail-closed；F4 显式路由白名单缺省拒绝；F6 中间
  尝试对账登记；F7 流式 429 Retry-After + 退避；F8 路由/resolve 失败
  审计且链中回退；F9 缺省内联目录生产硬闸；F10 见 schema_validation。
"""

import json
import math
import time
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, TypeVar
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.platform.model_gateway.adapter import (
    SecretProvider,
    StreamInterrupted,
)
from industrial_ai.platform.model_gateway.contracts import (
    AttemptRecord,
    CapabilityModelResponse,
    GatewayError,
    ModelKind,
    ModelProfile,
    ModelRequest,
    ModelResponse,
    ProviderAdapter,
    RerankCandidate,
    RerankOutcome,
    StreamEvent,
)
from industrial_ai.platform.model_gateway.egress_control import OutboundGuard
from industrial_ai.platform.model_gateway.embedding_rerank import (
    EmbeddingApiAdapter,
    RerankerApiAdapter,
    build_capability_payload,
)
from industrial_ai.platform.model_gateway.endpoints import (
    ProviderCatalog,
    ResolvedProvider,
)
from industrial_ai.platform.model_gateway.routing import RoutePolicy
from industrial_ai.platform.model_gateway.schema_validation import (
    MAX_DEPTH,
    SchemaValidationError,
    unique_object,
    validate_instance,
)
from industrial_ai.platform.resources.budget import PriceRegistry
from industrial_ai.platform.security.contracts import DataLevel

# 回退链可继续尝试的错误分类：仅限明确的瞬时性失败（限流/服务端不可用）。
# 权限/配额/预算/参数/schema 错误不回退（换画像不改变结果，徒耗预算）。
FALLBACK_ELIGIBLE = frozenset({ErrorCode.RATE_LIMIT, ErrorCode.PROVIDER_UNAVAILABLE})

# Reranker 失败可受控降级为既有 RRF 融合分的失败分类（WP-017）。
# 治理拒绝（EGRESS_DENIED/PRICE_UNKNOWN/QUOTA_EXCEEDED/…）不在此列：不能被
# 伪装成「重排降级」而掩盖安全/预算失败；关键业务 rerank_required=True 时
# 任何失败都直接阻塞，不产生降级成功。
RERANK_DEGRADATION_ELIGIBLE = frozenset(
    {
        ErrorCode.PROVIDER_AUTH,
        ErrorCode.PROVIDER_UNAVAILABLE,
        ErrorCode.RATE_LIMIT,
        ErrorCode.MODEL_SCHEMA_INVALID,
    }
)

# 响应子类透传（_record_cost 不改变调用方拿到的具体响应类型）。
_ResponseT = TypeVar("_ResponseT", bound=ModelResponse)

# 需要 messages 载荷的能力（chat 协议族）。
_CHAT_KINDS = frozenset({ModelKind.CHAT, ModelKind.JUDGE, ModelKind.VLM, ModelKind.OCR})


class GatewayPolicyPort:
    """治理端口基线：外发判定、预算校验与 M02 生命周期钩子（生产接 M01/M02）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        egress_checker: Callable[[ModelRequest, ModelProfile], None] | None = None,
        budget_checker: Callable[[ModelRequest, ModelProfile], None] | None = None,
        *,
        reserve: Callable[[ModelRequest, ModelProfile], Any] | None = None,
        settle: Callable[..., Any] | None = None,
        release: Callable[..., None] | None = None,
        settle_pending: Callable[..., None] | None = None,
        audit: Callable[..., None] | None = None,
        quota_acquire: Callable[..., None] | None = None,
        quota_release: Callable[..., None] | None = None,
        record_attempt: (Callable[[ModelRequest, ModelProfile, Any, int, str], None] | None) = None,
    ) -> None:
        """注入判定函数与 M02 生命周期钩子（生命周期钩子缺失即 fail-closed）。

        参数:
            egress_checker: (request, profile) → 放行 None/拒绝抛 DomainError。
            budget_checker: (request, profile) → 放行 None/拒绝抛 DomainError。
            reserve: (request, profile) → BudgetReservation（最坏预占）。
            settle: (request, profile, reservation, response) → 实际结算。
            release: (request, profile, reservation) → 失败释放。
            settle_pending: (request, profile, reservation, reason) → 未知对账。
            audit: (action, allowed, reason, details, request) → 审计记录。
            quota_acquire/quota_release: (tenant_id, profile) → 配额占用/释放。
            record_attempt: 中间尝试对账登记（F6 接入点，可选——缺失时
                网关内存登记仍生效，M02 对账口径扩展合并后落账）。
        """
        self._egress = egress_checker
        self._budget = budget_checker
        self._reserve_fn = reserve
        self._settle_fn = settle
        self._release_fn = release
        self._pending_fn = settle_pending
        self._audit_fn = audit
        self._quota_acquire = quota_acquire
        self._quota_release = quota_release
        self._attempt_fn = record_attempt

    def check_egress(self, request: ModelRequest, profile: ModelProfile) -> None:
        """外发判定：注入实现缺失时按 fail-closed 拒绝（治理不可省略）。

        参数: request: ModelRequest。profile: ModelProfile。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        if self._egress is None:
            raise DomainError(ErrorCode.EGRESS_DENIED, "治理端口未接入，外发默认拒绝")
        self._egress(request, profile)

    def check_budget(self, request: ModelRequest, profile: ModelProfile) -> None:
        """预算校验：注入实现缺失时拒绝（不自动调用付费 API）。

        参数: request: ModelRequest。profile: ModelProfile。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        if self._budget is None:
            raise DomainError(ErrorCode.PRICE_UNKNOWN, "预算端口未接入，付费调用默认拒绝")
        self._budget(request, profile)

    def reserve(self, request: ModelRequest, profile: ModelProfile) -> Any:
        """最坏费用预占（F2 整改：生命周期钩子缺失即 fail-closed 拒绝）。

        四钩子（reserve/settle/release/settle_pending）共同构成 M02 结算
        生命周期，任一缺失都不允许外发——否则调用真实发生却零预算零结算，
        usage_status 假标 settled（费用不可追）。与 checker 缺失同口径拒绝。

        参数: request: ModelRequest。profile: ModelProfile。
        返回: Any: 预留对象（钩子注入）。
        异常:
            DomainError: PRICE_UNKNOWN——生命周期钩子未完整接入，付费调用拒绝。
        """
        if (
            self._reserve_fn is None
            or self._settle_fn is None
            or self._release_fn is None
            or self._pending_fn is None
        ):
            raise DomainError(
                ErrorCode.PRICE_UNKNOWN,
                "M02 预算生命周期钩子未完整接入，付费调用默认拒绝",
            )
        return self._reserve_fn(request, profile)

    def settle(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        reservation: Any,
        response: ModelResponse,
    ) -> Any:
        """实际用量结算（F2 整改：结算钩子缺失拒绝，禁止伪造 settled）。

        参数: request/profile/reservation/response: 结算上下文。
        返回: Any: 结算回执（钩子注入）。
        异常:
            DomainError: PRICE_UNKNOWN——结算钩子未接入（纵深防御）。
        """
        if self._settle_fn is None:
            raise DomainError(
                ErrorCode.PRICE_UNKNOWN,
                "M02 结算钩子未接入，禁止伪造结算",
            )
        return self._settle_fn(request, profile, reservation, response)

    def release(self, request: ModelRequest, profile: ModelProfile, reservation: Any) -> None:
        """失败释放未用预留（F2 整改：有预留而释放钩子缺失即拒绝，防预留泄漏）。

        参数: request/profile/reservation: 释放上下文。
        异常:
            DomainError: PRICE_UNKNOWN——释放钩子未接入（纵深防御）。
        """
        if reservation is None:
            return
        if self._release_fn is None:
            raise DomainError(
                ErrorCode.PRICE_UNKNOWN,
                "M02 释放钩子未接入，预留无法释放",
            )
        self._release_fn(request, profile, reservation)

    def settle_pending(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        reservation: Any,
        reason: str,
    ) -> None:
        """未知费用转 PENDING 对账（F2 整改：有预留而对账钩子缺失即拒绝）。

        参数: request/profile/reservation/reason: 对账上下文。
        异常:
            DomainError: PRICE_UNKNOWN——对账钩子未接入（纵深防御）。
        """
        if reservation is None:
            return
        if self._pending_fn is None:
            raise DomainError(
                ErrorCode.PRICE_UNKNOWN,
                "M02 对账钩子未接入，未知费用不可追",
            )
        self._pending_fn(request, profile, reservation, reason)

    def record_attempt(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        reservation: Any,
        attempt_no: int,
        outcome: str,
    ) -> None:
        """中间尝试对账登记（F6 接入点；钩子缺失时网关内存登记仍生效）。

        参数:
            request: 模型请求。
            profile: 当前画像。
            reservation: 预留（可为 None）。
            attempt_no: 尝试序号（1 起）。
            outcome: 可诊断分类（timeout/network/server_error/rate_limit/…）。
        """
        if self._attempt_fn is not None:
            self._attempt_fn(request, profile, reservation, attempt_no, outcome)

    def audit(
        self,
        action: str,
        allowed: bool,
        reason: str,
        details: dict[str, Any] | None = None,
        request: ModelRequest | None = None,
    ) -> None:
        """审计记录（未接入钩子时跳过）。

        参数: action/allowed/reason/details/request: 审计内容。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        if self._audit_fn is not None:
            self._audit_fn(action, allowed, reason, details, request)

    def quota_acquire(self, request: ModelRequest, profile: ModelProfile) -> None:
        """速率/并发配额占用（未接入钩子时跳过）。

        参数: request: ModelRequest。profile: ModelProfile。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        if self._quota_acquire is not None:
            self._quota_acquire(request.tenant_id, profile)

    def quota_release(self, request: ModelRequest, profile: ModelProfile) -> None:
        """速率/并发配额释放（与占用严格对称）。

        参数: request: ModelRequest。profile: ModelProfile。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        if self._quota_release is not None:
            self._quota_release(request.tenant_id, profile)


class ModelGateway:
    """统一模型网关：路由/回退/治理前置/结构化校验/流式/成本结算。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        adapter: ProviderAdapter,
        profiles: list[ModelProfile],
        prices: PriceRegistry,
        policy: GatewayPolicyPort,
        secrets: SecretProvider,
        *,
        catalog: ProviderCatalog | None = None,
        route_policy: RoutePolicy | None = None,
        clock: Callable[[], float] | None = None,
        now_fn: Callable[[], datetime] | None = None,
        schema_validator: Callable[..., list[str]] = validate_instance,
        stream_retries: int = 2,
        sleep_fn: Callable[[float], None] | None = None,
        stream_backoff_seconds: float = 0.2,
        stream_retry_after_cap_seconds: float = 30.0,
        egress_guard: OutboundGuard | None = None,
    ) -> None:
        """注入适配器、画像集、价格、治理端口与可选装配（全部可测）。

        参数:
            adapter: 提供商适配器（真实 HTTPX 栈，传输可注入）。
            profiles: 已发布画像列表（路由链候选）。
            prices: M02 价格注册表（成本记录与价格已知校验）。
            policy: 治理端口（M01 外发 + M02 预算/结算钩子）。
            secrets: 密钥端口（网关保留，供适配器装配时复用）。
            catalog: 提供商目录（None 时按画像合成内联目录——合成目录
                用途批准为空集且受出站守卫校验；生产硬闸在治理端口：
                StandardGovernancePort 拒绝内联端点，见 governance.py）。
            route_policy: 路由策略（None 时按画像构建默认策略；白名单
                已配置时显式路由强制登记，F4）。
            clock: 单调时钟（延迟统计/预算，测试可注入固定时钟）。
            now_fn: UTC 时间源（响应时间戳，测试可注入固定时间）。
            schema_validator: JSON Schema 校验函数（默认内置子集实现）。
            stream_retries: 流式首输出前的同画像重试次数上限。
            sleep_fn: 睡眠函数（流式首输出前退避用，测试可注入记录器）。
            stream_backoff_seconds: 流式首输出前重试的指数退避基础间隔。
            stream_retry_after_cap_seconds: 流式 429 Retry-After 解析上限。
            egress_guard: 出站守卫（缺省合成目录的端点校验用；None 时
                严格缺省——https 强制 + 私网拒绝 + 真实 DNS 校验）。
        """
        self._adapter = adapter
        self._profiles = list(profiles)
        self._prices = prices
        self._policy = policy
        self._secrets = secrets
        if catalog is None:
            # 缺省合成目录（测试/单机基线）：用途批准空集（fail-closed），
            # 端点经出站守卫校验；生产硬闸在治理端口（拒绝内联端点）。
            catalog = ProviderCatalog.from_profiles(
                self._profiles, wildcard_purposes=False, guard=egress_guard
            )
        self._catalog = catalog
        self._route = route_policy or RoutePolicy(self._profiles)
        self._clock = clock or time.monotonic
        self._now = now_fn or (lambda: datetime.now(UTC))
        self._schema = schema_validator
        self._stream_retries = stream_retries
        self._sleep = sleep_fn or time.sleep
        self._stream_backoff = stream_backoff_seconds
        self._stream_retry_after_cap = stream_retry_after_cap_seconds
        # F6：中间尝试对账登记（内存先行；M02 对账口径扩展合并后落账）。
        self._attempts: list[AttemptRecord] = []

    def invoke(
        self,
        request: ModelRequest,
        should_cancel: Callable[[], bool] | None = None,
        *,
        pinned_profile: ModelProfile | None = None,
    ) -> CapabilityModelResponse:
        """执行一次受治理的模型调用（路由→治理→调用→校验→结算）。

        参数:
            request: 模型请求（显式画像可选，缺省走 Agent/企业默认）。
            should_cancel: 取消探针（True 时中止，费用未知转 PENDING）。
            pinned_profile: 上下文计量时固定的完整对话画像，禁止未重新计量的回退。

        返回:
            ModelResponse: 规范化响应（含成本与结算状态）。

        异常:
            GatewayError/DomainError: 治理拒绝/全链不可用/结构化或维度校验失败。
        """
        try:
            chain, _reason = self._route.route(request)
            if pinned_profile is not None:
                # 仍先执行受控路由。画像修订、窗口或实际模型变化都会使既有计量失效，
                # 因此不能用备选模型继续消费原请求的输入窗口和费用额度。
                if (
                    request.kind != ModelKind.CHAT
                    or request.profile_id != pinned_profile.profile_id
                    or not chain
                    or chain[0] != pinned_profile
                ):
                    raise GatewayError(
                        ErrorCode.VERSION_CONFLICT, "上下文计量画像已变更", request.request_id
                    )
                chain = chain[:1]
        except DomainError as exc:
            # F8：路由失败（ACL_DENIED/画像不存在）审计后上抛（拒绝路径可追溯）。
            self._policy.audit(
                "model_gateway.route",
                False,
                f"{exc.code.value}: {exc.message}",
                request=request,
            )
            raise
        last_error: DomainError | None = None
        for index, profile in enumerate(chain):
            if index > 0:
                # WP-017 纵深防御：路由策略之外在网关再次核对 Embedding 回退
                # 必须同已验证向量空间（space/dimensions/metric 三者一致），
                # 防止自定义 RoutePolicy 或画像错配导致跨空间隐式替换。
                if request.kind == ModelKind.EMBEDDING:
                    primary_meta = chain[0].embedding_space_meta()
                    current_meta = profile.embedding_space_meta()
                    if (
                        primary_meta is None
                        or current_meta is None
                        or (
                            primary_meta.space,
                            primary_meta.dimensions,
                            primary_meta.metric,
                        )
                        != (
                            current_meta.space,
                            current_meta.dimensions,
                            current_meta.metric,
                        )
                    ):
                        raise GatewayError(
                            ErrorCode.EMBED_SPACE_MISMATCH,
                            "跨向量空间回退被拒绝（不得隐式替换）",
                            request.request_id,
                            details=[
                                ErrorDetail(
                                    type="cross_space_fallback",
                                    message="space/dimensions/metric mismatch",
                                )
                            ],
                            retryable=False,
                        )
                # 回退发生即审计（可追溯；非流式路径无已产出内容，允许回退）。
                fallback_details: dict[str, Any] = {
                    "from": str(chain[index - 1].profile_id),
                    "error": last_error.code.value if last_error else "unknown",
                }
                if request.kind == ModelKind.EMBEDDING:
                    space_meta = profile.embedding_space_meta()
                    if space_meta is not None:
                        fallback_details["vector_space"] = space_meta.model_dump(mode="json")
                self._policy.audit(
                    "model_gateway.fallback",
                    True,
                    f"回退到画像 {profile.profile_id}",
                    details=fallback_details,
                    request=request,
                )
            try:
                # F8：链中 resolve 失败（停用/端点未注册/出站拒绝）审计后
                # 继续回退到下一画像，而不是整链中断。
                resolved = self._catalog.resolve(profile)
                if pinned_profile is not None and (
                    resolved.provider is None
                    or resolved.endpoint.base_url != pinned_profile.api_endpoint
                    or request.purpose not in resolved.provider.approved_purposes
                ):
                    raise GatewayError(
                        ErrorCode.EGRESS_DENIED, "上下文外发目的地或用途不符", request.request_id
                    )
            except DomainError as exc:
                last_error = exc
                self._policy.audit(
                    "model_gateway.catalog",
                    False,
                    f"{exc.code.value}: {exc.message}",
                    request=request,
                )
                if exc.code not in FALLBACK_ELIGIBLE or not exc.retryable:
                    raise
                continue
            try:
                return self._invoke_once(request, profile, resolved, should_cancel)
            except DomainError as exc:
                last_error = exc
                # 仅瞬时性失败可回退；权限/配额/参数/schema 错误直接上抛
                # （_invoke_once 内部已审计拒绝路径）。
                if exc.code not in FALLBACK_ELIGIBLE or not exc.retryable:
                    raise
        raise last_error or GatewayError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            "模型路由链全部不可用",
            request.request_id,
            retryable=True,
        )

    def stream(
        self,
        request: ModelRequest,
        should_cancel: Callable[[], bool] | None = None,
    ) -> "ModelStream":
        """发起一次受治理的流式调用（返回可迭代事件流，结算在流内完成）。

        参数:
            request: 模型请求（流式 chat；json_schema 模式在收尾统一校验）。
            should_cancel: 取消探针（True 时中止，费用未知转 PENDING）。

        返回:
            ModelStream: 流事件迭代器（token.delta/usage.updated/done/error/partial）。
        """
        try:
            chain, _reason = self._route.route(request)
        except DomainError as exc:
            # F8：路由失败审计后上抛（拒绝路径可追溯）。
            self._policy.audit(
                "model_gateway.route",
                False,
                f"{exc.code.value}: {exc.message}",
                request=request,
            )
            raise
        return ModelStream(self, request, chain, should_cancel)

    def _invoke_once(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        resolved: ResolvedProvider,
        should_cancel: Callable[[], bool] | None = None,
    ) -> CapabilityModelResponse:
        """单画像执行：边界校验→治理前置→预占→调用→校验→结算/释放。

        参数:
            request: 模型请求。
            profile: 当前画像。
            resolved: 路由解析结果（端点/secret 引用）。
            should_cancel: 取消探针。

        返回:
            ModelResponse: 规范化响应。

        异常:
            GatewayError: 治理拒绝/调用失败/校验失败（可重试性已标注）。
        """
        # 1. 请求边界与安全校验（发送前拒绝，避免无效付费调用）。
        # 2. M01 外发判定 + M02 预算校验（fail-closed）。
        # 3. M02 最坏费用预占 + 速率/并发配额占用。
        # 治理前置失败同样审计（拒绝路径可追溯，不只覆盖调用失败）。
        started = self._clock()
        reservation = None
        # D-034-01：仅当本画像 quota_acquire 成功占用槽位后才允许释放。
        # quota_acquire 抛 QUOTA_EXCEEDED（并发已满/限流拒入）时未占用任何
        # 槽位，若 finally 仍无条件 release 会误减外层在途调用的占用计数，
        # 令后续并发调用绕过上限；因此用显式成功标记保证占用/释放严格对称。
        quota_acquired = False
        try:
            self._validate_request(request, profile, resolved)
            self._policy.check_egress(request, profile)
            self._policy.check_budget(request, profile)
            reservation = self._policy.reserve(request, profile)
            self._policy.quota_acquire(request, profile)
            quota_acquired = True
            payload = self._build_payload(request, profile)

            def on_attempt(attempt_no: int, outcome: str) -> None:
                """适配器中间尝试回调：登记对账（F6，未知费用可追溯）。

                参数:
                    attempt_no: 被放弃尝试序号（1 起）。
                    outcome: 可诊断分类（timeout/network/server_error/rate_limit）。
                """
                self._record_attempt(request, profile, reservation, attempt_no, outcome)

            raw = self._adapter.execute(
                profile,
                resolved,
                payload,
                correlation_id=request.request_id,
                should_cancel=should_cancel,
                on_attempt=on_attempt,
            )
            response = self._normalize(request, profile, raw)
            response = self._record_cost(request, profile, response)
            response = response.model_copy(
                update={"latency_ms": int((self._clock() - started) * 1000)}
            )
            # 4. 实际用量结算（幂等回执），随后审计放行。
            self._policy.settle(request, profile, reservation, response)
            self._policy.audit(
                "model_gateway.invoke",
                True,
                "调用成功并结算",
                details=self._success_audit_details(profile, response),
                request=request,
            )
            return response
        except DomainError as exc:
            # 5. 失败处理：费用未知 → PENDING 对账；其余 → 释放未用预留。
            if reservation is not None:
                # 对话已收到协议响应但无法信任结束原因或用量时保留预占。
                # 向量和重排沿用 WP-017 的非法协议响应释放规则。
                chat_unknown = request.kind in _CHAT_KINDS and any(
                    item.type == "malformed_response" for item in exc.details
                )
                if exc.code == ErrorCode.EFFECT_UNKNOWN or chat_unknown:
                    self._policy.settle_pending(request, profile, reservation, str(exc.code))
                else:
                    self._policy.release(request, profile, reservation)
            self._policy.audit(
                "model_gateway.invoke",
                False,
                f"{exc.code.value}: {exc.message}",
                request=request,
            )
            raise
        finally:
            # 配额释放与占用严格对称：只有本画像 acquire 成功才 release；
            # acquire 被拒（QUOTA_EXCEEDED/RATE_LIMIT）时不得触碰外层槽位。
            if quota_acquired:
                self._policy.quota_release(request, profile)

    def rerank_with_degradation(
        self,
        request: ModelRequest,
        *,
        rrf_scores: Sequence[float] | None = None,
        rerank_required: bool = True,
        should_cancel: Callable[[], bool] | None = None,
    ) -> RerankOutcome:
        """执行外部重排并在允许时按既有 RRF 融合分受控降级（WP-017）。

        冻结契约 05：Rerank 失败允许基于既有 RRF 降级并保留来源、降级记录；
        关键业务需要 rerank 时阻塞。本方法不把 RRF 融合分当作重排分数：
        降级结果 ``degraded=True``、``source="rrf"``、每个候选
        ``score_source="rrf"``，并写 ``model_gateway.rerank_degraded`` 审计。
        ``rerank_required=True``（缺省，保守）时任何失败都上抛（阻塞）并写
        ``model_gateway.rerank_blocked`` 审计；治理拒绝永不被降级掩盖。

        参数:
            request: RERANKER 模型请求（query/documents/top_n）。
            rrf_scores: 既有 RRF 融合分（按请求 documents 顺序一一对应）；
                仅在允许降级且外部重排失败时使用；必须为与 documents 等长
                的有限数值序列。
            rerank_required: 业务是否关键依赖重排（True=失败阻塞）。
            should_cancel: 取消探针。

        返回:
            RerankOutcome: 成功（source=reranker）或受控降级（source=rrf）。

        异常:
            GatewayError: 请求非法/RRF 降级分非法/关键重排失败（阻塞）/
                治理拒绝/无既有 RRF 结果可降级。
        """
        if request.kind != ModelKind.RERANKER:
            raise GatewayError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "仅 Reranker 请求可调用重排降级接口",
                request.request_id,
                details=[ErrorDetail(type="invalid_request", message="kind")],
                retryable=False,
            )
        # 发送前请求形态预校验：防止「请求本身非法」被误判为外部重排失败
        # 而落到 RRF 降级产生假成功（非法输入绝不降级成功）。
        chain, _reason = self._route.route(request)
        if request.kind == ModelKind.RERANKER and chain:
            RerankerApiAdapter().validate_request(request.payload, chain[0], request.request_id)
        try:
            response = self.invoke(request, should_cancel=should_cancel)
        except DomainError as exc:
            if rerank_required:
                self._policy.audit(
                    "model_gateway.rerank_blocked",
                    False,
                    f"关键业务需要重排，重排失败阻塞: {exc.code.value}",
                    details={
                        "error": exc.code.value,
                        "rerank_required": True,
                        "source": "none",
                    },
                    request=request,
                )
                raise
            if rrf_scores is None or exc.code not in RERANK_DEGRADATION_ELIGIBLE:
                # 无既有 RRF 结果可降级，或失败属治理/预算拒绝：不得降级掩盖。
                self._policy.audit(
                    "model_gateway.rerank_blocked",
                    False,
                    f"重排失败且不可降级: {exc.code.value}",
                    details={
                        "error": exc.code.value,
                        "rerank_required": False,
                        "source": "none",
                    },
                    request=request,
                )
                raise
            candidates = self._rrf_degradation_candidates(request, rrf_scores)
            self._policy.audit(
                "model_gateway.rerank_degraded",
                True,
                "重排失败，基于既有 RRF 融合分降级（source=rrf，非重排分数）",
                details={
                    "error": exc.code.value,
                    "source": "rrf",
                    "score_source": "rrf",
                    "candidate_count": len(candidates),
                    "rerank_required": False,
                },
                request=request,
            )
            return RerankOutcome(
                candidates=tuple(candidates),
                degraded=True,
                rerank_required=False,
                source="rrf",
                degradation_reason=exc.code.value,
                error_code=exc.code.value,
            )
        if (
            response.rerank_indices is None
            or response.scores is None
            or len(response.rerank_indices) != len(response.scores)
        ):
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "重排响应缺少已验证索引/分数",
                request.request_id,
                details=[ErrorDetail(type="rerank_result", message="missing")],
                retryable=False,
            )
        ranked_candidates = tuple(
            RerankCandidate(index=idx, score=float(score), score_source="reranker")
            for idx, score in zip(response.rerank_indices, response.scores, strict=True)
        )
        return RerankOutcome(
            response=response,
            candidates=ranked_candidates,
            degraded=False,
            rerank_required=rerank_required,
            source="reranker",
        )

    def _rrf_degradation_candidates(
        self, request: ModelRequest, rrf_scores: Sequence[float]
    ) -> list[RerankCandidate]:
        """校验既有 RRF 融合分并构造降级候选（来源显式标记 rrf）。

        参数:
            request: RERANKER 请求（documents 为计数依据）。
            rrf_scores: 既有 RRF 融合分序列。

        返回:
            list[RerankCandidate]: index=文档位置、score=既有 RRF 分、
                score_source="rrf" 的候选（保留既有顺序）。

        异常:
            GatewayError: MODEL_SCHEMA_INVALID——数量不符或非有限数值。
        """
        documents = request.payload.get("documents")
        doc_count = len(documents) if isinstance(documents, list) else 0
        try:
            values = list(rrf_scores)
        except TypeError as exc:
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "RRF 降级分必须为数值序列",
                request.request_id,
                details=[ErrorDetail(type="rrf_scores", message="type")],
                retryable=False,
            ) from exc
        if len(values) != doc_count or doc_count == 0:
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "RRF 降级分数量与 documents 不一致",
                request.request_id,
                details=[
                    ErrorDetail(
                        type="rrf_scores",
                        message=f"expected={doc_count} actual={len(values)}",
                    )
                ],
                retryable=False,
            )
        candidates: list[RerankCandidate] = []
        for index, score in enumerate(values):
            if (
                isinstance(score, bool)
                or not isinstance(score, (int, float))
                or not math.isfinite(float(score))
            ):
                raise GatewayError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "RRF 降级分非法（必须为有限数值）",
                    request.request_id,
                    details=[ErrorDetail(type="rrf_scores", message="not_finite_number")],
                    retryable=False,
                )
            candidates.append(RerankCandidate(index=index, score=float(score), score_source="rrf"))
        return candidates

    def _success_audit_details(
        self, profile: ModelProfile, response: ModelResponse
    ) -> dict[str, Any]:
        """构造成功调用的最小脱敏审计元数据（无原文/secret）。

        参数:
            profile: 成交画像。
            response: 规范化响应。

        返回:
            dict: 计费口径/用量来源/向量空间 meta/重排结果计数等最小元数据。
        """
        details: dict[str, Any] = {
            "price_revision": getattr(response, "price_revision", None) or profile.price_revision,
            "usage_source": getattr(response, "usage_source", "provider"),
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
        }
        embedding_space = getattr(response, "embedding_space", None)
        if embedding_space is not None:
            details["vector_space"] = embedding_space.model_dump(mode="json")
        rerank_indices = getattr(response, "rerank_indices", None)
        if rerank_indices is not None:
            details["rerank_result_count"] = len(rerank_indices)
        return details

    def _validate_request(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        resolved: ResolvedProvider,
    ) -> None:
        """发送前边界校验：用途/数据分级/能力匹配/输入输出批量上限。

        参数:
            request: 模型请求。
            profile: 当前画像。
            resolved: 路由解析结果（提供商元数据）。

        异常:
            GatewayError: EGRESS_DENIED/DATA_RESTRICTED/PROVIDER_UNAVAILABLE/DOC_LIMIT。
        """
        provider = resolved.provider
        payload = request.payload
        # F1：载荷不得携带 model 覆盖字段（统一模型参数由画像注入——供应商
        # 按覆盖名计费而 M02 按画像价格版本结算会致计费/价格版本错配）。
        # ModelRequest 构造期已拒绝同名字段，此处为载荷被事后篡改的纵深防御。
        if "model" in payload:
            raise GatewayError(
                ErrorCode.EGRESS_DENIED,
                "请求载荷禁止携带 model 覆盖字段（模型名由画像注入）",
                request.request_id,
                retryable=False,
            )
        # 用途必须获提供商批准（批准清单缺省空集=拒绝一切用途，fail-closed；
        # 通配 "*" 仅在合成目录显式启用时存在）。
        if provider is not None:
            purpose = request.purpose or "general"
            if "*" not in provider.approved_purposes and purpose not in provider.approved_purposes:
                raise GatewayError(
                    ErrorCode.EGRESS_DENIED,
                    "用途未获提供商批准",
                    request.request_id,
                    retryable=False,
                )
        # 数据分级不得超过画像外发上限（与 M01 分级矩阵同序）。
        if _level_rank(request.data_level) > _level_rank(profile.data_level_ceiling):
            raise GatewayError(
                ErrorCode.DATA_RESTRICTED,
                "数据分级超出画像外发上限",
                request.request_id,
                retryable=False,
            )
        # 提供商数据分级清单（声明时必须包含请求分级）。
        if (
            provider is not None
            and provider.data_classes
            and request.data_level not in provider.data_classes
        ):
            raise GatewayError(
                ErrorCode.DATA_RESTRICTED,
                "数据分级不在提供商批准清单",
                request.request_id,
                retryable=False,
            )
        # 请求能力必须与画像匹配（显式路由误配可诊断拒绝）。
        if request.kind != profile.kind:
            raise GatewayError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "请求能力与画像不匹配",
                request.request_id,
                retryable=False,
            )
        # WP-017：价格版本按画像声明的 price_revision 精确校验（发送前
        # fail-closed：未知/过期/错配 → PRICE_UNKNOWN，零外发/零预留）。
        # 不依赖治理端口是否已做预算校验，纵深防御价格未知不可假 0。
        self._prices.revision(profile.profile_id, profile.price_revision)
        # chat 协议族：messages 必须存在；输入/输出边界发送前拒绝。
        if request.kind in _CHAT_KINDS:
            messages = payload.get("messages")
            if not isinstance(messages, list) or not messages:
                raise GatewayError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    "chat 请求缺少 messages",
                    request.request_id,
                    details=[ErrorDetail(type="invalid_request", message="messages")],
                    retryable=False,
                )
            estimate = self._estimate_input_tokens(payload)
            if estimate > profile.effective_max_input():
                raise GatewayError(
                    ErrorCode.DOC_LIMIT,
                    "输入超模型窗口限制",
                    request.request_id,
                    retryable=False,
                )
            max_tokens = payload.get("max_tokens")
            if isinstance(max_tokens, int) and max_tokens > profile.effective_max_output():
                raise GatewayError(
                    ErrorCode.DOC_LIMIT,
                    "输出超画像上限",
                    request.request_id,
                    retryable=False,
                )
        # WP-017 Embedding：向量空间 meta 必须完整（space/dimensions/metric），
        # 请求输入形态/批量上限/dimensions 参数发送前校验；token 窗口保守上界。
        if request.kind == ModelKind.EMBEDDING:
            meta = profile.embedding_space_meta()
            if meta is None:
                raise GatewayError(
                    ErrorCode.EMBED_SPACE_MISMATCH,
                    "Embedding 画像缺少已验证向量空间元数据（space/dimensions/metric）",
                    request.request_id,
                    details=[
                        ErrorDetail(
                            type="embedding_meta_incomplete",
                            message="space/dimensions/metric",
                        )
                    ],
                    retryable=False,
                )
            EmbeddingApiAdapter().validate_request(payload, profile, request.request_id)
            estimate = self._estimate_input_tokens({"input": payload.get("input")})
            if estimate > profile.effective_max_input():
                raise GatewayError(
                    ErrorCode.DOC_LIMIT,
                    "Embedding 输入超模型窗口限制",
                    request.request_id,
                    retryable=False,
                )
        # WP-017 Reranker：query/documents/top_n 形态与批量上限发送前校验；
        # 输入 token 保守上界（query + documents）不得超画像窗口。
        elif request.kind == ModelKind.RERANKER:
            RerankerApiAdapter().validate_request(payload, profile, request.request_id)
            estimate = self._estimate_input_tokens(
                {"query": payload.get("query"), "documents": payload.get("documents")}
            )
            if estimate > profile.effective_max_input():
                raise GatewayError(
                    ErrorCode.DOC_LIMIT,
                    "Reranker 输入超模型窗口限制",
                    request.request_id,
                    retryable=False,
                )

    def _estimate_input_tokens(self, payload: dict[str, Any]) -> int:
        """保守上界 token 估算（token_count_method=conservative_chars）。

        CJK 字符≈1 token，其余≈4 字符/token；消息结构开销按条数计入。
        估算只用于窗口上限拒绝（上界保守，宁可多算不低估）。

        参数:
            payload: 请求载荷。

        返回:
            int: 保守 token 上界。
        """
        total = 0.0

        def walk(value: Any) -> None:
            """递归累加字符串 token 估算（CJK/ASCII 分口径）。

            参数: value: 任意载荷节点。
            """
            nonlocal total
            if isinstance(value, str):
                cjk = sum(1 for ch in value if "\u4e00" <= ch <= "\u9fff")
                total += cjk + max(1, math.ceil((len(value) - cjk) / 4))
            elif isinstance(value, dict):
                for item in value.values():
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)

        walk(payload)
        messages = payload.get("messages")
        if isinstance(messages, list):
            total += 4 * len(messages)  # 消息结构开销保守计入
        return int(total)

    def _build_payload(self, request: ModelRequest, profile: ModelProfile) -> dict[str, Any]:
        """按能力适配器构造外部请求载荷（注入画像 model，白名单参数）。

        参数:
            request: 模型请求。
            profile: 当前画像。

        返回:
            dict: 发送载荷（不含端点/密钥）。
        """
        # F1 保持：model 字段强制由画像注入（禁止 setdefault 允许覆盖）；WP-017
        # 对 Embedding/Reranker 走能力适配器的参数白名单与载荷形状整形，
        # chat 族保持原样并注入 model。发送前校验已在 _validate_request 完成。
        return build_capability_payload(profile, dict(request.payload))

    def _normalize(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        raw: dict[str, Any],
    ) -> CapabilityModelResponse:
        """规范化响应并执行能力级校验（结构化/向量空间/维度/重排索引）。

        参数:
            request: 模型请求。
            profile: 当前画像。
            raw: 提供商响应 JSON（格式已由适配器校验为 JSON）。

        返回:
            ModelResponse: 冻结契约响应。

        异常:
            GatewayError: MODEL_SCHEMA_INVALID/EMBED_SPACE_MISMATCH（可诊断）。
        """
        if not isinstance(raw, dict):
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "提供商响应必须为 JSON 对象",
                request.request_id,
                details=[ErrorDetail(type="malformed_response", message="not_object")],
                retryable=False,
            )
        vectors: list[list[float]] | None = None
        space_meta: Any = None
        rerank_indices: list[int] | None = None
        rerank_scores: list[float] | None = None
        batch_size: int | None = None
        if request.kind == ModelKind.EMBEDDING:
            # WP-017：条数/维度/有限值/原顺序恢复由 Embedding 适配器逐项校验。
            expected = EmbeddingApiAdapter().validate_request(
                request.payload, profile, request.request_id
            )
            vectors, space_meta = EmbeddingApiAdapter().validate_response(
                raw, profile, expected, request.request_id
            )
            batch_size = expected
        elif request.kind == ModelKind.RERANKER:
            # WP-017：重排索引唯一/范围/数量/有限分数逐项校验（拒绝假分数）。
            document_count, top_n = RerankerApiAdapter().validate_request(
                request.payload, profile, request.request_id
            )
            rerank_indices, rerank_scores = RerankerApiAdapter().validate_response(
                raw, document_count, top_n, request.request_id
            )
            batch_size = document_count
        input_tokens, output_tokens, usage_source = self._extract_usage(request, profile, raw)
        raw_model = raw.get("model")
        fields: dict[str, Any] = {
            "request_id": request.request_id,
            "profile_id": profile.profile_id,
            "model": str(raw_model) if raw_model is not None else profile.model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "finished_at": self._now(),
            "provider_request_id": (str(raw["id"]) if raw.get("id") is not None else None),
            "usage_source": usage_source,
            "price_revision": profile.price_revision,
        }
        choices = raw.get("choices")
        content: str | None = None
        finish_reason: str | None = None
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            message = choices[0].get("message")
            if isinstance(message, dict):
                content = message.get("content")
            finish_reason = choices[0].get("finish_reason")
        if (content is not None and not isinstance(content, str)) or (
            finish_reason is not None and not isinstance(finish_reason, str)
        ):
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "提供商对话字段类型错误",
                request.request_id,
                details=[ErrorDetail(type="malformed_response", message="chat")],
                retryable=False,
            )
        if (
            request.kind == ModelKind.CHAT
            and request.json_schema is not None
            and finish_reason == "length"
        ):
            # 截断时即使碰巧得到合法 JSON 也不能交付。先舍弃候选内容，避免解析异常
            # 导致释放已消耗的预留。用量齐全时仍走原结算流程，否则转待对账且不重试。
            if not input_tokens or not output_tokens:
                raise GatewayError(
                    ErrorCode.EFFECT_UNKNOWN,
                    "结构化对话截断且用量不完整",
                    request.request_id,
                    retryable=False,
                )
            return CapabilityModelResponse(**fields, partial=True, finish_reason=finish_reason)
        if request.kind in _CHAT_KINDS and content is None and request.json_schema is None:
            # 空响应可诊断失败，不产生假成功。
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "提供商空响应",
                request.request_id,
                details=[ErrorDetail(type="empty_response", message="content")],
                retryable=False,
            )
        if request.json_schema is not None:
            # 结构化输出：解析（限一次修正）→ 完整 schema 校验。
            parsed = self._parse_structured(request, content)
            self._check_schema(request, parsed)
            fields["structured"] = parsed
        fields["content"] = content
        fields["finish_reason"] = finish_reason
        if request.kind == ModelKind.EMBEDDING:
            fields["vectors"] = vectors
            fields["embedding_space"] = space_meta
            fields["batch_size"] = batch_size
        if request.kind == ModelKind.RERANKER:
            fields["scores"] = rerank_scores
            fields["rerank_indices"] = rerank_indices
            fields["batch_size"] = batch_size
        # WP-017：用基类兼容的扩展响应承载向量空间元数据/重排索引/价格
        # revision/usage_source（ModelResponse 基类冻结字段集不变）。
        return CapabilityModelResponse(**fields)

    @staticmethod
    def _token_count(value: Any) -> int | None:
        """读取正整数 token 计数值（bool/非整数/<=0 视为不可用）。

        参数:
            value: 提供商 usage 字段值。

        返回:
            int | None: 合法正整数；否则 None（调用方按缺失处理）。
        """
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            return None
        return value

    def _extract_usage(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        raw: dict[str, Any],
    ) -> tuple[int, int, str]:
        """提取 usage 并标注来源（provider/estimated），未知不得假 0。

        Embedding/Reranker 的计费用 token 若提供商未返回（或返回 0/非法），
        按请求载荷的保守上界估算 token（usage_source=estimated），成本按该
        上界结算——绝不把未知计费记为 0。chat 族保持既有 prompt/completion
        口径（0 为合法缺省）。

        参数:
            request: 模型请求。
            profile: 当前画像（保留参数，供后续 token_count_method 扩展）。
            raw: 提供商响应 JSON。

        返回:
            tuple[int, int, str]: (input_tokens, output_tokens, usage_source)。
        """
        usage = raw.get("usage")
        usage_dict = usage if isinstance(usage, dict) else {}
        if request.kind in (ModelKind.EMBEDDING, ModelKind.RERANKER):
            for key in ("prompt_tokens", "input_tokens", "total_tokens"):
                value = self._token_count(usage_dict.get(key))
                if value is not None:
                    return value, 0, "provider"
            # 无可用提供商 usage：保守上界估算（Embedding 按 input；Rerank 按
            # query+documents，计费口径与画像 token_count_method 对齐）。
            if request.kind == ModelKind.EMBEDDING:
                basis: dict[str, Any] = {"input": request.payload.get("input")}
            else:
                basis = {
                    "query": request.payload.get("query"),
                    "documents": request.payload.get("documents"),
                }
            return max(1, self._estimate_input_tokens(basis)), 0, "estimated"
        prompt = self._token_count(usage_dict.get("prompt_tokens"))
        completion = self._token_count(usage_dict.get("completion_tokens"))
        return prompt or 0, completion or 0, "provider"

    def _parse_structured(self, request: ModelRequest, content: str | None) -> Any:
        """结构化输出解析：限一次修正（去 markdown 围栏），失败即拒绝。

        参数:
            request: 模型请求。
            content: 提供商输出的文本内容。

        返回:
            Any: 解析后的 JSON 值。

        异常:
            GatewayError: MODEL_SCHEMA_INVALID——为空/解析失败（不产生假成功）。
        """
        if not isinstance(content, str) or not content.strip():
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "结构化输出为空",
                request.request_id,
                retryable=False,
            )
        text = self._repair_json_once(content.strip())

        def finite_number(token: str) -> float:
            """统一处理特殊常量和指数过大的普通 JSON 数字。

            Schema 可能只限制根对象，嵌套的无穷值也必须在反序列化边界拒绝。
            """
            value = float(token)
            if not math.isfinite(value):
                raise ValueError("结构化输出数值非有限")
            return value

        def bound_depth(value: Any, depth: int = 0) -> None:
            """即使 Schema 允许额外字段也核对这些字段的实际深度。

            使用与网关规则相同的上限，避免不同解释器递归上限影响处理结果。
            """
            if depth > MAX_DEPTH:
                raise ValueError("结构化输出嵌套过深")
            if isinstance(value, dict | list):
                for child in value.values() if isinstance(value, dict) else value:
                    bound_depth(child, depth + 1)

        try:
            parsed = json.loads(
                text,
                object_pairs_hook=unique_object,
                parse_constant=finite_number,
                parse_float=finite_number,
            )
            bound_depth(parsed)
            return parsed
        except (ValueError, OverflowError, RecursionError):
            # 数字转换限制和嵌套过深同样属于无效 JSON。原始解析异常可能携带
            # 整份模型回答，不得通过异常链或调试日志传给上游。
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "结构化输出 JSON 解析失败",
                request.request_id,
                retryable=False,
            ) from None

    def _repair_json_once(self, text: str) -> str:
        """限制一次修正：剥离 markdown 代码围栏与首尾空白（不改变语义）。

        参数:
            text: 待修正文本。

        返回:
            str: 修正后文本（最多剥离一层围栏）。
        """
        if text.startswith("```"):
            first = text.find("\n")
            if first != -1:
                text = text[first + 1 :]
            if text.rstrip().endswith("```"):
                text = text.rstrip()[:-3]
        return text.strip()

    def _check_schema(self, request: ModelRequest, parsed: Any) -> None:
        """执行 JSON Schema 完整校验（类型/必需/约束），违规可诊断。

        参数:
            request: 模型请求（json_schema 非空）。
            parsed: 解析后的结构化输出。

        异常:
            GatewayError: MODEL_SCHEMA_INVALID（details 含路径+规则，不含值）。
        """
        try:
            violations = self._schema(parsed, request.json_schema or {})
        except SchemaValidationError as exc:
            violations = exc.violations
        if violations:
            details = [
                ErrorDetail(type=item.rsplit(" ", 1)[0], message=item.rsplit(" ", 1)[1])
                for item in violations
            ]
            raise GatewayError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "结构化输出违反 schema",
                request.request_id,
                details=details,
                retryable=False,
            )

    def _record_cost(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        response: _ResponseT,
    ) -> _ResponseT:
        """按画像声明的 price_revision 精确记录成本（Decimal + 币种）。

        参数:
            request: 模型请求。
            profile: 当前画像。
            response: 规范化响应。

        返回:
            ModelResponse: 含成本（金额字符串 + 币种 + price_revision）副本。

        异常:
            DomainError: PRICE_UNKNOWN——价格版本未知/已过期（不伪造成本）。
        """
        # WP-017：按画像声明的价格 revision 精确计费（与 StandardGovernancePort
        # 结算口径一致）；不用 registry 最新版本替换旧画像价格引用。
        price = self._prices.revision(profile.profile_id, profile.price_revision)
        amount = (
            Decimal(response.input_tokens) / Decimal(1000) * price.input_per_1k
            + Decimal(response.output_tokens) / Decimal(1000) * price.output_per_1k
        )
        return response.model_copy(
            update={
                "cost": (str(amount), price.currency),
                "price_revision": price.revision,
            }
        )

    def attempt_records(self) -> tuple[AttemptRecord, ...]:
        """返回本网关实例登记的中间尝试对账记录（F6：不可变快照，审计可核对）。

        返回:
            tuple[AttemptRecord, ...]: 中间尝试记录（按登记顺序）。
        """
        return tuple(self._attempts)

    def _record_attempt(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        reservation: Any,
        attempt_no: int,
        outcome: str,
    ) -> None:
        """登记一次中间尝试（F6）：内存对账记录 + 治理端口对账钩子。

        参数:
            request: 模型请求。
            profile: 当前画像。
            reservation: 预留（可为 None）。
            attempt_no: 尝试序号（1 起）。
            outcome: 可诊断分类（timeout/network/server_error/rate_limit/
                stream_interrupted:timeout|disconnect 等）。
        """
        self._attempts.append(
            AttemptRecord(
                request_id=request.request_id,
                profile_id=profile.profile_id,
                attempt_no=attempt_no,
                outcome=outcome,
                at=self._clock(),
            )
        )
        self._policy.record_attempt(request, profile, reservation, attempt_no, outcome)

    def _stream_retry_delay(self, exc: DomainError | None, attempt: int) -> float:
        """流式首输出前重试退避秒数（F7：尊重 Retry-After，缺省指数退避）。

        参数:
            exc: 触发的错误（None=断流；RATE_LIMIT 时读取 retry_after 明细）。
            attempt: 已失败尝试次数（0 起，指数基 2**attempt）。

        返回:
            float: 退避秒数（Retry-After 按上限封顶；无头部用指数退避）。
        """
        if exc is not None:
            for detail in exc.details:
                if detail.type == "retry_after":
                    try:
                        seconds = float(detail.message)
                    except ValueError:
                        seconds = float("nan")
                    if math.isfinite(seconds) and seconds >= 0:
                        return min(seconds, self._stream_retry_after_cap)
        return self._stream_backoff * (2**attempt)


class ModelStream:
    """网关流式调用：SSE 事件迭代 + 预算生命周期 + partial 语义。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        gateway: ModelGateway,
        request: ModelRequest,
        chain: list[ModelProfile],
        should_cancel: Callable[[], bool] | None,
    ) -> None:
        """绑定网关与路由链（事件在迭代中产出，结算在流内完成）。

        参数:
            gateway: 所属网关。
            request: 模型请求。
            chain: 路由回退链。
            should_cancel: 取消探针。
        """
        self._gateway = gateway
        self._request = request
        self._chain = chain
        self._cancel = should_cancel
        self.partial = False
        self.input_tokens = 0
        self.output_tokens = 0
        self.profile_id: UUID | None = None
        self.model: str | None = None
        self.usage_status = "settled"
        self.structured: Any = None
        self.content = ""
        self._settled = False
        self._provider_request_id: str | None = None
        self._truncated = False

    def __iter__(self) -> Iterator[StreamEvent]:
        """迭代流事件（done/partial/error 后流结束，结算状态见属性）。

        返回:
            Iterator[StreamEvent]: 事件迭代器。
        """
        return self._run()

    def _run(self) -> Iterator[StreamEvent]:
        """路由链顺序尝试：首输出前可回退，首输出后锁定画像（禁跨模型续流）。

        返回:
            Iterator[StreamEvent]: 事件迭代器。

        异常:
            DomainError: 首输出前治理/建立失败且全链不可用。
        """
        last_error: DomainError | None = None
        for index, profile in enumerate(self._chain):
            if index > 0:
                # 回退仅发生在首输出前（首输出后 _stream_attempt 内部终止）。
                self._gateway._policy.audit(
                    "model_gateway.fallback",
                    True,
                    f"回退到画像 {profile.profile_id}",
                    details={
                        "from": str(self._chain[index - 1].profile_id),
                        "error": last_error.code.value if last_error else "unknown",
                    },
                    request=self._request,
                )
            try:
                # F8：链中 resolve 失败（停用/端点未注册/出站拒绝）审计后
                # 继续回退到下一画像，而不是整链中断。
                resolved = self._gateway._catalog.resolve(profile)
            except DomainError as exc:
                last_error = exc
                self._gateway._policy.audit(
                    "model_gateway.catalog",
                    False,
                    f"{exc.code.value}: {exc.message}",
                    request=self._request,
                )
                if exc.code not in FALLBACK_ELIGIBLE or not exc.retryable:
                    raise
                continue
            try:
                yield from self._stream_attempt(profile, resolved)
                return
            except DomainError as exc:
                last_error = exc
                if exc.code not in FALLBACK_ELIGIBLE or not exc.retryable:
                    raise
        raise last_error or GatewayError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            "模型路由链全部不可用",
            self._request.request_id,
            retryable=True,
        )

    def _stream_attempt(
        self, profile: ModelProfile, resolved: ResolvedProvider
    ) -> Iterator[StreamEvent]:
        """单画像流式尝试：预占→流→结算/partial；首输出后一切就地终止。

        参数:
            profile: 当前画像。
            resolved: 路由解析结果。

        返回:
            Iterator[StreamEvent]: 事件迭代器。

        异常:
            DomainError: 仅首输出前失败上抛（供链循环回退/上报）。
        """
        gateway = self._gateway
        request = self._request
        seq = 0
        first_output = False
        content_parts: list[str] = []
        reservation = None
        # D-034-01：流式路径同样只在 quota_acquire 成功后释放配额。
        # 并发/限流拒绝未占用槽位，finally 不得误释放外层在途占用。
        quota_acquired = False
        attempt = 0
        try:
            # 治理前置（含失败审计）：边界 → M01 外发 → M02 预算 → 预占 → 配额。
            gateway._validate_request(request, profile, resolved)
            gateway._policy.check_egress(request, profile)
            gateway._policy.check_budget(request, profile)
            reservation = gateway._policy.reserve(request, profile)
            gateway._policy.quota_acquire(request, profile)
            quota_acquired = True
            payload = gateway._build_payload(request, profile)
            while True:
                try:
                    done_received = False
                    for event in gateway._adapter.stream(
                        profile,
                        resolved,
                        payload,
                        correlation_id=request.request_id,
                        should_cancel=self._cancel,
                    ):
                        if event["event"] == "delta":
                            delta = self._extract_delta(event["data"])
                            first_output = True
                            if delta:
                                content_parts.append(delta)
                                self.content += delta
                                seq += 1
                                yield StreamEvent(
                                    event="token.delta",
                                    data={"content": delta},
                                    seq=seq,
                                )
                        elif event["event"] == "done":
                            done_received = True
                            # done 载荷携带 usage 时以之结算；否则沿用 delta 块捕获值。
                            self._capture_usage(event["data"].get("usage"))
                    if not done_received:
                        # EOF 无 [DONE]：断流 partial（费用未知 → PENDING）。
                        self._finalize_partial(profile, reservation, "stream_interrupted")
                        seq += 1
                        yield StreamEvent(
                            event="partial",
                            data={
                                "reason": "stream_interrupted",
                                "usage_status": "pending",
                            },
                            seq=seq,
                        )
                        return
                    break
                except StreamInterrupted as exc:
                    if not first_output and attempt < gateway._stream_retries:
                        # 首输出前：受控重试同一画像（次数上限）。
                        # F6：登记中间尝试对账；F7：指数退避（不再零退避）。
                        gateway._record_attempt(
                            request,
                            profile,
                            reservation,
                            attempt + 1,
                            f"stream_interrupted:{exc.reason}",
                        )
                        gateway._sleep(gateway._stream_retry_delay(None, attempt))
                        attempt += 1
                        continue
                    if first_output:
                        # 首输出后断流：partial 标识 + PENDING，绝不换模型续流。
                        self._finalize_partial(profile, reservation, exc.reason)
                        seq += 1
                        yield StreamEvent(
                            event="partial",
                            data={"reason": exc.reason, "usage_status": "pending"},
                            seq=seq,
                        )
                        return
                    raise GatewayError(
                        ErrorCode.PROVIDER_UNAVAILABLE,
                        f"流建立失败: {exc.reason}",
                        request.request_id,
                        retryable=True,
                    ) from exc
                except DomainError as exc:
                    if (
                        not first_output
                        and exc.code == ErrorCode.RATE_LIMIT
                        and attempt < gateway._stream_retries
                    ):
                        # F7：首输出前 429 尊重 Retry-After（details 携带秒数，
                        # 无头部按指数退避）；F6：登记中间尝试对账。
                        gateway._record_attempt(
                            request, profile, reservation, attempt + 1, "rate_limit"
                        )
                        gateway._sleep(gateway._stream_retry_delay(exc, attempt))
                        attempt += 1
                        continue
                    if not first_output:
                        # 首输出前：状态码/格式/取消错误上抛（链循环决定回退）。
                        raise
                    # 首输出后错误（取消/格式非法）：partial + 未知费用对账。
                    self._finalize_partial(profile, reservation, f"error:{exc.code.value}")
                    seq += 1
                    yield StreamEvent(event="error", data=exc.to_problem(), seq=seq)
                    seq += 1
                    yield StreamEvent(
                        event="partial",
                        data={"reason": "error", "usage_status": "pending"},
                        seq=seq,
                    )
                    return
            # 正常收尾：结构化校验（如有）→ 结算 → done。
            content = "".join(content_parts)
            if self._truncated:
                # 先等待尾帧中的实际用量。即使收到 [DONE] 且正文碰巧能解析，
                # 截断结果仍不得成为结构化候选或发出正常完成事件。
                self.partial = True
                if self.input_tokens and self.output_tokens:
                    response = gateway._record_cost(
                        request, profile, self._as_response(profile, "")
                    )
                    gateway._policy.settle(request, profile, reservation, response)
                    self._settled = True
                    gateway._policy.audit(
                        "model_gateway.stream", False, "流式回答长度截断", request=request
                    )
                else:
                    self._finalize_partial(profile, reservation, "length")
                seq += 1
                yield StreamEvent(
                    event="partial",
                    data={"reason": "length", "usage_status": self.usage_status},
                    seq=seq,
                )
                return
            if request.json_schema is not None:
                try:
                    parsed = gateway._parse_structured(request, content)
                    gateway._check_schema(request, parsed)
                except DomainError as exc:
                    # 输出已产生并计费：按实际用量结算后以 error 事件终止。
                    gateway._policy.settle(
                        request,
                        profile,
                        reservation,
                        self._as_response(profile, content),
                    )
                    gateway._policy.audit(
                        "model_gateway.stream",
                        False,
                        f"{exc.code.value}: {exc.message}",
                        request=request,
                    )
                    self._settled = True
                    seq += 1
                    yield StreamEvent(
                        event="error",
                        data={
                            "code": exc.code.value,
                            "message": exc.message,
                            "retryable": exc.retryable,
                        },
                        seq=seq,
                    )
                    return
                self.structured = parsed
            response = gateway._record_cost(request, profile, self._as_response(profile, content))
            gateway._policy.settle(request, profile, reservation, response)
            gateway._policy.audit(
                "model_gateway.stream", True, "流式调用成功并结算", request=request
            )
            self._settled = True
            seq += 1
            yield StreamEvent(
                event="done",
                data={
                    "input_tokens": self.input_tokens,
                    "output_tokens": self.output_tokens,
                    "usage_status": "settled",
                    "partial": False,
                },
                seq=seq,
            )
        except DomainError as exc:
            # 首输出前失败：费用未知 → PENDING，其余释放；审计后上抛。
            if reservation is not None:
                if exc.code == ErrorCode.EFFECT_UNKNOWN or any(
                    item.type == "malformed_sse" for item in exc.details
                ):
                    gateway._policy.settle_pending(request, profile, reservation, str(exc.code))
                else:
                    gateway._policy.release(request, profile, reservation)
            gateway._policy.audit(
                "model_gateway.stream",
                False,
                f"{exc.code.value}: {exc.message}",
                request=request,
            )
            raise
        finally:
            # 配额释放与占用严格对称（仅 acquire 成功后释放；被拒不触碰外层）。
            if quota_acquired:
                gateway._policy.quota_release(request, profile)

    def _malformed_frame(self) -> GatewayError:
        """协议错误采用受控分类，避免将原始内容写入错误详情。

        首帧也可能计费，网关据此转入待对账。
        """
        return GatewayError(
            ErrorCode.MODEL_SCHEMA_INVALID,
            "流式响应字段类型错误",
            self._request.request_id,
            details=[ErrorDetail(type="malformed_sse", message="frame")],
            retryable=False,
        )

    def _capture_usage(self, usage: Any) -> None:
        """仅接收非负整数，缺少的计数不得覆盖前一帧已确认的计数。

        供应商可能把用量放在独立帧。拒绝布尔值、浮点数和数字字符串。
        """
        if usage is None:
            return
        if not isinstance(usage, dict):
            raise self._malformed_frame()
        prompt = usage.get("prompt_tokens", self.input_tokens)
        completion = usage.get("completion_tokens", self.output_tokens)
        if any(type(value) is not int or value < 0 for value in (prompt, completion)):
            raise self._malformed_frame()
        self.input_tokens = prompt
        self.output_tokens = completion

    def _extract_delta(self, data: dict[str, Any]) -> str:
        """从 SSE delta 载荷提取内容增量（并捕获 provider 请求 ID 与 usage）。

        参数:
            data: SSE data 行解析后的 JSON。

        返回:
            str: 内容增量（无内容块返回空串）。
        """
        if data.get("id") is not None:
            self._provider_request_id = str(data["id"])
        # usage 可能随任意 delta 块到达（OpenAI 兼容协议），即时捕获。
        self._capture_usage(data.get("usage"))
        choices = data.get("choices", [])
        if not isinstance(choices, list):
            raise self._malformed_frame()
        if not choices:
            return ""
        choice = choices[0]
        if not isinstance(choice, dict):
            raise self._malformed_frame()
        reason = choice.get("finish_reason")
        delta = choice.get("delta", {})
        if (reason is not None and not isinstance(reason, str)) or not isinstance(delta, dict):
            raise self._malformed_frame()
        content = delta.get("content")
        if content is not None and not isinstance(content, str):
            raise self._malformed_frame()
        self._truncated |= reason == "length"
        return content or ""

    def _finalize_partial(self, profile: ModelProfile, reservation: Any, reason: str) -> None:
        """partial 收尾：费用未知转 PENDING 对账（绝不伪造零成本）。

        参数:
            profile: 当前画像。
            reservation: 预留。
            reason: 中断原因（可诊断，不含原文）。
        """
        self._gateway._policy.settle_pending(self._request, profile, reservation, reason)
        self._gateway._policy.audit(
            "model_gateway.stream",
            False,
            f"流中断: {reason}",
            request=self._request,
        )
        self.partial = True
        self.usage_status = "pending"

    def _as_response(self, profile: ModelProfile, content: str) -> ModelResponse:
        """构造流式规范化响应（供结算与审计，partial 状态如实标注）。

        参数:
            profile: 当前画像。
            content: 累积内容。

        返回:
            ModelResponse: 规范化响应（usage_status 由调用方语义决定）。
        """
        self.profile_id = profile.profile_id
        self.model = profile.model
        return ModelResponse(
            request_id=self._request.request_id,
            profile_id=profile.profile_id,
            model=profile.model,
            content=content,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            partial=self.partial,
            provider_request_id=self._provider_request_id,
            usage_status=self.usage_status,
            finished_at=self._gateway._now(),
        )


def _level_rank(level: DataLevel) -> int:
    """分级序值（D1 < D2 < D3 < D4），用于画像外发上限比较。

    参数:
        level: 数据分级。

    返回:
        int: 分级序值。
    """
    order = [
        DataLevel.D1_PUBLIC,
        DataLevel.D2_INTERNAL,
        DataLevel.D3_RESTRICTED,
        DataLevel.D4_PROHIBITED,
    ]
    return order.index(level)
