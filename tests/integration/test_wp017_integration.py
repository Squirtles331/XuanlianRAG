"""DS-0031 STEP-033 WP-017 集成轨测试：真实 PG + 真实 HTTPX 本地 HTTP 服务。

覆盖 TC-017-INTEGRATION-2（不真实外发、不付费调用）：
- 真实 PostgreSQL（INDUSTRIAL_TEST_PG_URL 指向 DS-0031 独占隔离库，已迁移
  0005 单 head）上的 BudgetLedgerRepository + PgBudgetService（预占/结算/释放/
  attempt 对账/幂等回执）；
- 真实 M01 EgressPolicy（测试回环策略仅放行 127.0.0.1）+ AuditWriter；
- 真实 HTTPX HTTPTransport 与本地 HTTPServer（线程内、127.0.0.1 随机端口）：
  POST /v1/embeddings 与 POST /v1/rerank 真实往返；
- 真实 WP-016/WP-017 ModelGateway + StandardGovernancePort 协同。

每个用例使用独立 uuid4（tenant/root_run）隔离，不共享、不清理他人数据；
不依赖真实外网/provider 凭证，未使用 MockTransport 代替协议栈。
"""
import json
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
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
from industrial_ai.platform.security import (
    AuditWriter,
    DataLevel,
    EgressGrant,
)

from ._wp016_loopback_policy import LocalLoopbackEgressPolicy

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
AGENT = "agent-wp017-integration"
SEED = "wp017-seed-安全原文哨兵"

PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:5432/s01_migration_test_ds0031",
)


def _engine() -> sa.Engine:
    """连接 DS-0031 独占隔离库；不可达显式失败（不静默 skip）。"""
    engine = sa.create_engine(PG_URL, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:
        pytest.fail(f"BLOCKED：真实 PostgreSQL 不可达（{type(exc).__name__}: {exc}）")
    return engine


def _make_handler(mode: str, *, tokens: int = 20):
    """生成可配置行为的本地 HTTP 处理器类（并返回调用记录列表）。

    参数:
        mode: embed_ok / embed_bad_dim / embed_fail / embed_retry_once /
            rerank_ok / rerank_dup / rerank_fail。
        tokens: 成功响应 usage 的计费 token 数。

    返回:
        tuple: (Handler 类, 调用记录列表)。
    """
    calls: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        """本地真实 HTTP 服务：按 mode 返回 Embedding/Reranker 响应。

        职责与不变式约束见模块级说明；不承载跨模块私有实现。
        """

        def do_POST(self):
            """处理 /v1/embeddings 与 /v1/rerank 请求（真实 HTTP I/O）。

            异常与事务/幂等约束见模块级说明与冻结契约。
            """
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length) or b"{}")
            calls.append({"path": self.path, "body": body})
            status, payload = _respond(mode, body, len(calls), tokens)
            raw = json.dumps(payload, allow_nan=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args) -> None:
            """静默访问日志（测试输出清洁）。

            异常与事务/幂等约束见模块级说明与冻结契约。
            """

    return Handler, calls


def _respond(mode: str, body: dict, call_no: int, tokens: int) -> tuple[int, dict]:
    """按 mode 生成 (HTTP 状态码, JSON 载荷)。"""
    model = body.get("model", "embed-a")
    if mode == "embed_fail":
        return 500, {"error": "down"}
    if mode == "embed_retry_once" and call_no == 1:
        return 500, {"error": "temporary"}
    if body.get("input") is not None:
        if mode == "embed_bad_dim":
            return 200, {
                "model": model,
                "data": [{"index": 0, "embedding": [0.1, 0.2]}],
                "usage": {"prompt_tokens": 10},
            }
        inputs = body["input"]
        count = len(inputs) if isinstance(inputs, list) else 1
        data = [
            {"index": index, "embedding": [float(index + 1)] * 4}
            for index in reversed(range(count))
        ]
        return 200, {
            "model": model,
            "data": data,
            "usage": {"prompt_tokens": tokens},
        }
    # Reranker
    if mode == "rerank_fail":
        return 500, {"error": "down"}
    if mode == "rerank_dup":
        return 200, {
            "model": model,
            "results": [
                {"index": 0, "score": 0.5},
                {"index": 0, "score": 0.3},
            ],
            "usage": {"total_tokens": 10},
        }
    docs = body.get("documents", [])
    top_n = body.get("top_n")
    expected = min(top_n, len(docs)) if top_n is not None else len(docs)
    indices = list(range(len(docs) - 1, len(docs) - 1 - expected, -1))
    scores = [round(0.9 - 0.5 * position, 4) for position in range(expected)]
    return 200, {
        "model": model,
        "results": [
            {"index": index, "score": score}
            for index, score in zip(indices, scores, strict=True)
        ],
        "usage": {"total_tokens": tokens},
    }


def _start_server(handler_cls) -> tuple[HTTPServer, str]:
    """启动本地真实 HTTP 服务（127.0.0.1 随机端口）并返回基础 URL /v1。"""
    server = HTTPServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/v1"


def _embedding_profile(
    base_url: str,
    *,
    model="embed-a",
    space="space-wp017",
    priority=0,
    max_batch=3,
) -> ModelProfile:
    """构造集成轨 Embedding 画像（端点指向本地真实 HTTP 服务）。"""
    return ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.EMBEDDING,
        provider_ref="emb",
        provider="emb",
        model=model,
        api_endpoint=base_url,
        secret_ref="sec:emb",
        region="cn-east",
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
        data_level_ceiling=DataLevel.D2_INTERNAL,
        embedding_space=space,
        embedding_dimensions=4,
        embedding_metric="cosine",
        max_batch_size=max_batch,
        max_input_tokens=100,
        max_output_tokens=1,
        price_revision=1,
        priority=priority,
    )


def _rerank_profile(base_url: str, *, model="rerank-a") -> ModelProfile:
    """构造集成轨 Reranker 画像（端点指向本地真实 HTTP 服务）。"""
    return ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.RERANKER,
        provider_ref="rr",
        provider="rr",
        model=model,
        api_endpoint=base_url,
        secret_ref="sec:rr",
        region="cn-east",
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
        data_level_ceiling=DataLevel.D2_INTERNAL,
        max_batch_size=4,
        max_input_tokens=100,
        max_output_tokens=1,
        price_revision=1,
    )


@dataclass
class _Stack:
    """集成轨栈：网关 + 真实 PG 账本 + 审计 + 租户/根任务。"""

    gateway: ModelGateway
    engine: sa.Engine
    repo: BudgetLedgerRepository
    budget: PgBudgetService
    audit: AuditWriter
    prices: PriceRegistry
    tenant: UUID
    principal: UUID
    root_run: UUID


def _build(
    profiles: list[ModelProfile],
    *,
    max_retries: int = 0,
    register_price: bool = True,
) -> _Stack:
    """装配真实 PG/M01/M02 + 本地 HTTP 真实传输的 ModelGateway 栈。"""
    engine = _engine()
    repo = BudgetLedgerRepository(engine)
    tenant, principal, root = uuid4(), uuid4(), uuid4()
    assert repo.create_root(
        tenant, root, Money(amount=Decimal("1"), currency="CNY")
    )
    guard = OutboundGuard(allow_insecure_loopback=True)
    registry = EndpointRegistry(guard=guard)
    catalog = ProviderCatalog(registry=registry)
    url_by_ref: dict[str, str] = {}
    for profile in profiles:
        key = profile.provider_ref or profile.provider
        if key in url_by_ref:
            continue
        url_by_ref[key] = profile.api_endpoint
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
    if register_price:
        for profile in profiles:
            prices.register(
                PriceRevision(
                    revision=profile.price_revision,
                    model_profile_id=profile.profile_id,
                    currency="CNY",
                    input_per_1k=Decimal("0.002"),
                    output_per_1k=Decimal("0"),
                    effective_at=NOW,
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
        SecretProvider(
            lambda ref: "sk-local-wp017" if str(ref).startswith("sec:") else None
        ),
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
        SecretProvider(lambda ref: "sk-local-wp017"),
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
        budget=budget,
        audit=audit,
        prices=prices,
        tenant=tenant,
        principal=principal,
        root_run=root,
    )


def _request(stack: _Stack, profile: ModelProfile, payload: dict) -> ModelRequest:
    """构造集成轨请求（主体/用途/分级/Agent/根任务齐全）。"""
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


def _reservation_rows(stack: _Stack) -> list[dict]:
    """回查本用例根任务的权威 budget_reservation 行（按创建顺序）。"""
    with stack.engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT id, status, reserved_minor, price_revision,"
                " worst_case_tokens, parent_reservation_id"
                " FROM budget_reservation WHERE tenant_id = :t AND root_run_id = :r"
                " ORDER BY created_at, id"
            ),
            {"t": stack.tenant, "r": stack.root_run},
        ).mappings().all()
    return [dict(row) for row in rows]


def _receipt_rows(stack: _Stack) -> list[dict]:
    """回查本租户 usage_receipt 权威行（金额/币种/状态/幂等键）。"""
    with stack.engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT id, ledger_id, actual_minor, currency, status, idempotency_key"
                " FROM usage_receipt WHERE tenant_id = :t ORDER BY created_at, id"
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


def test_embedding_real_http_pg_reserve_settle_receipt_meta_and_cost() -> None:
    """TC-017-INTEGRATION-2：真实 HTTP + 真实 PG 的 Embedding 批量/顺序/meta/成本闭环。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    handler, calls = _make_handler("embed_ok", tokens=30)
    server, base_url = _start_server(handler)
    try:
        profile = _embedding_profile(base_url)
        stack = _build([profile])
        response = stack.gateway.invoke(
            _request(stack, profile, {"input": ["甲", "乙", "丙"]})
        )
        # 向量按 index 恢复原始顺序（服务端倒序返回）。
        assert response.vectors == [
            [1.0, 1.0, 1.0, 1.0],
            [2.0, 2.0, 2.0, 2.0],
            [3.0, 3.0, 3.0, 3.0],
        ]
        assert response.embedding_space is not None
        assert response.embedding_space.space == "space-wp017"
        assert response.embedding_space.dimensions == 4
        assert response.embedding_space.metric == "cosine"
        assert response.embedding_space.profile_id == profile.profile_id
        assert response.batch_size == 3
        assert response.input_tokens == 30 and response.output_tokens == 0
        assert response.usage_source == "provider"
        assert response.cost is not None and response.cost[1] == "CNY"
        # 30/1000*0.002 = 0.00006 CNY = 60 minor。
        assert Decimal(response.cost[0]) == Decimal("0.00006")
        assert response.price_revision == 1
        # 真实 HTTP 请求：路径/载荷形状正确（model 由画像注入）。
        assert len(calls) == 1
        assert calls[0]["path"].endswith("/v1/embeddings")
        assert calls[0]["body"] == {
            "input": ["甲", "乙", "丙"],
            "model": "embed-a",
        }
        # 真实 PG：最坏预占（100 in + 1 out）→ 200 minor，结算实际 60 minor。
        reservations = _reservation_rows(stack)
        assert len(reservations) == 1
        assert reservations[0]["status"] == "settled"
        assert reservations[0]["reserved_minor"] == 200
        assert reservations[0]["price_revision"] == 1
        assert reservations[0]["worst_case_tokens"] == 101
        receipts = _receipt_rows(stack)
        assert len(receipts) == 1
        assert receipts[0]["actual_minor"] == 60
        assert receipts[0]["currency"] == "CNY"
        assert receipts[0]["status"] == "settled"
        assert str(response.request_id) in receipts[0]["idempotency_key"]
        balance = _balance(stack)
        assert balance == {"available": 999_940, "reserved": 0, "spent": 60}
        assert sum(balance.values()) == 1_000_000
        # 审计：外发放行 + 成功结算；最小元数据含向量空间 meta，不含原文/secret。
        actions = [e.action for e in stack.audit.events()]
        assert "egress.authorize" in actions and "model_gateway.invoke" in actions
        invokes = [e for e in stack.audit.events() if e.action == "model_gateway.invoke"]
        assert invokes[-1].allowed is True
        details = invokes[-1].details
        assert details["vector_space"]["space"] == "space-wp017"
        assert details["vector_space"]["metric"] == "cosine"
        assert details["price_revision"] == 1
        dumped = json.dumps(
            [e.model_dump() for e in stack.audit.events()],
            ensure_ascii=False,
            default=str,
        )
        for text in ("甲", "乙", "丙", "sk-local-wp017"):
            assert text not in dumped
    finally:
        server.shutdown()
        server.server_close()


def test_embedding_retry_attempt_persisted_with_migration_0005() -> None:
    """TC-017-INTEGRATION-2：Embedding 5xx 重试的中间 attempt 落入真实 PG 0005 表并结算一次。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    handler, calls = _make_handler("embed_retry_once", tokens=10)
    server, base_url = _start_server(handler)
    try:
        profile = _embedding_profile(base_url)
        stack = _build([profile], max_retries=1)
        response = stack.gateway.invoke(_request(stack, profile, {"input": ["x"]}))
        assert len(calls) == 2
        assert response.input_tokens == 10 and response.usage_source == "provider"
        assert response.cost is not None
        assert Decimal(response.cost[0]) == Decimal("0.00002")
        assert [(a.attempt_no, a.outcome) for a in stack.gateway.attempt_records()] == [
            (1, "server_error")
        ]
        reservations = _reservation_rows(stack)
        assert len(reservations) == 1 and reservations[0]["status"] == "settled"
        # 0005：budget_attempt 明细 + usage_reconciliation（abandoned/repair_key）。
        with stack.engine.connect() as conn:
            joined = conn.execute(
                sa.text(
                    "SELECT a.ordinal, a.outcome, r.status AS recon_status,"
                    " r.repair_key, r.tenant_id AS recon_tenant"
                    " FROM budget_attempt a JOIN usage_reconciliation r"
                    " ON r.id = a.reconciliation_id"
                    " WHERE a.tenant_id = :t ORDER BY a.ordinal"
                ),
                {"t": stack.tenant},
            ).mappings().all()
        rows = [dict(row) for row in joined]
        assert len(rows) == 1
        assert rows[0]["ordinal"] == 1 and rows[0]["outcome"] == "server_error"
        assert rows[0]["recon_status"] == "abandoned"
        assert rows[0]["recon_tenant"] == stack.tenant
        assert rows[0]["repair_key"] == (
            f"attempt:{reservations[0]['id']}:1"
        )
        receipts = _receipt_rows(stack)
        assert len(receipts) == 1 and receipts[0]["actual_minor"] == 20
        assert _balance(stack) == {"available": 999_980, "reserved": 0, "spent": 20}
    finally:
        server.shutdown()
        server.server_close()


def test_embedding_dimension_error_and_provider_failure_release_in_pg() -> None:
    """TC-017-INTEGRATION-2：真实 HTTP 维度错误/5xx 失败 → 预留释放、零回执、零假成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    bad_handler, _ = _make_handler("embed_bad_dim")
    server, base_url = _start_server(bad_handler)
    try:
        profile = _embedding_profile(base_url)
        stack = _build([profile])
        with pytest.raises(DomainError) as exc:
            stack.gateway.invoke(_request(stack, profile, {"input": ["x"]}))
        assert exc.value.code == ErrorCode.EMBED_SPACE_MISMATCH
        assert _reservation_rows(stack)[0]["status"] == "released"
        assert _receipt_rows(stack) == []
        assert _balance(stack) == {"available": 1_000_000, "reserved": 0, "spent": 0}
        assert any(
            e.action == "model_gateway.invoke" and e.allowed is False
            for e in stack.audit.events()
        )
    finally:
        server.shutdown()
        server.server_close()

    fail_handler, fail_calls = _make_handler("embed_fail")
    server2, base_url2 = _start_server(fail_handler)
    try:
        profile2 = _embedding_profile(base_url2)
        stack2 = _build([profile2])
        with pytest.raises(DomainError) as exc2:
            stack2.gateway.invoke(_request(stack2, profile2, {"input": ["x"]}))
        assert exc2.value.code == ErrorCode.PROVIDER_UNAVAILABLE
        assert len(fail_calls) == 1
        assert _reservation_rows(stack2)[0]["status"] == "released"
        assert _receipt_rows(stack2) == []
        assert _balance(stack2) == {
            "available": 1_000_000,
            "reserved": 0,
            "spent": 0,
        }
    finally:
        server2.shutdown()
        server2.server_close()


def test_rerank_real_http_pg_reserve_settle_validated_indices_and_cost() -> None:
    """TC-017-INTEGRATION-2：真实 HTTP + 真实 PG 的 Reranker 校验/结算/成本闭环。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    handler, calls = _make_handler("rerank_ok", tokens=20)
    server, base_url = _start_server(handler)
    try:
        profile = _rerank_profile(base_url)
        stack = _build([profile])
        response = stack.gateway.invoke(
            _request(
                stack,
                profile,
                {
                    "query": "设备报警原因",
                    "documents": ["d0", "d1", "d2"],
                    "top_n": 2,
                },
            )
        )
        assert response.rerank_indices == [2, 1]
        assert response.scores == [0.9, 0.4]
        assert response.input_tokens == 20 and response.output_tokens == 0
        assert response.usage_source == "provider"
        assert response.cost is not None
        assert Decimal(response.cost[0]) == Decimal("0.00004")
        assert response.price_revision == 1
        assert len(calls) == 1 and calls[0]["path"].endswith("/v1/rerank")
        assert calls[0]["body"] == {
            "query": "设备报警原因",
            "documents": ["d0", "d1", "d2"],
            "top_n": 2,
            "model": "rerank-a",
        }
        reservations = _reservation_rows(stack)
        assert len(reservations) == 1
        assert reservations[0]["status"] == "settled"
        assert reservations[0]["reserved_minor"] == 200
        receipts = _receipt_rows(stack)
        assert len(receipts) == 1 and receipts[0]["actual_minor"] == 40
        assert receipts[0]["currency"] == "CNY"
        assert _balance(stack) == {"available": 999_960, "reserved": 0, "spent": 40}
        invokes = [e for e in stack.audit.events() if e.action == "model_gateway.invoke"]
        assert invokes[-1].details["rerank_result_count"] == 2
        assert invokes[-1].details["price_revision"] == 1
        dumped = json.dumps(
            [e.model_dump() for e in stack.audit.events()],
            ensure_ascii=False,
            default=str,
        )
        assert "设备报警原因" not in dumped and "sk-local-wp017" not in dumped
    finally:
        server.shutdown()
        server.server_close()


def test_rerank_invalid_index_releases_and_required_failure_blocks_in_pg() -> None:
    """TC-017-INTEGRATION-2：真实 HTTP 异常索引/必选重排失败 → 阻塞、释放预留、零回执。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    dup_handler, _ = _make_handler("rerank_dup")
    server, base_url = _start_server(dup_handler)
    try:
        profile = _rerank_profile(base_url)
        stack = _build([profile])
        with pytest.raises(DomainError) as exc:
            stack.gateway.invoke(
                _request(stack, profile, {"query": "q", "documents": ["a", "b"]})
            )
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
        assert _reservation_rows(stack)[0]["status"] == "released"
        assert _receipt_rows(stack) == []
        assert _balance(stack) == {
            "available": 1_000_000,
            "reserved": 0,
            "spent": 0,
        }
    finally:
        server.shutdown()
        server.server_close()

    fail_handler, _ = _make_handler("rerank_fail")
    server2, base_url2 = _start_server(fail_handler)
    try:
        profile2 = _rerank_profile(base_url2)
        stack2 = _build([profile2])
        request2 = _request(stack2, profile2, {"query": "q", "documents": ["a", "b"]})
        with pytest.raises(DomainError) as exc2:
            stack2.gateway.rerank_with_degradation(
                request2, rrf_scores=[0.4, 0.2], rerank_required=True
            )
        assert exc2.value.code == ErrorCode.PROVIDER_UNAVAILABLE
        assert _reservation_rows(stack2)[0]["status"] == "released"
        assert _receipt_rows(stack2) == []
        actions = [e.action for e in stack2.audit.events()]
        assert "model_gateway.rerank_blocked" in actions
        assert "model_gateway.rerank_degraded" not in actions

        # 非关键重排：受控降级到既有 RRF 分（来源显式 rrf），真实 PG 预留仍已释放。
        profile3 = _rerank_profile(base_url2)
        stack3 = _build([profile3])
        request3 = _request(stack3, profile3, {"query": "q", "documents": ["a", "b"]})
        outcome = stack3.gateway.rerank_with_degradation(
            request3, rrf_scores=[0.4, 0.2], rerank_required=False
        )
        assert outcome.degraded is True and outcome.source == "rrf"
        assert [(c.index, c.score, c.score_source) for c in outcome.candidates] == [
            (0, 0.4, "rrf"),
            (1, 0.2, "rrf"),
        ]
        assert _reservation_rows(stack3)[0]["status"] == "released"
        degraded = [
            e for e in stack3.audit.events() if e.action == "model_gateway.rerank_degraded"
        ]
        assert len(degraded) == 1 and degraded[0].details["source"] == "rrf"
    finally:
        server2.shutdown()
        server2.server_close()


def test_embedding_cross_space_excluded_and_same_space_fallback_settled_in_pg() -> None:
    """TC-017-INTEGRATION-2：真实 HTTP 跨空间不调用；同空间回退成功结算实际用量。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    handler, calls = _make_handler("embed_ok", tokens=10)

    # 自定义响应：主画像 5xx，同空间备用成功（复用真实 embed_ok 响应形状）。
    class Handler(handler):
        """在主画像 model=embed-a 时返回 500，其余走 embed_ok 正常响应。

        职责与不变式约束见模块级说明；不承载跨模块私有实现。
        """

        def do_POST(self):
            """按 model 注入主画像失败（同空间备用正常）。

            异常与事务/幂等约束见模块级说明与冻结契约。
            """
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length) or b"{}")
            calls.append({"path": self.path, "body": body})
            status, payload = _respond("embed_ok", body, len(calls), 10)
            if body.get("model") == "embed-a":
                status, payload = 500, {"error": "primary down"}
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server, base_url = _start_server(Handler)
    try:
        primary = _embedding_profile(base_url, model="embed-a", priority=0)
        same = _embedding_profile(base_url, model="embed-b", priority=1)
        cross = _embedding_profile(
            base_url, model="embed-c", priority=2, space="space-other"
        )
        stack = _build([primary, same, cross], max_retries=0)
        response = stack.gateway.invoke(
            _request(stack, primary, {"input": ["x"]})
        )
        models = [item["body"]["model"] for item in calls]
        assert models == ["embed-a", "embed-b"]
        assert "embed-c" not in models
        assert response.model == "embed-b"
        assert response.embedding_space is not None
        assert response.embedding_space.space == "space-wp017"
        reservations = _reservation_rows(stack)
        assert [row["status"] for row in reservations] == ["released", "settled"]
        receipts = _receipt_rows(stack)
        assert len(receipts) == 1 and receipts[0]["actual_minor"] == 20
        assert _balance(stack) == {"available": 999_980, "reserved": 0, "spent": 20}
        fallback = [
            e for e in stack.audit.events() if e.action == "model_gateway.fallback"
        ]
        assert fallback and fallback[0].details["vector_space"]["space"] == "space-wp017"
    finally:
        server.shutdown()
        server.server_close()


def test_price_unknown_zero_http_zero_reservation_in_pg() -> None:
    """TC-017-INTEGRATION-2：价格未知 fail-closed（零 HTTP、零 PG 预留、账本不变）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    handler, calls = _make_handler("embed_ok", tokens=10)
    server, base_url = _start_server(handler)
    try:
        profile = _embedding_profile(base_url)
        stack = _build([profile], register_price=False)
        with pytest.raises(DomainError) as exc:
            stack.gateway.invoke(_request(stack, profile, {"input": ["x"]}))
        assert exc.value.code == ErrorCode.PRICE_UNKNOWN
        assert calls == []
        assert _reservation_rows(stack) == []
        assert _receipt_rows(stack) == []
        assert _balance(stack) == {
            "available": 1_000_000,
            "reserved": 0,
            "spent": 0,
        }
        assert any(
            e.action == "model_gateway.invoke" and e.allowed is False
            for e in stack.audit.events()
        )
    finally:
        server.shutdown()
        server.server_close()
