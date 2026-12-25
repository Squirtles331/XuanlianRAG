"""WP-016 独立验证测试装配器（A16·STEP-032 自建，不复用 A09 的 _wp016_helpers）。

与 A09 的 _wp016_helpers.py 相互独立：本模块以冻结契约（05/07/M03）为准，
自行装配 M01（EgressPolicy/AuditWriter）、M02（BudgetService/PriceRegistry）、
M03（ProviderCatalog/RateLimiter/StandardGovernancePort/HttpxProviderAdapter），
固定时钟推进（不依赖真实墙钟），传输边界注入 httpx.MockTransport，并以
显式调用计数器断言「所有调用经 M01/M02、拒绝时传输零调用」。
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import httpx

from industrial_ai.platform.model_gateway import (
    EndpointRegistry,
    HttpxProviderAdapter,
    ModelGateway,
    ModelKind,
    ModelProfile,
    OutboundGuard,
    ProviderCatalog,
    ProviderEndpoint,
    ProviderProfile,
    RateLimiter,
    SecretProvider,
    StandardGovernancePort,
)
from industrial_ai.platform.resources import (
    BudgetService,
    PriceRegistry,
    PriceRevision,
    QuotaGovernor,
)
from industrial_ai.platform.security import (
    AuditWriter,
    DataLevel,
    EgressGrant,
    EgressPolicy,
)

FIXED_NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
HOST = "provider.test"
# 离线测试解析结果（公网文档地址，避免真实 DNS；OutboundGuard 注入）。
RESOLVED_PUBLIC_IP = "93.184.216.34"


def make_test_guard() -> OutboundGuard:
    """构造离线测试用出站守卫（provider.test 固定解析为公网地址）。

    返回:
        OutboundGuard: 注入 stub resolver 的守卫（未知主机解析失败拒绝）。
    """
    return OutboundGuard(
        resolver=lambda host: [RESOLVED_PUBLIC_IP] if host == HOST else []
    )


class FrozenClock:
    """固定单调时钟（测试可推进，不依赖真实墙钟）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self) -> None:
        """初始化为 0 秒。"""
        self.now = 0.0

    def __call__(self) -> float:
        """返回当前固定单调秒数。

        返回: float: 当前时间。
        """
        return self.now

    def advance(self, seconds: float) -> None:
        """推进固定时间。

        参数: seconds: 推进秒数。
        """
        self.now += seconds


def make_profile(
    *,
    profile_id: UUID | None = None,
    kind: ModelKind = ModelKind.CHAT,
    provider: str = "provider-a",
    model: str = "model-a",
    priority: int = 100,
    data_level_ceiling: DataLevel = DataLevel.D2_INTERNAL,
    max_input: int = 8192,
    max_output: int = 4096,
    embedding_space: str | None = None,
    embedding_dimensions: int | None = None,
    fallback_refs: tuple[UUID, ...] = (),
    rate_limit_per_minute: int = 60,
    concurrency_limit: int = 2,
) -> ModelProfile:
    """构造验证画像（provider_ref/端点/secret 引用齐全，字段取冻结契约默认）。

    参数:
        profile_id: 画像 ID（None 自动生成）。
        kind: 能力类型。
        provider: 提供商键。
        model: 模型名。
        priority: 路由优先级。
        data_level_ceiling: 数据分级上限。
        max_input: 输入 token 上限。
        max_output: 输出 token 上限。
        embedding_space: 向量空间（Embedding 用）。
        embedding_dimensions: 向量维度（Embedding 用）。
        fallback_refs: 显式回退画像 ID。
        rate_limit_per_minute: 每分钟速率配额。
        concurrency_limit: 并发配额。

    返回:
        ModelProfile: 验证画像。
    """
    return ModelProfile(
        profile_id=profile_id or uuid4(),
        kind=kind,
        provider_ref=provider,
        provider=provider,
        model=model,
        api_endpoint=f"https://{HOST}/v1",
        secret_ref=f"sec:{provider}",
        region="cn-east",
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
        data_level_ceiling=data_level_ceiling,
        max_input_tokens=max_input,
        max_output_tokens=max_output,
        stream_supported=True,
        embedding_space=embedding_space,
        embedding_dimensions=embedding_dimensions,
        price_revision=1,
        priority=priority,
        fallback_refs=fallback_refs,
        rate_limit_per_minute=rate_limit_per_minute,
        concurrency_limit=concurrency_limit,
    )


def make_grant(
    tenant_id: UUID,
    subject_id: UUID,
    *,
    purpose: str = "qa",
    object_version: str = "profile:1",
    destination: str = f"https://{HOST}/v1",
    max_data_level: DataLevel = DataLevel.D2_INTERNAL,
) -> EgressGrant:
    """构造有效外发授权（目的地/用途/版本/分级全匹配冻结口径）。

    参数:
        tenant_id: 租户。
        subject_id: 主体。
        purpose: 用途。
        object_version: 对象版本。
        destination: 目的地 URL。
        max_data_level: 授权分级上限。

    返回:
        EgressGrant: 外发授权。
    """
    return EgressGrant(
        grant_id=uuid4(),
        tenant_id=tenant_id,
        subject_id=subject_id,
        object_version=object_version,
        purpose=purpose,
        destination=destination,
        max_data_level=max_data_level,
        expires_at=datetime(2026, 12, 31, 23, 59, tzinfo=UTC),
        policy_revision=1,
    )


def build_stack(
    profiles: list[ModelProfile],
    grants: list[EgressGrant],
    handler: object,
    *,
    tenant_id: UUID,
    principal_id: UUID,
    region_allowlist: set[str] | None = None,
    secret: str = "verify-secret",
    stream_retries: int = 2,
    egress_policy: EgressPolicy | None = None,
    max_retries: int = 3,
    retry_time_budget_seconds: float = 120.0,
    quotas: QuotaGovernor | None = None,
) -> tuple[ModelGateway, BudgetService, AuditWriter, RateLimiter, FrozenClock, list[object]]:
    """装配独立验证用富治理网关（M01/M02/审计/限流/目录全注入，调用计数回传）。

    参数:
        profiles: 画像列表（provider 键登记到目录）。
        grants: 外发授权列表。
        handler: httpx.MockTransport 处理器。
        tenant_id: 租户。
        principal_id: 主体。
        region_allowlist: 批准区域集合（None 时缺省 {"cn-east"}；区域白名单
            缺省拒绝，测试栈默认显式批准画像区域）。
        secret: 测试密钥。
        stream_retries: 流式首输出前重试次数。
        egress_policy: 外发策略（None 用默认白名单 provider.test）。
        max_retries: 适配器最大重试次数。
        retry_time_budget_seconds: 适配器退避总预算。
        quotas: M02 配额治理器（可选；注入 BudgetService 以验证分层限额/
            速率/并发，与 WP-016 治理端口结合）。

    返回:
        tuple: (网关, 预算服务, 审计器, 限流器, 固定时钟, 传输调用计数列表)。
    """
    guard = make_test_guard()
    registry = EndpointRegistry(guard=guard)
    catalog = ProviderCatalog(registry=registry)
    for profile in profiles:
        key = profile.provider_ref or profile.provider
        catalog.register(
            key,
            ProviderProfile(
                provider_id=uuid4(),
                revision=1,
                allowed_endpoint_ref=f"ep:{key}",
                secret_ref=f"sec:{key}",
                region=profile.region,
                approved_purposes=profile.approved_purposes,
                data_classes=profile.data_classes,
                enabled=True,
            ),
        )
        registry.register(
            ProviderEndpoint(
                ref=f"ep:{key}", base_url=profile.api_endpoint, region=profile.region
            )
        )
    prices = PriceRegistry()
    for profile in profiles:
        prices.register(
            PriceRevision(
                revision=1,
                model_profile_id=profile.profile_id,
                currency="CNY",
                input_per_1k=Decimal("0.002"),
                output_per_1k=Decimal("0.004"),
                effective_at=FIXED_NOW,
            )
        )
    budget = BudgetService(prices, quotas=quotas)
    audit = AuditWriter()
    clock = FrozenClock()
    limiter = RateLimiter(clock=clock)
    policy_obj = egress_policy or EgressPolicy(
        destination_allowlist={HOST: False},
        approved_data_levels={DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL},
        policy_revision=1,
    )
    builder = StandardGovernancePort(
        egress_policy=policy_obj,
        grants_loader=lambda t, s, p: [g for g in grants if g.tenant_id == t and g.subject_id == s],
        budget_service=budget,
        prices=prices,
        audit_writer=audit,
        rate_limiter=limiter,
        catalog=catalog,
        region_allowlist=(
            region_allowlist if region_allowlist is not None else {"cn-east"}
        ),
        now_fn=lambda: FIXED_NOW,
    )
    policy = builder.build()
    calls: list[object] = []

    def counting_handler(request: httpx.Request) -> httpx.Response:
        # 计数后再委托真实 handler：断言「零调用/一次调用」的独立依据。
        calls.append(request)
        return handler(request)

    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: secret if str(ref).startswith("sec:") else None),
        transport=httpx.MockTransport(counting_handler),
        max_retries=max_retries,
        retry_time_budget_seconds=retry_time_budget_seconds,
        clock=clock,
        sleep_fn=lambda _s: None,
        jitter=lambda: 0.0,
        egress_guard=guard,
    )
    gateway = ModelGateway(
        adapter,
        profiles,
        prices,
        policy,
        SecretProvider(lambda ref: secret),
        catalog=catalog,
        clock=clock,
        now_fn=lambda: FIXED_NOW,
        stream_retries=stream_retries,
        egress_guard=guard,
    )
    return gateway, budget, audit, limiter, clock, calls


def reservation_states(budget: BudgetService) -> list[str]:
    """读取预算账本全部预留状态（独立断言结算/释放/对账用）。

    参数:
        budget: M02 预算服务。

    返回:
        list[str]: 预留状态值列表。
    """
    return [str(item.status.value) for item in budget._reservations.values()]
