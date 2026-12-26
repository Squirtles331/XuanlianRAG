"""DS-0034 STEP-034 WP-017 独立验证共享装配（不复用 A09 自测 harness）。

提供固定单调时钟、可观测治理端口记录器、独立构造的画像/价格/网关栈
（httpx.MockTransport 仅作离线传输边界，不发起真实网络）、响应 JSON 构造
与断言辅助。期望值取自冻结规格（M03-R01/R02、05/08、execution/TEST_CASES.json），
不引用 A09 测试文件中的断言；仅验证控制分支，不代表真实 provider 轨。
"""
import json
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    GatewayPolicyPort,
    HttpxProviderAdapter,
    ModelGateway,
    ModelKind,
    ModelProfile,
    ModelRequest,
    OutboundGuard,
    RateLimiter,
    RoutePolicy,
    SecretProvider,
)
from industrial_ai.platform.resources import PriceRegistry, PriceRevision
from industrial_ai.platform.security import DataLevel

# 固定验证时间/租户/哨兵（全部虚构，不承载真实客户数据）。
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
TENANT = UUID("00000000-0000-4000-8000-000000000034")
AGENT = "agent-ds0034-verify"
_KEY = "ds0034-verify-synthetic-secret-not-real"
ENDPOINT = "https://llm.test/v1"
PRICE_PER_1K = Decimal("0.002")

# 离线出站守卫：仅 llm.test 解析为固定公网测试地址，不发起真实 DNS。
Handler = Callable[[httpx.Request], httpx.Response]


def _guard() -> OutboundGuard:
    """离线出站守卫：llm.test 固定解析为文档地址，不走真实 DNS。"""
    return OutboundGuard(
        resolver=lambda host: ["93.184.216.34"] if host == "llm.test" else []
    )


class _VerifyClock:
    """固定单调时钟：睡眠只记录并推进虚拟时间，不产生真实等待。"""

    def __init__(self) -> None:
        """初始化虚拟时间为 0 秒并准备睡眠记录列表。"""
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        """返回当前虚拟单调秒数。"""
        return self.now

    def sleep(self, seconds: float) -> None:
        """记录并推进虚拟睡眠秒数。

        参数:
            seconds: 虚拟睡眠秒数（不调用 time.sleep）。
        """
        self.sleeps.append(seconds)
        self.now += seconds


class _VerifyRecorder:
    """治理端口记录器：观测调用顺序与 M01/M02 生命周期计数。

    不依赖真实 M01/M02 实现，仅记录网关注入的钩子调用；用于验证
    「外发判定→预占→调用→结算/释放/PENDING」的顺序与次数不变量。
    """

    def __init__(self) -> None:
        """初始化全部计数与记录列表为空。"""
        self.calls: list[str] = []
        self.egress_calls = 0
        self.budget_calls = 0
        self.reservations: list[object] = []
        self.settles: list[Any] = []
        self.releases: list[object] = []
        self.pendings: list[tuple[object, str]] = []
        self.attempts: list[tuple[int, str]] = []
        self.audits: list[tuple[str, bool, str, dict[str, Any] | None, Any]] = []
        self.quota_acquires = 0
        self.quota_releases = 0

    def egress(self, request: ModelRequest, profile: ModelProfile) -> None:
        """记录一次外发判定放行。

        参数:
            request: 模型请求；profile: 当前画像。
        """
        self.calls.append("egress")
        self.egress_calls += 1

    def budget(self, request: ModelRequest, profile: ModelProfile) -> None:
        """记录一次预算前置校验放行。

        参数:
            request: 模型请求；profile: 当前画像。
        """
        self.calls.append("budget")
        self.budget_calls += 1

    def reserve(self, request: ModelRequest, profile: ModelProfile) -> object:
        """登记一次最坏预占并返回预留对象。

        参数:
            request: 模型请求；profile: 当前画像。
        返回:
            object: 新预留对象（仅用于身份比对）。
        """
        self.calls.append("reserve")
        reservation = object()
        self.reservations.append(reservation)
        return reservation

    def settle(self, request: Any, profile: Any, reservation: Any, response: Any) -> None:
        """登记一次实际用量结算（保存响应对象供断言）。

        参数:
            request/profile/reservation/response: 结算上下文。
        """
        self.calls.append("settle")
        self.settles.append(response)

    def release(self, request: Any, profile: Any, reservation: object) -> None:
        """登记一次失败释放。

        参数:
            request/profile/reservation: 释放上下文。
        """
        self.calls.append("release")
        self.releases.append(reservation)

    def pending(self, request: Any, profile: Any, reservation: object, reason: str) -> None:
        """登记一次未知费用 PENDING 对账。

        参数:
            request/profile/reservation: 对账上下文；reason: 原因文本。
        """
        self.calls.append("pending")
        self.pendings.append((reservation, reason))

    def attempt(
        self, request: Any, profile: Any, reservation: Any, attempt_no: int, outcome: str
    ) -> None:
        """登记一次被放弃的中间尝试。

        参数:
            request/profile/reservation: 尝试上下文；attempt_no/outcome: 序号与分类。
        """
        self.calls.append("attempt")
        self.attempts.append((attempt_no, outcome))

    def audit(
        self,
        action: str,
        allowed: bool,
        reason: str,
        details: dict[str, Any] | None,
        request: Any,
    ) -> None:
        """登记一次脱敏审计事件（保存 details 供序列化检查）。

        参数:
            action/allowed/reason/details/request: 审计事件字段。
        """
        self.audits.append((action, allowed, reason, details, request))

    def quota_acquire(
        self,
        tenant_id: UUID,
        profile: ModelProfile,
        limiter: RateLimiter | None,
    ) -> None:
        """登记一次配额占用并按需调用真实限流器。

        参数:
            tenant_id: 租户；profile: 画像；limiter: 可选真实限流器。
        """
        self.calls.append("quota_acquire")
        self.quota_acquires += 1
        if limiter is not None:
            limiter.configure(tenant_id, profile)
            limiter.acquire(tenant_id, profile)

    def quota_release(
        self,
        tenant_id: UUID,
        profile: ModelProfile,
        limiter: RateLimiter | None,
    ) -> None:
        """登记一次配额释放并按需调用真实限流器。

        参数:
            tenant_id: 租户；profile: 画像；limiter: 可选真实限流器。
        """
        self.calls.append("quota_release")
        self.quota_releases += 1
        if limiter is not None:
            limiter.release(tenant_id, profile)

    def policy(
        self,
        *,
        limiter: RateLimiter | None = None,
        egress_checker: Callable[[ModelRequest, ModelProfile], None] | None = None,
        budget_checker: Callable[[ModelRequest, ModelProfile], None] | None = None,
    ) -> GatewayPolicyPort:
        """装配记录型治理端口（可注入拒绝判定与真实限流器）。

        参数:
            limiter: 可选真实 RateLimiter；egress_checker/budget_checker: 可选覆盖判定。
        返回:
            GatewayPolicyPort: 记录型治理端口。
        """
        return GatewayPolicyPort(
            egress_checker=egress_checker or self.egress,
            budget_checker=budget_checker or self.budget,
            reserve=self.reserve,
            settle=self.settle,
            release=self.release,
            settle_pending=self.pending,
            audit=self.audit,
            quota_acquire=lambda tenant_id, profile: self.quota_acquire(
                tenant_id, profile, limiter
            ),
            quota_release=lambda tenant_id, profile: self.quota_release(
                tenant_id, profile, limiter
            ),
            record_attempt=self.attempt,
        )


def _prices_for(*profiles: ModelProfile, input_per_1k: str = "0.002") -> PriceRegistry:
    """为给定画像注册有效 CNY 价格 revision（固定时钟，不依赖系统时间）。

    参数:
        profiles: 需要注册价格的画像；input_per_1k: 输入单价（CNY/1k tokens）。
    返回:
        PriceRegistry: 已注册对应 revision 的价格注册表。
    """
    registry = PriceRegistry(FrozenClock(NOW))
    for profile in profiles:
        registry.register(
            PriceRevision(
                revision=profile.price_revision,
                model_profile_id=profile.profile_id,
                currency="CNY",
                input_per_1k=Decimal(input_per_1k),
                output_per_1k=Decimal("0"),
                effective_at=NOW,
            )
        )
    return registry


def _make_embedding_profile(
    *,
    profile_id: UUID | None = None,
    space: str | None = "space-verify",
    dims: int | None = 4,
    metric: str | None = "cosine",
    max_batch: int = 3,
    batch_limit: int | None = None,
    max_input: int = 100,
    max_output: int = 1,
    model: str = "embed-a",
    external_model_id: str | None = None,
    observed_revision: str | None = "prov-rev-2026-12",
    priority: int = 10,
    fallback_refs: tuple[UUID, ...] = (),
    price_revision: int = 1,
    data_level_ceiling: DataLevel = DataLevel.D2_INTERNAL,
) -> ModelProfile:
    """构造验证用 Embedding 画像（空间/维度/度量/批量/定价可配置）。

    参数:
        profile_id: 画像 ID；space/dims/metric: 向量空间元数据；
        max_batch/batch_limit: 批量上限；max_input/max_output: 窗口；
        model/external_model_id: 模型名；observed_revision: 观测供应商修订；
        priority/fallback_refs/price_revision/data_level_ceiling: 路由与治理。
    返回:
        ModelProfile: 冻结画像对象。
    """
    return ModelProfile(
        profile_id=profile_id or _new_uuid(),
        kind=ModelKind.EMBEDDING,
        provider="emb",
        model=model,
        external_model_id=external_model_id,
        observed_provider_revision=observed_revision,
        api_endpoint=ENDPOINT,
        region="cn-east",
        embedding_space=space,
        embedding_dimensions=dims,
        embedding_metric=metric,
        max_batch_size=max_batch,
        batch_limit=batch_limit,
        max_input_tokens=max_input,
        max_output_tokens=max_output,
        price_revision=price_revision,
        priority=priority,
        fallback_refs=fallback_refs,
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
        data_level_ceiling=data_level_ceiling,
    )


def _make_reranker_profile(
    *,
    profile_id: UUID | None = None,
    max_batch: int = 4,
    max_input: int = 200,
    max_output: int = 1,
    model: str = "rerank-a",
    priority: int = 10,
    fallback_refs: tuple[UUID, ...] = (),
    price_revision: int = 1,
) -> ModelProfile:
    """构造验证用 Reranker 画像（窗口/批量/模型名可配置）。

    参数:
        profile_id: 画像 ID；max_batch: max_batch_size；
        max_input/max_output: 窗口；model: 模型名；
        priority/fallback_refs/price_revision: 路由与定价。
    返回:
        ModelProfile: 冻结画像对象（不含任何 embedding 字段）。
    """
    return ModelProfile(
        profile_id=profile_id or _new_uuid(),
        kind=ModelKind.RERANKER,
        provider="rr",
        model=model,
        api_endpoint=ENDPOINT,
        region="cn-east",
        max_batch_size=max_batch,
        max_input_tokens=max_input,
        max_output_tokens=max_output,
        price_revision=price_revision,
        priority=priority,
        fallback_refs=fallback_refs,
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
    )


def _make_chat_profile(
    *,
    profile_id: UUID | None = None,
    model: str = "chat-a",
    max_input: int = 200,
    max_output: int = 100,
    price_revision: int = 1,
) -> ModelProfile:
    """构造验证用 Chat 画像（用于 M03-FUNC 回归对照）。

    参数:
        profile_id: 画像 ID；model: 模型名；max_input/max_output: 窗口；
        price_revision: 价格版本。
    返回:
        ModelProfile: CHAT 画像。
    """
    return ModelProfile(
        profile_id=profile_id or _new_uuid(),
        kind=ModelKind.CHAT,
        provider="chat",
        model=model,
        api_endpoint=ENDPOINT,
        region="cn-east",
        max_batch_size=4,
        max_input_tokens=max_input,
        max_output_tokens=max_output,
        price_revision=price_revision,
        priority=10,
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
    )


def _new_uuid() -> UUID:
    """生成新的随机 UUID（每个画像/调用独立，避免跨用例状态耦合）。"""
    from uuid import uuid4

    return uuid4()


class _OfflineStack:
    """离线验证栈：网关、记录器、虚拟时钟与已发送的 HTTPX 请求列表。"""

    def __init__(
        self,
        *,
        gateway: ModelGateway,
        rec: _VerifyRecorder,
        clock: _VerifyClock,
        requests: list[httpx.Request],
        profiles: list[ModelProfile],
        prices: PriceRegistry,
    ) -> None:
        """保存装配结果（由 _build_offline_stack 调用）。

        参数:
            gateway: 已装配网关；rec: 治理记录器；clock: 虚拟时钟；
            requests: MockTransport 记录的请求；profiles: 画像列表；prices: 价格表。
        """
        self.gateway = gateway
        self.rec = rec
        self.clock = clock
        self.requests = requests
        self.profiles = profiles
        self.prices = prices

    def request(
        self, profile: ModelProfile, payload: dict[str, Any], **overrides: Any
    ) -> ModelRequest:
        """构造指向指定画像的模型请求（租户/画像/能力默认对齐）。

        参数:
            profile: 目标画像；payload: 载荷；overrides: 覆盖请求字段。
        返回:
            ModelRequest: 构造完成的模型请求。
        """
        base: dict[str, Any] = {
            "tenant_id": TENANT,
            "profile_id": profile.profile_id,
            "kind": profile.kind,
            "payload": payload,
            "purpose": "qa",
        }
        base.update(overrides)
        return ModelRequest(**base)

    def last_sent(self) -> dict[str, Any]:
        """解析最近一次发出的 HTTP 请求体为 JSON 对象。

        返回:
            dict: 最近一次请求的 JSON 载荷（尚未发送任何请求时断言失败）。
        """
        assert self.requests, "尚无任何 HTTP 请求被发送"
        raw = self.requests[-1].content
        return json.loads(raw) if raw else {}


def _build_offline_stack(
    profiles: Sequence[ModelProfile],
    handler: Handler,
    *,
    prices: PriceRegistry | None = None,
    recorder: _VerifyRecorder | None = None,
    egress_checker: Callable[[ModelRequest, ModelProfile], None] | None = None,
    budget_checker: Callable[[ModelRequest, ModelProfile], None] | None = None,
    max_retries: int = 0,
    limiter: RateLimiter | None = None,
    adapter_options: dict[str, Any] | None = None,
    gateway_options: dict[str, Any] | None = None,
    secret_value: str | None = _KEY,
    transport: httpx.BaseTransport | None = None,
    route_policy: RoutePolicy | None = None,
) -> _OfflineStack:
    """装配独立离线验证栈（MockTransport 仅作传输边界，不真实联网）。

    参数:
        profiles: 画像列表；handler: MockTransport 响应函数；
        prices: 可选价格表；recorder: 可选记录器；
        egress_checker/budget_checker: 可选覆盖治理判定；
        max_retries: 适配器 429/5xx/网络重试次数；
        limiter: 可选真实 RateLimiter（配额对称性验证）；
        adapter_options/gateway_options: 透传构造选项；
        secret_value: 注入密钥（None=无授权）；transport: 可选替换传输；
        route_policy: 可选覆盖路由策略。
    返回:
        _OfflineStack: 装配完成的验证栈。
    """
    profile_list = list(profiles)
    clock = _VerifyClock()
    rec = recorder or _VerifyRecorder()
    requests: list[httpx.Request] = []

    def counting(request: httpx.Request) -> httpx.Response:
        """记录请求后委派给 handler（不产生真实网络）。"""
        requests.append(request)
        return handler(request)

    resolved_transport = transport or httpx.MockTransport(counting)
    secrets = SecretProvider(lambda ref: secret_value if ref else None)
    adapter = HttpxProviderAdapter(
        secrets,
        transport=resolved_transport,
        clock=clock,
        sleep_fn=clock.sleep,
        jitter=lambda: 0.0,
        egress_guard=_guard(),
        max_retries=max_retries,
        backoff_seconds=0.2,
        **(adapter_options or {}),
    )
    registry = prices if prices is not None else _prices_for(*profile_list)
    options = dict(gateway_options or {})
    resolved_route = options.pop("route_policy", None) or route_policy or RoutePolicy(
        profile_list
    )
    gateway = ModelGateway(
        adapter,
        profile_list,
        registry,
        rec.policy(
            limiter=limiter,
            egress_checker=egress_checker,
            budget_checker=budget_checker,
        ),
        secrets,
        route_policy=resolved_route,
        clock=clock,
        now_fn=lambda: NOW,
        sleep_fn=clock.sleep,
        egress_guard=_guard(),
        **options,
    )
    return _OfflineStack(
        gateway=gateway,
        rec=rec,
        clock=clock,
        requests=requests,
        profiles=profile_list,
        prices=registry,
    )


def _embed_ok(
    vectors: Sequence[Any],
    *,
    indices: Sequence[Any] | None = None,
    usage: dict[str, Any] | None = None,
    model: str = "embed-a",
) -> dict[str, Any]:
    """构造 Embedding 成功响应 JSON（向量/索引/usage 可配置）。

    参数:
        vectors: 每个响应项的 embedding 值；indices: 可选的 index 序列；
        usage: 可选 usage 对象；model: 响应 model 字段。
    返回:
        dict: 提供商响应 JSON 对象。
    """
    data: list[dict[str, Any]] = []
    for position, vector in enumerate(vectors):
        item: dict[str, Any] = {"embedding": vector}
        if indices is not None:
            item["index"] = indices[position]
        data.append(item)
    body: dict[str, Any] = {"model": model, "data": data}
    if usage is not None:
        body["usage"] = usage
    return body


def _rerank_ok(
    results: Sequence[Any],
    *,
    usage: dict[str, Any] | None = None,
    model: str = "rerank-a",
) -> dict[str, Any]:
    """构造 Reranker 成功响应 JSON（results/usage 可配置）。

    参数:
        results: 结果项列表（dict 或任意异常值）；
        usage: 可选 usage 对象；model: 响应 model 字段。
    返回:
        dict: 提供商响应 JSON 对象。
    """
    body: dict[str, Any] = {"model": model, "results": list(results)}
    if usage is not None:
        body["usage"] = usage
    return body


def _json_reply(
    status: int = 200,
    body: Any = None,
    *,
    headers: dict[str, str] | None = None,
    raw: str | None = None,
) -> httpx.Response:
    """构造允许 NaN/Inf 的原始 JSON HTTP 响应（用于非有限值拒绝路径）。

    参数:
        status: HTTP 状态码；body: JSON 对象（None 时为空对象）；
        headers: 附加响应头；raw: 原样响应文本（优先于 body）。
    返回:
        httpx.Response: 原始响应（保留合法 JSON 之外的 NaN 文本）。
    """
    merged = {"content-type": "application/json"}
    merged.update(headers or {})
    if raw is not None:
        return httpx.Response(status, content=raw.encode("utf-8"), headers=merged)
    content = json.dumps(
        {} if body is None else body, allow_nan=True, ensure_ascii=False
    ).encode("utf-8")
    return httpx.Response(status, content=content, headers=merged)


def _expected_error(
    exc: DomainError, code: ErrorCode, request: ModelRequest, *, retryable: bool
) -> None:
    """断言领域错误的错误码/可重试性/关联 ID 关联（统一 TypedError 合同）。

    参数:
        exc: 捕获的领域错误；code: 期望错误码；
        request: 原始请求（关联 ID 必须等于请求 ID）；retryable: 期望可重试性。
    """
    assert exc.code == code, f"期望 {code}，实际 {exc.code}: {exc.message}"
    assert exc.retryable is retryable
    assert exc.details, "TypedError 必须携带结构化 details"
    assert exc.details[0].type == "correlation_id"
    assert exc.details[0].message == str(request.request_id)
