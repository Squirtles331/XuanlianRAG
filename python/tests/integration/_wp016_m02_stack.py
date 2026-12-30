"""DS-0026 STEP-032 合并树复验：已验收 M02（真实 PG）与 WP-016 治理端口装配。

本模块仅供 A16 本轮 M02-FUNC/EDGE 与 F6 账本级 attempt 对账复验使用：
- 真实 PostgreSQL（INDUSTRIAL_TEST_PG_URL 指向 DS-0026 隔离库）上的
  BudgetLedgerRepository + PgBudgetService（已验收 WP-015 / 222fb11）；
- 真实 M01 EgressPolicy（policy_revision=1）+ AuditWriter；
- 真实 WP-016 StandardGovernancePort / ModelGateway / HttpxProviderAdapter；
- 传输用 httpx.MockTransport + 注入 stub 出站守卫（离线公开地址解析），
  不发起任何真实外网/付费调用。

每个用例用独立 uuid4（tenant/root_run）隔离，不共享、不清理他人数据。
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy import Engine

from industrial_ai.contracts.clock import FrozenClock as UtcFrozenClock
from industrial_ai.platform.model_gateway import (
    EndpointRegistry,
    HttpxProviderAdapter,
    ModelGateway,
    ModelKind,
    ModelProfile,
    ModelRequest,
    OutboundGuard,
    ProviderCatalog,
    ProviderEndpoint,
    ProviderProfile,
    RateLimiter,
    RoutePolicy,
    SecretProvider,
    StandardGovernancePort,
)
from industrial_ai.platform.resources import (
    BudgetLedgerRepository,
    Money,
    PgBudgetService,
    PriceRegistry,
    PriceRevision,
)
from industrial_ai.platform.security import (
    AuditWriter,
    DataLevel,
    EgressGrant,
    EgressPolicy,
)

NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
HOST = "provider.test"
# 离线测试解析结果（公网文档地址，避免真实 DNS；OutboundGuard 注入）。
RESOLVED_PUBLIC_IP = "93.184.216.34"
# 显式路由白名单登记的测试 Agent（F4 整改后显式路由须登记主体）。
AGENT = "agent-ds0026-m02"
TENANT = uuid4()
PRINCIPAL = uuid4()


def resolved_pg_url() -> str:
    """读取 DS-0026 隔离库连接串（由执行环境显式注入）。

    返回:
        str: 真实 PostgreSQL SQLAlchemy URL。
    """
    import os

    return os.environ.get(
        "INDUSTRIAL_TEST_PG_URL",
        "postgresql+psycopg://postgres@localhost:5432/s01_migration_test_ds0026",
    )


def make_engine() -> Engine:
    """连接真实 PG；不可达以 pytest.fail 记 BLOCKED（不 skip、不假称通过）。

    返回:
        Engine: 真实 PG 引擎。
    """
    # 每例单独建引擎，连接归还时立即关闭，避免跨用例累积空闲会话。
    engine = sa.create_engine(resolved_pg_url(), poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:
        pytest.fail(f"BLOCKED：真实 PostgreSQL 不可达（{type(exc).__name__}: {exc}）")
    return engine


class MonoClock:
    """固定单调时钟（测试可推进，不依赖真实墙钟）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self) -> None:
        """初始化为 0 秒。"""
        self.now = 0.0

    def __call__(self) -> float:
        """返回当前固定单调秒数。

        返回:
            float: 当前固定时间。
        """
        return self.now

    def advance(self, seconds: float) -> None:
        """推进固定时间。

        参数:
            seconds: 推进秒数。
        """
        self.now += seconds


def make_guard() -> OutboundGuard:
    """构造离线测试用出站守卫（provider.test 固定解析为公网地址）。

    返回:
        OutboundGuard: 注入 stub resolver 的守卫（未知主机解析失败拒绝）。
    """
    return OutboundGuard(resolver=lambda host: [RESOLVED_PUBLIC_IP] if host == HOST else [])


def make_profile(
    *,
    rate_limit_per_minute: int = 60,
    concurrency_limit: int = 2,
) -> ModelProfile:
    """构造复验画像（provider_ref/端点/secret 引用齐全，价格版本 1）。

    参数:
        rate_limit_per_minute: 每分钟速率配额。
        concurrency_limit: 并发配额。

    返回:
        ModelProfile: chat 画像（max_input=8192, max_output=4096）。
    """
    return ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider_ref="provider-a",
        provider="provider-a",
        model="model-a",
        api_endpoint=f"https://{HOST}/v1",
        secret_ref="sec:provider-a",
        region="cn-east",
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
        data_level_ceiling=DataLevel.D2_INTERNAL,
        max_input_tokens=8192,
        max_output_tokens=4096,
        stream_supported=True,
        price_revision=1,
        rate_limit_per_minute=rate_limit_per_minute,
        concurrency_limit=concurrency_limit,
    )


def make_grant(tenant_id: UUID, subject_id: UUID) -> EgressGrant:
    """构造与默认画像/策略版本匹配的有效外发授权。

    参数:
        tenant_id: 租户。
        subject_id: 主体。

    返回:
        EgressGrant: 外发授权（policy_revision=1）。
    """
    return EgressGrant(
        grant_id=uuid4(),
        tenant_id=tenant_id,
        subject_id=subject_id,
        object_version="profile:1",
        purpose="qa",
        destination=f"https://{HOST}/v1",
        max_data_level=DataLevel.D2_INTERNAL,
        expires_at=datetime(2026, 12, 31, 23, 59, tzinfo=UTC),
        policy_revision=1,
    )


def ok_response(request_id: str = "cmpl-ds0026-ok") -> dict[str, Any]:
    """构造 OpenAI 兼容成功响应（prompt=10, completion=5）。

    参数:
        request_id: provider 响应 id（结算幂等键组成之一）。

    返回:
        dict: 成功响应 JSON。
    """
    return {
        "id": request_id,
        "model": "model-a",
        "choices": [{"message": {"role": "assistant", "content": "M02 合并树复验答复"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


@dataclass
class PgStack:
    """真实 PG 复验栈（网关 + M02 仓储/服务 + M01 审计 + 计数）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    gateway: ModelGateway
    engine: Engine
    repo: BudgetLedgerRepository
    budget: PgBudgetService
    prices: PriceRegistry
    audit: AuditWriter
    limiter: RateLimiter
    profile: ModelProfile
    tenant_id: UUID = field(default_factory=uuid4)
    principal_id: UUID = field(default_factory=uuid4)
    root_run_id: UUID = field(default_factory=uuid4)
    calls: list[httpx.Request] = field(default_factory=list)


def build_pg_stack(
    handler: Any,
    *,
    price_mode: str = "ok",
    rate_limit_per_minute: int = 60,
    concurrency_limit: int = 2,
    max_retries: int = 0,
    budget: str = "1",
) -> PgStack:
    """装配真实 PG（M02）+ 真实 M01 + WP-016 治理端口网关栈。

    参数:
        handler: httpx.MockTransport 处理器。
        price_mode: ok（有效价格）/ missing（缺价格）/ expired（价格已过期）。
        rate_limit_per_minute: 画像速率配额。
        concurrency_limit: 画像并发配额。
        max_retries: 适配器最大重试次数。
        budget: 根预算金额（CNY，Decimal 字符串）。

    返回:
        PgStack: 已装配的复验栈。
    """
    engine = make_engine()
    repo = BudgetLedgerRepository(engine)
    tenant, principal, root = uuid4(), uuid4(), uuid4()
    assert repo.create_root(tenant, root, Money(amount=Decimal(budget), currency="CNY"))
    profile = make_profile(
        rate_limit_per_minute=rate_limit_per_minute,
        concurrency_limit=concurrency_limit,
    )
    guard = make_guard()
    registry = EndpointRegistry(guard=guard)
    catalog = ProviderCatalog(registry=registry)
    catalog.register(
        "provider-a",
        ProviderProfile(
            provider_id=uuid4(),
            revision=1,
            allowed_endpoint_ref="ep:provider-a",
            secret_ref="sec:provider-a",
            region="cn-east",
            approved_purposes=("qa",),
            data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
            enabled=True,
        ),
    )
    registry.register(
        ProviderEndpoint(ref="ep:provider-a", base_url=f"https://{HOST}/v1", region="cn-east")
    )
    prices = PriceRegistry(UtcFrozenClock(NOW))
    if price_mode == "ok":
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
    elif price_mode == "expired":
        prices.register(
            PriceRevision(
                revision=1,
                model_profile_id=profile.profile_id,
                currency="CNY",
                input_per_1k=Decimal("0.002"),
                output_per_1k=Decimal("0.004"),
                effective_at=NOW,
                expires_at=NOW,
            )
        )
    elif price_mode != "missing":
        raise ValueError(f"未知 price_mode: {price_mode}")
    budget_service = PgBudgetService(repo, prices, clock=UtcFrozenClock(NOW))
    audit = AuditWriter()
    clock = MonoClock()
    limiter = RateLimiter(clock=clock)
    egress = EgressPolicy(
        destination_allowlist={HOST: False},
        approved_data_levels={DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL},
        policy_revision=1,
        audit=audit,
    )
    builder = StandardGovernancePort(
        egress_policy=egress,
        grants_loader=lambda t, s, p: [
            g for g in (make_grant(tenant, principal),) if g.tenant_id == t and g.subject_id == s
        ],
        budget_service=budget_service,
        prices=prices,
        audit_writer=audit,
        rate_limiter=limiter,
        catalog=catalog,
        region_allowlist={"cn-east"},
        now_fn=lambda: NOW,
    )
    policy = builder.build()
    calls: list[httpx.Request] = []

    def counting_handler(request: httpx.Request) -> httpx.Response:
        """记录传输调用后委托真实处理器（零调用/次数断言的独立依据）。

        参数:
            request: 传输请求。

        返回:
            httpx.Response: 处理器响应。
        """
        calls.append(request)
        return handler(request)

    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: "sk-ds0026-test" if str(ref).startswith("sec:") else None),
        transport=httpx.MockTransport(counting_handler),
        max_retries=max_retries,
        retry_time_budget_seconds=120.0,
        clock=clock,
        sleep_fn=lambda _s: None,
        jitter=lambda: 0.0,
        egress_guard=guard,
    )
    gateway = ModelGateway(
        adapter,
        [profile],
        prices,
        policy,
        SecretProvider(lambda ref: "sk-ds0026-test"),
        catalog=catalog,
        route_policy=RoutePolicy([profile], explicit_whitelist={AGENT: {profile.profile_id}}),
        clock=clock,
        now_fn=lambda: NOW,
        sleep_fn=lambda _s: None,
        egress_guard=guard,
    )
    return PgStack(
        gateway=gateway,
        engine=engine,
        repo=repo,
        budget=budget_service,
        prices=prices,
        audit=audit,
        limiter=limiter,
        profile=profile,
        tenant_id=tenant,
        principal_id=principal,
        root_run_id=root,
        calls=calls,
    )


def make_request(stack: PgStack, **overrides: Any) -> ModelRequest:
    """构造复验用 chat 请求（主体/用途/分级/Agent 齐全，固定租户与根任务）。

    参数:
        stack: 已装配 PgStack。
        overrides: 覆盖请求字段。

    返回:
        ModelRequest: 复验请求。
    """
    base: dict[str, Any] = dict(
        tenant_id=stack.tenant_id,
        principal_id=stack.principal_id,
        agent_ref=AGENT,
        profile_id=stack.profile.profile_id,
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "合并树复验内容"}]},
        data_level=DataLevel.D2_INTERNAL,
        purpose="qa",
        root_run_id=stack.root_run_id,
    )
    base.update(overrides)
    return ModelRequest(**base)


def reservation_rows(
    stack: PgStack, tenant_id: UUID | None = None, root_run_id: UUID | None = None
) -> list[dict[str, Any]]:
    """回查 budget_reservation 权威行（按租户/根任务或全栈）。

    参数:
        stack: 已装配 PgStack。
        tenant_id: 可选租户过滤（默认 stack.tenant_id）。
        root_run_id: 可选根任务过滤（默认 stack.root_run_id）。

    返回:
        list[dict]: 权威行（id/status/reserved_minor/parent_reservation_id/…）。
    """
    t = tenant_id or stack.tenant_id
    r = root_run_id or stack.root_run_id
    with stack.engine.connect() as conn:
        rows = (
            conn.execute(
                sa.text(
                    "SELECT id, tenant_id, root_run_id, parent_reservation_id,"
                    " model_profile_id, reserved_minor, currency, worst_case_tokens,"
                    " status, price_revision, row_version"
                    " FROM budget_reservation WHERE tenant_id = :t AND root_run_id = :r"
                    " ORDER BY created_at, id"
                ),
                {"t": t, "r": r},
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


def reconciliation_rows(stack: PgStack, reservation_id: UUID) -> list[dict[str, Any]]:
    """回查 usage_reconciliation 逐预留对账行（F6 账本级证据）。

    参数:
        stack: 已装配 PgStack。
        reservation_id: 预算预留 ID。

    返回:
        list[dict]: status/repair_key/source_cursor 等对账行。
    """
    with stack.engine.connect() as conn:
        rows = (
            conn.execute(
                sa.text(
                    "SELECT id, tenant_id, reservation_id, status, repair_key,"
                    " source_cursor, row_version"
                    " FROM usage_reconciliation WHERE reservation_id = :r"
                    " ORDER BY created_at, id"
                ),
                {"r": reservation_id},
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


def receipt_count(stack: PgStack) -> int:
    """统计当前根账本的 usage_receipt 行数（幂等不重复扣款的独立证据）。

    参数:
        stack: 已装配 PgStack。

    返回:
        int: usage_receipt 行数。
    """
    with stack.engine.connect() as conn:
        value = conn.execute(
            sa.text(
                "SELECT COUNT(*) FROM usage_receipt WHERE ledger_id ="
                " (SELECT id FROM budget_ledger WHERE tenant_id = :t"
                " AND root_run_id = :r)"
            ),
            {"t": stack.tenant_id, "r": stack.root_run_id},
        ).scalar_one()
    return int(value)
