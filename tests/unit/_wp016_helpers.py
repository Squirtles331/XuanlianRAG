"""WP-016 测试共享装配器（unit 轨：M01/M02 真实对象 + 内存账本 + 固定时钟）。

本模块把已验收的 M01（EgressPolicy/AuditWriter）、M02（BudgetService/
PriceRegistry）与 M03（ProviderCatalog/RateLimiter/StandardGovernancePort）
装配为富治理网关，供 WP-016 治理/流式测试复用。全部时钟固定推进，
不依赖真实墙钟；传输边界由调用方注入 httpx.MockTransport。
"""
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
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
    RoutePolicy,
    SecretProvider,
    StandardGovernancePort,
)
from industrial_ai.platform.resources import BudgetService, PriceRegistry, PriceRevision
from industrial_ai.platform.security import (
    AuditWriter,
    DataLevel,
    EgressGrant,
    EgressPolicy,
)

NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
HOST = "llm.test"
# 富装配用的测试 Agent（显式路由白名单登记主体，F4 整改后显式路由须登记）。
TEST_AGENT = "agent-wp016"
# llm.test 的离线测试解析结果（公网文档地址，避免真实 DNS；OutboundGuard 注入）。
RESOLVED_PUBLIC_IP = "93.184.216.34"


def make_test_guard() -> OutboundGuard:
    """构造离线测试用出站守卫（llm.test 固定解析为公网地址，不走真实 DNS）。

    返回:
        OutboundGuard: 注入 stub resolver 的守卫（未知主机解析失败拒绝）。
    """
    return OutboundGuard(
        resolver=lambda host: [RESOLVED_PUBLIC_IP] if host == HOST else []
    )


class FakeClock:
    """固定单调时钟（测试可推进，不依赖真实墙钟）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self) -> None:
        """初始化为 0 秒。"""
        self.now = 0.0

    def __call__(self) -> float:
        """返回当前固定时间。

        返回: float: 当前单调秒。
        """
        return self.now

    def advance(self, seconds: float) -> None:
        """推进固定时间。

        参数: seconds: 推进秒数。
        """
        self.now += seconds


def make_chat_profile(
    profile_id: UUID | None = None,
    *,
    provider_ref: str = "openai",
    model: str = "gpt-x",
    priority: int = 100,
    max_input: int = 8192,
    max_output: int = 4096,
    data_level_ceiling: DataLevel = DataLevel.D2_INTERNAL,
    fallback_refs: tuple[UUID, ...] = (),
    rate_limit_per_minute: int = 60,
    concurrency_limit: int = 2,
) -> ModelProfile:
    """构造富装配用 chat 画像（provider_ref/端点引用齐全）。

    参数:
        profile_id: 画像 ID（None 自动生成）。
        provider_ref: 提供商键。
        model: 模型名。
        priority: 路由优先级。
        max_input: 输入上限。
        max_output: 输出上限。
        data_level_ceiling: 数据分级上限。
        fallback_refs: 显式回退画像 ID。
        rate_limit_per_minute: 每分钟速率配额。
        concurrency_limit: 并发配额。

    返回:
        ModelProfile: chat 画像。
    """
    return ModelProfile(
        profile_id=profile_id or uuid4(),
        kind=ModelKind.CHAT,
        provider_ref=provider_ref,
        provider=provider_ref,
        model=model,
        api_endpoint=f"https://{HOST}/v1",
        secret_ref=f"sec:{provider_ref}",
        region="cn-east",
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
        data_level_ceiling=data_level_ceiling,
        max_input_tokens=max_input,
        max_output_tokens=max_output,
        stream_supported=True,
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
    """构造有效外发授权（与富装配 egress 判定口径一致）。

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


def build_rich_stack(
    profiles: list[ModelProfile],
    grants: list[EgressGrant],
    handler: Any,
    *,
    tenant_id: UUID,
    principal_id: UUID,
    region_allowlist: set[str] | None = None,
    secret: str | None = "sk-test",
    stream_retries: int = 2,
    egress_policy: EgressPolicy | None = None,
    sleep_fn: Callable[[float], None] | None = None,
) -> tuple[ModelGateway, BudgetService, AuditWriter, RateLimiter, FakeClock]:
    """装配富治理网关（目录/端点/价格/预算/审计/限流/治理端口全注入）。

    参数:
        profiles: 画像列表（provider_ref 必须在目录登记）。
        grants: 外发授权列表（按租户/主体过滤加载）。
        handler: httpx.MockTransport 处理器。
        tenant_id: 租户。
        principal_id: 调用主体。
        region_allowlist: 批准区域集合（None 时缺省 {"cn-east"}；区域白名单
            缺省拒绝，测试栈默认显式批准画像区域）。
        secret: 测试密钥（secret_ref 以 sec: 开头即返回）。
        stream_retries: 流式首输出前重试次数。
        egress_policy: 外发策略（None 用默认白名单 llm.test）。
        sleep_fn: 网关流式退避睡眠记录器（None 时用真实 time.sleep）。

    返回:
        tuple: (网关, 预算服务, 审计器, 限流器, 固定时钟)。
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
                ref=f"ep:{key}",
                base_url=profile.api_endpoint,
                region=profile.region,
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
                effective_at=NOW,
            )
        )
    budget = BudgetService(prices)
    audit = AuditWriter()
    clock = FakeClock()
    limiter = RateLimiter(clock=clock)
    policy_obj = egress_policy or EgressPolicy(
        destination_allowlist={HOST: False},
        approved_data_levels={DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL},
        policy_revision=1,
    )
    builder = StandardGovernancePort(
        egress_policy=policy_obj,
        grants_loader=lambda t, s, p: [
            g for g in grants if g.tenant_id == t and g.subject_id == s
        ],
        budget_service=budget,
        prices=prices,
        audit_writer=audit,
        rate_limiter=limiter,
        catalog=catalog,
        region_allowlist=region_allowlist if region_allowlist is not None else {"cn-east"},
        now_fn=lambda: NOW,
    )
    policy = builder.build()
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: secret if str(ref).startswith("sec:") else None),
        transport=httpx.MockTransport(handler),
        egress_guard=guard,
    )
    gateway = ModelGateway(
        adapter,
        profiles,
        prices,
        policy,
        SecretProvider(lambda ref: secret),
        catalog=catalog,
        route_policy=RoutePolicy(
            profiles,
            explicit_whitelist={TEST_AGENT: {p.profile_id for p in profiles}},
        ),
        clock=clock,
        now_fn=lambda: NOW,
        stream_retries=stream_retries,
        sleep_fn=sleep_fn,
    )
    return gateway, budget, audit, limiter, clock


def reservation_states(budget: BudgetService) -> list[str]:
    """读取预算账本全部预留状态（测试断言结算/释放/对账用）。

    参数:
        budget: M02 预算服务。

    返回:
        list[str]: 预留状态值列表。
    """
    return [str(item.status.value) for item in budget._reservations.values()]


def sse_body(lines: list[str]) -> bytes:
    """拼接 SSE 响应体（空行分隔，符合 SSE 帧协议）。

    参数:
        lines: SSE 行列表。

    返回:
        bytes: 响应体。
    """
    return ("\n".join(lines) + "\n\n").encode()


def chat_delta_lines(*chunks: str) -> list[str]:
    """构造 chat 增量 SSE 行（每块一个 data 行，内容 JSON 转义）。

    参数:
        chunks: 内容增量序列。

    返回:
        list[str]: SSE data 行列表（合法 JSON 载荷）。
    """
    import json as _json

    return [
        f'data: {{"choices":[{{"delta":{{"content":{_json.dumps(chunk)}}}}}]}}'
        for chunk in chunks
    ]
