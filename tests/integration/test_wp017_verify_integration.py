"""DS-0034 STEP-034 WP-017 独立集成验证（INTEGRATION 轨：TC-017-INTEGRATION-2）。

不依赖 A09 自测 fixture：以独立装配的真实 PostgreSQL 隔离库
（INDUSTRIAL_TEST_PG_URL，0005 单 head）+ 真实 HTTPX/HTTPTransport + 线程内
本机 HTTPServer（127.0.0.1 随机端口，非 MockTransport）+ 真实 M01 EgressPolicy/
AuditWriter + 真实 M02 PgBudgetService/PriceRegistry + StandardGovernancePort/
ModelGateway 验证：真实 HTTP I/O、协议/路径、维度/索引/空间回退、预留→
结算/释放、usage_receipt、budget_attempt/usage_reconciliation、余额守恒、
审计不含原文/secret。

每个用例使用独立 uuid4 tenant/root_run；不清理/不删除既有数据，不触达真实
外网或商业 provider（本地 HTTP 仅测试 fixture），因此不代表 TC-017-MODEL-1。
"""
import json
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import UUID, uuid4

import httpx
import pytest
import sqlalchemy as sa

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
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
from industrial_ai.platform.security import AuditWriter, DataLevel, EgressGrant

from ._wp016_loopback_policy import LocalLoopbackEgressPolicy

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
AGENT = "agent-ds0034-integration"
_KEY = "sk-local-ds0034-verify-not-real"
RAW_SENTINEL = "DS0034-集成原文哨兵-隐私"
PRICE_PER_1K = Decimal("0.002")

# 隔离库默认指向本任务独占库；环境变量可覆盖（必须另行显式提供，不静默跳过）。
PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:5432/s01_migration_test_ds0034",
)

Reply = tuple[int, dict, dict[str, str]]
Responder = Callable[[dict, int], Reply]


def _engine() -> sa.Engine:
    """连接隔离 PostgreSQL；不可达显式失败（不静默 skip）。"""
    engine = sa.create_engine(PG_URL, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - 仅环境不可达路径
        pytest.fail(f"BLOCKED：真实 PostgreSQL 不可达（{type(exc).__name__}: {exc}）")
    return engine


class _LocalServer:
    """真实本机 HTTPServer（127.0.0.1 随机端口）：记录请求并调用 responder。

    仅作受控测试 fixture，不代表真实商业 provider（MODEL 轨仍 BLOCKED）。
    """

    def __init__(self, responder: Responder) -> None:
        """启动后台线程服务；保存响应函数与请求记录列表。"""
        self.calls: list[dict] = []
        self.responder = responder
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                """读取 JSON 请求体、记录真实路径/载荷并回写 JSON 响应。"""
                length = int(self.headers.get("Content-Length", 0))
                raw_body = self.rfile.read(length) or b"{}"
                body = json.loads(raw_body)
                outer.calls.append({"path": self.path, "body": body})
                status, payload, headers = outer.responder(body, len(outer.calls))
                raw = json.dumps(
                    payload, allow_nan=True, ensure_ascii=False
                ).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args: object) -> None:
                """静默访问日志（避免测试输出噪声）。"""

        self.server = HTTPServer(("127.0.0.1", 0), _Handler)
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True
        )
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def close(self) -> None:
        """关闭本地测试服务并回收后台线程。

        具体动作:
            调用 HTTPServer.shutdown 与 server_close，并 join 服务线程，
            确保用例结束后端口释放且无残留后台线程。
        """
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


@dataclass
class _Stack:
    """集成验证栈：网关 + 真实 PG 账本 + 审计 + 租户/根任务。"""

    gateway: ModelGateway
    engine: sa.Engine
    repo: BudgetLedgerRepository
    audit: AuditWriter
    prices: PriceRegistry
    tenant: UUID
    principal: UUID
    root_run: UUID


def _embedding_profile(
    base_url: str,
    *,
    provider_ref: str = "emb",
    model: str = "embed-a",
    space: str = "space-integration",
    dims: int = 4,
    metric: str = "cosine",
    priority: int = 10,
    max_input: int = 100,
    max_output: int = 1,
    price_revision: int = 1,
) -> ModelProfile:
    """构造集成轨 Embedding 画像（provider_ref 与端点由装配注册）。"""
    return ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.EMBEDDING,
        provider_ref=provider_ref,
        provider=provider_ref,
        model=model,
        api_endpoint=base_url,
        secret_ref=f"sec:{provider_ref}",
        region="cn-east",
        embedding_space=space,
        embedding_dimensions=dims,
        embedding_metric=metric,
        max_batch_size=3,
        max_input_tokens=max_input,
        max_output_tokens=max_output,
        price_revision=price_revision,
        priority=priority,
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
        data_level_ceiling=DataLevel.D2_INTERNAL,
    )


def _reranker_profile(
    base_url: str,
    *,
    provider_ref: str = "rr",
    model: str = "rerank-a",
    priority: int = 10,
    max_input: int = 100,
    max_output: int = 1,
    price_revision: int = 1,
) -> ModelProfile:
    """构造集成轨 Reranker 画像（不带任何 embedding 字段）。"""
    return ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.RERANKER,
        provider_ref=provider_ref,
        provider=provider_ref,
        model=model,
        api_endpoint=base_url,
        secret_ref=f"sec:{provider_ref}",
        region="cn-east",
        max_batch_size=4,
        max_input_tokens=max_input,
        max_output_tokens=max_output,
        price_revision=price_revision,
        priority=priority,
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
        data_level_ceiling=DataLevel.D2_INTERNAL,
    )


def _build_stack(
    profiles: list[ModelProfile],
    *,
    register_price: bool = True,
    price_overrides: dict[int, str] | None = None,
    max_retries: int = 0,
) -> _Stack:
    """装配真实 PG/M01/M02 + 真实 HTTPX 传输的网关验证栈（每用例独立租户）。"""
    engine = _engine()
    repo = BudgetLedgerRepository(engine)
    tenant, principal, root = uuid4(), uuid4(), uuid4()
    assert repo.create_root(
        tenant, root, Money(amount=Decimal("1"), currency="CNY")
    )
    guard = OutboundGuard(allow_insecure_loopback=True)
    registry = EndpointRegistry(guard=guard)
    catalog = ProviderCatalog(registry=registry)
    registered: set[str] = set()
    for profile in profiles:
        key = profile.provider_ref or profile.provider
        if key in registered:
            continue
        registered.add(key)
        catalog.register(
            key,
            ProviderProfile(
                provider_id=uuid4(),
                revision=1,
                allowed_endpoint_ref=f"ep:{key}",
                secret_ref=f"sec:{key}",
                region="cn-east",
                approved_purposes=("qa",),
                data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
                enabled=True,
            ),
        )
        registry.register(
            ProviderEndpoint(
                ref=f"ep:{key}", base_url=profile.api_endpoint, region="cn-east"
            )
        )
    prices = PriceRegistry(FrozenClock(NOW))
    overrides = price_overrides or {}
    if register_price:
        for profile in profiles:
            primary_unit = Decimal(overrides.get(profile.price_revision, "0.002"))
            prices.register(
                PriceRevision(
                    revision=profile.price_revision,
                    model_profile_id=profile.profile_id,
                    currency="CNY",
                    input_per_1k=primary_unit,
                    output_per_1k=Decimal("0"),
                    effective_at=NOW - timedelta(days=1),
                )
            )
            for revision, unit in overrides.items():
                if revision == profile.price_revision:
                    continue
                prices.register(
                    PriceRevision(
                        revision=revision,
                        model_profile_id=profile.profile_id,
                        currency="CNY",
                        input_per_1k=Decimal(unit),
                        output_per_1k=Decimal("0"),
                        effective_at=NOW - timedelta(hours=1),
                    )
                )
    budget = PgBudgetService(repo, prices, FrozenClock(NOW))
    audit = AuditWriter()
    limiter = RateLimiter()
    grant = EgressGrant(
        grant_id=uuid4(),
        tenant_id=tenant,
        subject_id=principal,
        object_version="profile:1",
        purpose="qa",
        destination="http://127.0.0.1:1/v1",
        max_data_level=DataLevel.D2_INTERNAL,
        expires_at=datetime(2026, 12, 31, 23, 59, tzinfo=UTC),
        policy_revision=1,
    )
    policy = StandardGovernancePort(
        egress_policy=LocalLoopbackEgressPolicy(
            destination_allowlist={"127.0.0.1": False},
            approved_data_levels={DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL},
            policy_revision=1,
        ),
        grants_loader=lambda t, s, p: [
            g for g in (grant,) if g.tenant_id == t and g.subject_id == s
        ],
        budget_service=budget,
        prices=prices,
        audit_writer=audit,
        rate_limiter=limiter,
        catalog=catalog,
        region_allowlist={"cn-east"},
        now_fn=lambda: NOW,
    ).build()
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: _KEY if str(ref).startswith("sec:") else None),
        transport=httpx.HTTPTransport(),
        max_retries=max_retries,
        backoff_seconds=0.0,
        clock=lambda: 0.0,
        sleep_fn=lambda _seconds: None,
        jitter=lambda: 0.0,
        egress_guard=guard,
    )
    gateway = ModelGateway(
        adapter,
        profiles,
        prices,
        policy,
        SecretProvider(lambda ref: _KEY),
        catalog=catalog,
        route_policy=RoutePolicy(
            profiles, explicit_whitelist={AGENT: {p.profile_id for p in profiles}}
        ),
        clock=lambda: 0.0,
        now_fn=lambda: NOW,
        sleep_fn=lambda _seconds: None,
        egress_guard=guard,
    )
    return _Stack(
        gateway=gateway,
        engine=engine,
        repo=repo,
        audit=audit,
        prices=prices,
        tenant=tenant,
        principal=principal,
        root_run=root,
    )


def _request(stack: _Stack, profile: ModelProfile, payload: dict) -> ModelRequest:
    """构造集成轨请求（租户/主体/用途/分级/Agent/根任务齐全）。"""
    return ModelRequest(
        tenant_id=stack.tenant,
        principal_id=stack.principal,
        agent_ref=AGENT,
        profile_id=profile.profile_id,
        kind=profile.kind,
        payload=payload,
        data_level=DataLevel.D2_INTERNAL,
        purpose="qa",
        root_run_id=stack.root_run,
    )


def _reservations(stack: _Stack) -> list[dict]:
    """回查本用例根任务的权威 budget_reservation 行（创建顺序）。"""
    with stack.engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT id, status, reserved_minor, price_revision,"
                " worst_case_tokens, parent_reservation_id, model_profile_id"
                " FROM budget_reservation WHERE tenant_id = :t AND root_run_id = :r"
                " ORDER BY created_at, id"
            ),
            {"t": stack.tenant, "r": stack.root_run},
        ).mappings().all()
    return [dict(row) for row in rows]


def _receipts(stack: _Stack) -> list[dict]:
    """回查本租户 authoritative usage_receipt 行（金额/币种/状态/幂等键）。"""
    with stack.engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT r.id, r.ledger_id, r.actual_minor, r.currency, r.status,"
                " r.idempotency_key"
                " FROM usage_receipt r"
                " WHERE r.tenant_id = :t ORDER BY r.created_at, r.id"
            ),
            {"t": stack.tenant},
        ).mappings().all()
    return [dict(row) for row in rows]


def _balance(stack: _Stack) -> dict:
    """读取本用例真实 PG 根账本余额（minor 单位）。"""
    balance = stack.repo.balance(stack.tenant, stack.root_run)
    return {
        "available": balance.available_minor,
        "reserved": balance.reserved_minor,
        "spent": balance.spent_minor,
    }


def _full_balance() -> dict:
    """返回 1 CNY 根预算未被扣减时的初始余额字典。"""
    return {"available": 1_000_000, "reserved": 0, "spent": 0}


def _bad_dim_reply(body: dict, call_no: int) -> Reply:
    """返回向量维度与画像不符（2 != 4）的 Embedding 响应。"""
    return (
        200,
        {
            "model": body.get("model"),
            "data": [{"index": 0, "embedding": [0.1, 0.2]}],
            "usage": {"prompt_tokens": 10},
        },
        {},
    )


# ---------------------------------------------------------------------------
# TC-017-INTEGRATION-2：真实 HTTP + 真实 PG 的 Embedding 闭环
# ---------------------------------------------------------------------------


def test_tc017_integration_2_embedding_batch_real_http_pg_settle_cost() -> None:
    """TC-017-INTEGRATION-2：Embedding 批量真实 HTTP/PG 预占→结算→回执→meta→成本。

    真实 HTTP 倒序返回 data[].index，响应须按输入顺序恢复；PG 回查
    budget_reservation(settled, reserved 200 minor, worst_case 101)、
    usage_receipt(actual 60 minor, settled)、账本余额守恒；审计含向量空间
    meta 且不含原文/secret。
    """
    def responder(body: dict, call_no: int) -> Reply:
        """倒序返回 3 条向量（index 与向量内容一致）与 usage=30 tokens。"""
        inputs = body["input"]
        count = len(inputs)
        data = [
            {"index": i, "embedding": [float(i + 1)] * 4}
            for i in reversed(range(count))
        ]
        return (
            200,
            {"model": body.get("model"), "data": data, "usage": {"prompt_tokens": 30}},
            {},
        )

    server = _LocalServer(responder)
    try:
        profile = _embedding_profile(server.base_url)
        stack = _build_stack([profile])
        response = stack.gateway.invoke(
            _request(stack, profile, {"input": [RAW_SENTINEL, "乙", "丙"]})
        )
        assert response.vectors == [[1.0] * 4, [2.0] * 4, [3.0] * 4]
        assert response.embedding_space is not None
        assert response.embedding_space.space == "space-integration"
        assert response.embedding_space.dimensions == 4
        assert response.embedding_space.metric == "cosine"
        assert response.embedding_space.profile_id == profile.profile_id
        assert response.embedding_space.observed_provider_revision is None
        assert response.batch_size == 3
        assert response.usage_source == "provider"
        assert response.input_tokens == 30 and response.output_tokens == 0
        assert response.price_revision == 1
        assert Decimal(response.cost[0]) == Decimal("0.00006")
        assert response.cost[1] == "CNY"
        # 真实 HTTP 请求：路径/载荷形状（model 由画像注入）。
        assert len(server.calls) == 1
        assert server.calls[0]["path"] == "/v1/embeddings"
        assert server.calls[0]["body"] == {
            "input": [RAW_SENTINEL, "乙", "丙"],
            "model": "embed-a",
        }
        # 真实 PG 行回查。
        reservations = _reservations(stack)
        assert len(reservations) == 1
        assert reservations[0]["status"] == "settled"
        assert reservations[0]["reserved_minor"] == 200
        assert reservations[0]["price_revision"] == 1
        assert reservations[0]["worst_case_tokens"] == 101
        assert reservations[0]["parent_reservation_id"] is None
        receipts = _receipts(stack)
        assert len(receipts) == 1
        assert receipts[0]["actual_minor"] == 60
        assert receipts[0]["currency"] == "CNY"
        assert receipts[0]["status"] == "settled"
        assert str(response.request_id) in receipts[0]["idempotency_key"]
        balance = _balance(stack)
        assert balance == {"available": 999_940, "reserved": 0, "spent": 60}
        assert sum(balance.values()) == 1_000_000
        # 审计：外发放行 + 成功结算；最小元数据含向量空间 meta，无原文/secret。
        events = stack.audit.events()
        actions = [e.action for e in events]
        assert "egress.authorize" in actions and "model_gateway.invoke" in actions
        invokes = [e for e in events if e.action == "model_gateway.invoke"]
        assert invokes[-1].allowed is True
        details = invokes[-1].details or {}
        assert details["vector_space"]["space"] == "space-integration"
        assert details["vector_space"]["metric"] == "cosine"
        assert details["price_revision"] == 1
        assert details["usage_source"] == "provider"
        dumped = json.dumps(
            [e.model_dump() for e in events], ensure_ascii=False, default=str
        )
        assert RAW_SENTINEL not in dumped and "乙" not in dumped
        assert _KEY not in dumped
    finally:
        server.close()


def test_tc017_integration_2_embedding_dimension_mismatch_releases_pg() -> None:
    """TC-017-INTEGRATION-2：真实 HTTP 向量维度错误 → 拒绝并释放 PG 预留。

    向量维度 2 != 画像 4 → EMBED_SPACE_MISMATCH（不可重试）；PG 回查
    budget_reservation=released、usage_receipt 0 行、余额全额恢复；审计
    model_gateway.invoke allowed=False，不产生假成功。
    """
    server = _LocalServer(_bad_dim_reply)
    try:
        profile = _embedding_profile(server.base_url)
        stack = _build_stack([profile])
        request = _request(stack, profile, {"input": "维度校验"})
        with pytest.raises(DomainError) as excinfo:
            stack.gateway.invoke(request)

        assert excinfo.value.code == ErrorCode.EMBED_SPACE_MISMATCH
        assert excinfo.value.retryable is False
        assert excinfo.value.details[0].type == "correlation_id"
        assert excinfo.value.details[0].message == str(request.request_id)
        assert any(d.type == "embedding_dimensions" for d in excinfo.value.details)
        assert len(server.calls) == 1
        reservations = _reservations(stack)
        assert [r["status"] for r in reservations] == ["released"]
        assert _receipts(stack) == []
        assert _balance(stack) == _full_balance()
        denies = [
            e
            for e in stack.audit.events()
            if e.action == "model_gateway.invoke" and e.allowed is False
        ]
        assert denies, "维度错误拒绝必须留审计"
    finally:
        server.close()


def test_tc017_integration_2_embedding_estimated_usage_settled_nonzero_pg() -> None:
    """TC-017-INTEGRATION-2：真实 HTTP 响应缺 usage → estimated 按保守上界结算非 0。

    "abcd" 估算 1 token → 费用 0.000002 CNY = 2 minor；PG receipt actual_minor
    必须为 2（不是 0），usage_source=estimated 进入响应与成功审计。
    """
    def responder(body: dict, call_no: int) -> Reply:
        """不返回 usage 的合法 Embedding 响应。"""
        return (
            200,
            {
                "model": body.get("model"),
                "data": [{"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]}],
            },
            {},
        )

    server = _LocalServer(responder)
    try:
        profile = _embedding_profile(server.base_url)
        stack = _build_stack([profile])
        response = stack.gateway.invoke(
            _request(stack, profile, {"input": "abcd"})
        )

        assert response.usage_source == "estimated"
        assert response.input_tokens == 1 and response.output_tokens == 0
        assert Decimal(response.cost[0]) == Decimal("0.000002")
        reservations = _reservations(stack)
        assert len(reservations) == 1 and reservations[0]["status"] == "settled"
        receipts = _receipts(stack)
        assert len(receipts) == 1
        assert receipts[0]["actual_minor"] == 2, "estimated 必须按实估算结算，不得假 0"
        assert _balance(stack) == {
            "available": 999_998,
            "reserved": 0,
            "spent": 2,
        }
        invokes = [
            e for e in stack.audit.events() if e.action == "model_gateway.invoke"
        ]
        assert invokes[-1].allowed is True
        assert (invokes[-1].details or {})["usage_source"] == "estimated"
    finally:
        server.close()


def test_tc017_integration_2_429_retry_attempt_ledger_and_settle_once_pg() -> None:
    """TC-017-INTEGRATION-2：真实 HTTP 429 重试落 0005 对账表且仅结算一次。

    首次 429(Retry-After: 0) → 同预占重试 → 200/usage=10；budget_attempt
    join usage_reconciliation：ordinal=1、outcome=rate_limit、status=abandoned、
    repair_key=attempt:<reservation_id>:1；结算恰 1 回执 20 minor。
    """
    def responder(body: dict, call_no: int) -> Reply:
        """首次 429 带 Retry-After=0，其后返回合法带 usage 响应。"""
        if call_no == 1:
            return 429, {"error": "slow-down"}, {"Retry-After": "0"}
        return (
            200,
            {
                "model": body.get("model"),
                "data": [{"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]}],
                "usage": {"prompt_tokens": 10},
            },
            {},
        )

    server = _LocalServer(responder)
    try:
        profile = _embedding_profile(server.base_url)
        stack = _build_stack([profile], max_retries=1)
        request = _request(stack, profile, {"input": "重试"})
        response = stack.gateway.invoke(request)

        assert len(server.calls) == 2
        assert response.input_tokens == 10
        records = stack.gateway.attempt_records()
        assert [(r.attempt_no, r.outcome) for r in records] == [(1, "rate_limit")]
        assert records[0].request_id == request.request_id
        assert records[0].profile_id == profile.profile_id
        reservations = _reservations(stack)
        assert len(reservations) == 1
        assert reservations[0]["status"] == "settled"
        receipt_rows = _receipts(stack)
        assert len(receipt_rows) == 1
        assert receipt_rows[0]["actual_minor"] == 20
        assert _balance(stack) == {
            "available": 999_980,
            "reserved": 0,
            "spent": 20,
        }
        with stack.engine.connect() as conn:
            joined = conn.execute(
                sa.text(
                    "SELECT a.ordinal, a.outcome, r.status AS recon_status,"
                    " r.repair_key, r.tenant_id AS recon_tenant,"
                    " r.reservation_id AS recon_reservation_id"
                    " FROM budget_attempt a JOIN usage_reconciliation r"
                    " ON r.id = a.reconciliation_id"
                    " WHERE a.tenant_id = :t ORDER BY a.ordinal"
                ),
                {"t": stack.tenant},
            ).mappings().all()
        rows = [dict(row) for row in joined]
        assert len(rows) == 1
        assert rows[0]["ordinal"] == 1
        assert rows[0]["outcome"] == "rate_limit"
        assert rows[0]["recon_status"] == "abandoned"
        assert rows[0]["repair_key"] == f"attempt:{reservations[0]['id']}:1"
        assert rows[0]["recon_reservation_id"] == reservations[0]["id"]
        assert rows[0]["recon_tenant"] == stack.tenant
    finally:
        server.close()


# ---------------------------------------------------------------------------
# TC-017-INTEGRATION-2：真实 HTTP + 真实 PG 的 Reranker 闭环
# ---------------------------------------------------------------------------


def test_tc017_integration_2_rerank_top_n_success_pg_cost() -> None:
    """TC-017-INTEGRATION-2：Reranker 真实 HTTP 成功 → 校验索引/分数并 PG 结算。

    4 文档 top_n=2，外部返回 relevance_score 别名与 [3,1] 索引；PG 回查
    reservation settled、usage_receipt actual_minor=80（40 tokens）、余额守恒；
    成功审计含 rerank_result_count=2 且无 query/documents 原文。
    """
    def responder(body: dict, call_no: int) -> Reply:
        """返回两条带 relevance_score 别名的合法重排结果。"""
        return (
            200,
            {
                "model": body.get("model"),
                "results": [
                    {"index": 3, "relevance_score": 0.9},
                    {"index": 1, "relevance_score": 0.4},
                ],
                "usage": {"total_tokens": 40},
            },
            {},
        )

    server = _LocalServer(responder)
    try:
        profile = _reranker_profile(server.base_url)
        stack = _build_stack([profile])
        response = stack.gateway.invoke(
            _request(
                stack,
                profile,
                {
                    "query": RAW_SENTINEL,
                    "documents": ["d0", "d1", "d2", "d3"],
                    "top_n": 2,
                },
            )
        )

        assert response.rerank_indices == [3, 1]
        assert response.scores == [0.9, 0.4]
        assert response.embedding_space is None
        assert response.batch_size == 4
        assert response.input_tokens == 40 and response.output_tokens == 0
        assert response.usage_source == "provider"
        assert Decimal(response.cost[0]) == Decimal("0.00008")
        assert len(server.calls) == 1
        assert server.calls[0]["path"] == "/v1/rerank"
        assert server.calls[0]["body"] == {
            "query": RAW_SENTINEL,
            "documents": ["d0", "d1", "d2", "d3"],
            "top_n": 2,
            "model": "rerank-a",
        }
        reservations = _reservations(stack)
        assert len(reservations) == 1
        assert reservations[0]["status"] == "settled"
        assert reservations[0]["reserved_minor"] == 200
        assert reservations[0]["price_revision"] == 1
        receipts = _receipts(stack)
        assert len(receipts) == 1
        assert receipts[0]["actual_minor"] == 80
        assert _balance(stack) == {
            "available": 999_920,
            "reserved": 0,
            "spent": 80,
        }
        invokes = [
            e for e in stack.audit.events() if e.action == "model_gateway.invoke"
        ]
        assert invokes[-1].allowed is True
        details = invokes[-1].details or {}
        assert details["rerank_result_count"] == 2
        assert details["price_revision"] == 1
        dumped = json.dumps(
            [e.model_dump() for e in stack.audit.events()],
            ensure_ascii=False,
            default=str,
        )
        assert RAW_SENTINEL not in dumped and _KEY not in dumped
    finally:
        server.close()


def test_tc017_integration_2_rerank_required_failure_blocks_releases_pg() -> None:
    """TC-017-INTEGRATION-2：必选重排失败阻塞 → PG 预留释放、无回执、审计 blocked。

    真实 HTTP 500；rerank_required=True 且提供合法 RRF 分仍必须抛
    PROVIDER_UNAVAILABLE、不降级、无假分数；PG reservation=released、余额全额。
    """
    server = _LocalServer(lambda body, call_no: (500, {"error": "down"}, {}))
    try:
        profile = _reranker_profile(server.base_url)
        stack = _build_stack([profile])
        request = _request(
            stack,
            profile,
            {"query": "q", "documents": ["d0", "d1", "d2"], "top_n": 2},
        )
        with pytest.raises(DomainError) as excinfo:
            stack.gateway.rerank_with_degradation(
                request, rrf_scores=[0.7, 0.2, 0.1], rerank_required=True
            )

        assert excinfo.value.code == ErrorCode.PROVIDER_UNAVAILABLE
        assert excinfo.value.retryable is True
        assert len(server.calls) == 1
        assert [r["status"] for r in _reservations(stack)] == ["released"]
        assert _receipts(stack) == []
        assert _balance(stack) == _full_balance()
        events = stack.audit.events()
        actions = [e.action for e in events]
        assert "model_gateway.rerank_blocked" in actions
        assert "model_gateway.rerank_degraded" not in actions
        blocked = [e for e in events if e.action == "model_gateway.rerank_blocked"]
        assert blocked[-1].allowed is False
    finally:
        server.close()


def test_tc017_integration_2_rerank_optional_rrf_rrf_degrades_releases_pg() -> None:
    """TC-017-INTEGRATION-2：可选重排失败→受控 RRF 降级，PG 释放、来源显式。

    外部 500 且 rerank_required=False、RRF 分等长有限 → outcome source=rrf、
    degraded=True、response=None、候选 score_source=rrf；PG 预留 released、
    零回执、余额全额；审计 rerank_degraded 记录 source/score_source/error。
    """
    server = _LocalServer(lambda body, call_no: (500, {"error": "down"}, {}))
    try:
        profile = _reranker_profile(server.base_url)
        stack = _build_stack([profile])
        request = _request(
            stack,
            profile,
            {"query": "q", "documents": ["d0", "d1", "d2"], "top_n": 2},
        )
        outcome = stack.gateway.rerank_with_degradation(
            request, rrf_scores=[0.7, 0.2, 0.1], rerank_required=False
        )

        assert outcome.degraded is True
        assert outcome.source == "rrf"
        assert outcome.response is None
        assert outcome.error_code == "PROVIDER_UNAVAILABLE"
        assert [(c.index, c.score, c.score_source) for c in outcome.candidates] == [
            (0, 0.7, "rrf"),
            (1, 0.2, "rrf"),
            (2, 0.1, "rrf"),
        ]
        assert len(server.calls) == 1
        assert [r["status"] for r in _reservations(stack)] == ["released"]
        assert _receipts(stack) == []
        assert _balance(stack) == _full_balance()
        events = stack.audit.events()
        degraded = [e for e in events if e.action == "model_gateway.rerank_degraded"]
        assert degraded and degraded[-1].allowed is True
        details = degraded[-1].details or {}
        assert details["source"] == "rrf"
        assert details["score_source"] == "rrf"
        assert details["error"] == "PROVIDER_UNAVAILABLE"
        assert details["candidate_count"] == 3
    finally:
        server.close()


# ---------------------------------------------------------------------------
# TC-017-INTEGRATION-2：真实 HTTP + 真实 PG 的回退 / 价格版本 / 零外发
# ---------------------------------------------------------------------------


def test_tc017_integration_2_cross_space_excluded_same_space_fallback_pg() -> None:
    """TC-017-INTEGRATION-2：同空间回退真实调用并 PG 结算，跨空间候选零调用。

    主模型 500 → 同空间备份成功；跨空间候选从未被 HTTP 调用。PG 两行预留
    [released, settled]、1 回执 40 minor、余额守恒；fallback 审计含 vector_space。
    """
    def responder(body: dict, call_no: int) -> Reply:
        """embed-a 恒 500；同空间 embed-b 成功；跨空间 embed-c 不应被调用。"""
        if body.get("model") == "embed-a":
            return 500, {"error": "primary-down"}, {}
        return (
            200,
            {
                "model": body.get("model"),
                "data": [{"index": 0, "embedding": [2.0, 2.0, 2.0, 2.0]}],
                "usage": {"prompt_tokens": 20},
            },
            {},
        )

    server = _LocalServer(responder)
    try:
        primary = _embedding_profile(
            server.base_url, provider_ref="emb1", model="embed-a", priority=10
        )
        backup = _embedding_profile(
            server.base_url, provider_ref="emb2", model="embed-b", priority=20
        )
        cross = _embedding_profile(
            server.base_url,
            provider_ref="emb3",
            model="embed-c",
            space="space-other",
            priority=1,
        )
        stack = _build_stack([primary, backup, cross])
        response = stack.gateway.invoke(_request(stack, primary, {"input": "x"}))

        assert [c["body"]["model"] for c in server.calls] == ["embed-a", "embed-b"]
        assert response.embedding_space is not None
        assert response.embedding_space.profile_id == backup.profile_id
        assert response.embedding_space.space == "space-integration"
        assert response.vectors == [[2.0, 2.0, 2.0, 2.0]]
        reservations = _reservations(stack)
        assert [r["status"] for r in reservations] == ["released", "settled"]
        receipts = _receipts(stack)
        assert len(receipts) == 1 and receipts[0]["actual_minor"] == 40
        assert _balance(stack) == {
            "available": 999_960,
            "reserved": 0,
            "spent": 40,
        }
        fallback = [
            e for e in stack.audit.events() if e.action == "model_gateway.fallback"
        ]
        assert fallback, "回退必须有审计"
        details = fallback[-1].details or {}
        assert details["error"] == "PROVIDER_UNAVAILABLE"
        assert details["vector_space"]["space"] == "space-integration"
        assert details["vector_space"]["dimensions"] == 4
        assert details["vector_space"]["metric"] == "cosine"
    finally:
        server.close()


def test_tc017_integration_2_pinned_price_revision_pg_reservation_and_receipt() -> None:
    """TC-017-INTEGRATION-2：画像钉住 price_revision=1 时预占与回执同用 rev1 价格。

    同时注册 rev1(0.002)/rev2(0.004)；画像钉住 rev1；10 tokens 的实际回执
    actual_minor=20（rev1）、budget_reservation.price_revision=1 且
    reserved_minor=200（rev1 最坏预占），不得按最新 rev2 计价/记录。
    """
    def responder(body: dict, call_no: int) -> Reply:
        """返回带 usage=10 tokens 的合法 Embedding 响应。"""
        return (
            200,
            {
                "model": body.get("model"),
                "data": [{"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]}],
                "usage": {"prompt_tokens": 10},
            },
            {},
        )

    server = _LocalServer(responder)
    try:
        profile = _embedding_profile(server.base_url, price_revision=1)
        stack = _build_stack(
            [profile], price_overrides={1: "0.002", 2: "0.004"}
        )
        response = stack.gateway.invoke(
            _request(stack, profile, {"input": "押价版本"})
        )

        assert response.price_revision == 1
        assert response.cost is not None
        assert Decimal(response.cost[0]) == Decimal("0.00002")
        reservations = _reservations(stack)
        assert len(reservations) == 1
        assert reservations[0]["status"] == "settled"
        assert reservations[0]["price_revision"] == 1, (
            "预占必须使用画像声明的 price_revision（不得被更新后的 rev2 替换）；"
            f"实际 {reservations[0]['price_revision']}"
        )
        assert reservations[0]["reserved_minor"] == 200, (
            f"rev1 最坏预占应为 200 minor；实际 {reservations[0]['reserved_minor']}"
        )
        receipts = _receipts(stack)
        assert len(receipts) == 1
        assert receipts[0]["actual_minor"] == 20
        assert _balance(stack) == {
            "available": 999_980,
            "reserved": 0,
            "spent": 20,
        }
    finally:
        server.close()


def test_tc017_integration_2_unknown_price_zero_http_zero_pg() -> None:
    """TC-017-INTEGRATION-2：价格未知 → PRICE_UNKNOWN，零 HTTP、零 PG 预留/回执。

    未注册价格时：真实服务器调用 0 次、budget_reservation 0 行、
    usage_receipt 0 行、余额保持全额；审计 invoke allowed=False。
    """
    server = _LocalServer(
        lambda body, call_no: (
            200,
            {
                "model": "embed-a",
                "data": [{"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]}],
                "usage": {"prompt_tokens": 10},
            },
            {},
        )
    )
    try:
        profile = _embedding_profile(server.base_url)
        stack = _build_stack([profile], register_price=False)
        request = _request(stack, profile, {"input": "x"})
        with pytest.raises(DomainError) as excinfo:
            stack.gateway.invoke(request)

        assert excinfo.value.code == ErrorCode.PRICE_UNKNOWN
        assert excinfo.value.retryable is False
        assert server.calls == []
        assert _reservations(stack) == []
        assert _receipts(stack) == []
        assert _balance(stack) == _full_balance()
        events = stack.audit.events()
        denies = [
            e
            for e in events
            if e.action == "model_gateway.invoke" and e.allowed is False
        ]
        assert denies
    finally:
        server.close()


def test_tc017_integration_2_invalid_index_responses_release_pg() -> None:
    """TC-017-INTEGRATION-2：真实 HTTP 返回重复索引（Embedding/Reranker）→ 拒绝释放。

    两类非法索引响应 → MODEL_SCHEMA_INVALID（不可重试）；PG 预留 released、
    零回执、余额全额；不产生假成功。
    """
    def responder(body: dict, call_no: int) -> Reply:
        """同时覆盖 Embedding 重复 index 与 Reranker 重复 index 的非法响应。"""
        if "input" in body:
            return (
                200,
                {
                    "model": body.get("model"),
                    "data": [
                        {"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]},
                        {"index": 0, "embedding": [0.5, 0.6, 0.7, 0.8]},
                    ],
                    "usage": {"prompt_tokens": 10},
                },
                {},
            )
        return (
            200,
            {
                "model": body.get("model"),
                "results": [
                    {"index": 0, "score": 0.5},
                    {"index": 0, "score": 0.4},
                ],
                "usage": {"total_tokens": 10},
            },
            {},
        )

    server = _LocalServer(responder)
    try:
        embed = _embedding_profile(server.base_url, provider_ref="emb")
        rerank = _reranker_profile(server.base_url, provider_ref="rr")
        stack = _build_stack([embed, rerank])

        embed_req = _request(stack, embed, {"input": ["a", "b"]})
        with pytest.raises(DomainError) as exc1:
            stack.gateway.invoke(embed_req)
        assert exc1.value.code == ErrorCode.MODEL_SCHEMA_INVALID
        assert exc1.value.retryable is False

        rerank_req = _request(
            stack, rerank, {"query": "q", "documents": ["d0", "d1"], "top_n": 2}
        )
        with pytest.raises(DomainError) as exc2:
            stack.gateway.invoke(rerank_req)
        assert exc2.value.code == ErrorCode.MODEL_SCHEMA_INVALID
        assert exc2.value.retryable is False

        assert len(server.calls) == 2
        reservations = _reservations(stack)
        assert [r["status"] for r in reservations] == ["released", "released"]
        assert _receipts(stack) == []
        assert _balance(stack) == _full_balance()
    finally:
        server.close()
