"""S02/WP-016 集成轨测试（真实本地 HTTP 服务：httpx 真实 I/O，无外部网络）。

覆盖真实协议栈上的网关行为（TC-016-POS/NEG 检查点在真实 HTTP 上复验）：
- 非流式 chat 真实往返（JSON + usage 结算）；
- SSE 流式真实往返（逐块 flush + [DONE]，done 事件 + 实际用量结算）；
- 真实 429 + Retry-After 重试成功（真实网络栈）；
- 流中断（连接提前关闭）→ partial + PENDING 对账；
- 治理门禁在真实栈上 fail-closed（无授权零连接）。
全部经 M01 外发 + M02 预算（富装配），本地 HTTPServer 线程内服务。
"""

import json
import threading
from datetime import UTC, datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4

import httpx
import pytest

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
    BudgetService,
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

TENANT = uuid4()
PRINCIPAL = uuid4()
NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
# 显式路由白名单登记的测试 Agent（F4 整改后显式路由必须登记主体）。
AGENT = "agent-integration-test"


class _GatewayHandler(BaseHTTPRequestHandler):
    """本地真实 HTTP 服务：OpenAI 兼容 chat/SSE 端点（行为可配置故障注入）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    mode = "json"  # json | sse | ratelimit | disconnect
    calls = 0

    def do_POST(self):
        """处理 chat 请求（真实 HTTP I/O，按 mode 注入行为）。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        length = int(self.headers.get("Content-Length", 0))
        json.loads(self.rfile.read(length) or b"{}")
        _GatewayHandler.calls += 1
        if _GatewayHandler.mode == "ratelimit" and _GatewayHandler.calls == 1:
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if _GatewayHandler.mode in ("json", "ratelimit"):
            payload = json.dumps(
                {
                    "id": "cmpl-local",
                    "model": "gpt-x",
                    "choices": [{"message": {"role": "assistant", "content": "本地答复"}}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 8},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        # SSE 模式：逐块 flush（真实流式传输），随后 [DONE]/提前断开。
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        first = 'data: {"choices":[{"delta":{"content":"流式"}}]}\n\n'.encode()
        self.wfile.write(first)
        self.wfile.flush()
        if _GatewayHandler.mode == "disconnect":
            # 首输出后连接断开：模拟断流（partial 语义）。
            self.connection.shutdown(1)
            self.connection.close()
            return
        second = (
            'data: {"choices":[{"delta":{"content":"答复"}}]}\n\n'
            'data: {"choices":[{"delta":{}}],"usage":{"prompt_tokens":5,'
            '"completion_tokens":4}}\n\n'
            "data: [DONE]\n\n"
        ).encode()
        self.wfile.write(second)
        self.wfile.flush()

    def log_message(self, *args) -> None:
        """禁用回环夹具的 HTTP 访问日志。

        不向标准错误输出原始路径、请求头或身份材料。
        """
        return None


def _start_server(handler_cls) -> tuple[HTTPServer, threading.Thread, str]:
    """启动本地真实 HTTP 服务（127.0.0.1 随机端口）。

    参数:
        handler_cls: 请求处理器类。

    返回:
        tuple: (服务器, 服务线程, 基础 URL)。
    """
    server = HTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    return server, thread, f"http://127.0.0.1:{port}"


def _rich_stack(
    endpoint_url: str,
    grants: list[EgressGrant],
    *,
    strict_adapter_guard: bool = False,
) -> tuple[ModelGateway, BudgetService, AuditWriter]:
    """装配富治理网关（真实 HTTP 传输指向本地服务）。

    参数:
        endpoint_url: 本地服务基础 URL。
        grants: 外发授权列表。
        strict_adapter_guard: True 时适配器用严格守卫（回环拒绝，拨号前拒绝）。

    返回:
        tuple: (网关, 预算服务, 审计器)。
    """
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider_ref="local",
        provider="local",
        model="gpt-x",
        api_endpoint=endpoint_url,
        secret_ref="sec:local",
        region="cn-east",
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
        data_level_ceiling=DataLevel.D2_INTERNAL,
        stream_supported=True,
        price_revision=1,
    )
    # 离线本地基线：显式启用回环明文（http://127.0.0.1 本地线程服务）。
    baseline_guard = OutboundGuard(allow_insecure_loopback=True)
    registry = EndpointRegistry(guard=baseline_guard)
    catalog = ProviderCatalog(registry=registry)
    catalog.register(
        "local",
        ProviderProfile(
            provider_id=uuid4(),
            revision=1,
            allowed_endpoint_ref="ep:local",
            secret_ref="sec:local",
            region="cn-east",
            approved_purposes=("qa",),
            data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
            enabled=True,
        ),
    )
    registry.register(ProviderEndpoint(ref="ep:local", base_url=endpoint_url, region="cn-east"))
    prices = PriceRegistry()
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
    limiter = RateLimiter()
    builder = StandardGovernancePort(
        egress_policy=LocalLoopbackEgressPolicy(
            destination_allowlist={"127.0.0.1": False},
            approved_data_levels={DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL},
            policy_revision=1,
        ),
        grants_loader=lambda t, s, p: [g for g in grants if g.tenant_id == t and g.subject_id == s],
        budget_service=budget,
        prices=prices,
        audit_writer=audit,
        rate_limiter=limiter,
        catalog=catalog,
        region_allowlist={"cn-east"},
        now_fn=lambda: NOW,
    )
    policy = builder.build()
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: "sk-local" if str(ref).startswith("sec:") else None),
        transport=httpx.HTTPTransport(),
        egress_guard=OutboundGuard() if strict_adapter_guard else baseline_guard,
    )
    gateway = ModelGateway(
        adapter,
        [profile],
        prices,
        policy,
        SecretProvider(lambda ref: "sk-local"),
        catalog=catalog,
        now_fn=lambda: NOW,
        route_policy=RoutePolicy([profile], explicit_whitelist={AGENT: {profile.profile_id}}),
    )
    return gateway, budget, audit, profile


def _grant() -> EgressGrant:
    """构造外发授权（目的地 127.0.0.1 本地服务）。

    返回: EgressGrant: 外发授权。
    """
    return EgressGrant(
        grant_id=uuid4(),
        tenant_id=TENANT,
        subject_id=PRINCIPAL,
        object_version="profile:1",
        purpose="qa",
        destination="http://127.0.0.1:1/v1",
        max_data_level=DataLevel.D2_INTERNAL,
        expires_at=datetime(2026, 12, 31, 23, 59, tzinfo=UTC),
        policy_revision=1,
    )


def _chat_request(profile_id, **overrides) -> ModelRequest:
    """构造集成轨 chat 请求（主体/用途齐全）。

    参数: profile_id: 画像 ID。overrides: 覆盖字段。
    """
    base = dict(
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        profile_id=profile_id,
        agent_ref=AGENT,
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "集成诊断"}]},
        data_level=DataLevel.D2_INTERNAL,
        purpose="qa",
    )
    base.update(overrides)
    return ModelRequest(**base)


def test_real_http_chat_roundtrip_settles() -> None:
    """INTEGRATION：真实 HTTP 非流式 chat 往返 + 实际用量结算。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    _GatewayHandler.mode = "json"
    _GatewayHandler.calls = 0
    server, thread, url = _start_server(_GatewayHandler)
    try:
        gateway, budget, _, profile = _rich_stack(url, [_grant()])
        response = gateway.invoke(_chat_request(profile.profile_id))
        assert response.content == "本地答复"
        assert response.input_tokens == 12 and response.output_tokens == 8
        assert response.cost is not None
        states = [str(item.status.value) for item in budget._reservations.values()]
        assert states == ["settled"]
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_real_http_sse_stream_settles() -> None:
    """INTEGRATION：真实 HTTP SSE 流式往返（逐块 flush + [DONE]）→ done + 结算。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    _GatewayHandler.mode = "sse"
    _GatewayHandler.calls = 0
    server, thread, url = _start_server(_GatewayHandler)
    try:
        gateway, budget, _, profile = _rich_stack(url, [_grant()])
        stream = gateway.stream(_chat_request(profile.profile_id))
        events = list(stream)
        assert events[-1].event == "done"
        assert stream.content == "流式答复"
        assert stream.usage_status == "settled"
        states = [str(item.status.value) for item in budget._reservations.values()]
        assert states == ["settled"]
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_real_http_429_retry_after_success() -> None:
    """INTEGRATION：真实 HTTP 429 + Retry-After 后重试成功（真实网络栈）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    _GatewayHandler.mode = "ratelimit"
    _GatewayHandler.calls = 0
    server, thread, url = _start_server(_GatewayHandler)
    try:
        gateway, _, _, profile = _rich_stack(url, [_grant()])
        response = gateway.invoke(_chat_request(profile.profile_id))
        assert response.content == "本地答复"
        assert _GatewayHandler.calls == 2
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_real_http_stream_disconnect_partial_pending() -> None:
    """INTEGRATION：真实 HTTP 流中断（连接提前关闭）→ partial + PENDING 对账。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    _GatewayHandler.mode = "disconnect"
    _GatewayHandler.calls = 0
    server, thread, url = _start_server(_GatewayHandler)
    try:
        gateway, budget, _, profile = _rich_stack(url, [_grant()])
        stream = gateway.stream(_chat_request(profile.profile_id))
        events = list(stream)
        assert events[0].event == "token.delta"
        assert events[-1].event == "partial"
        assert stream.partial is True
        assert stream.usage_status == "pending"
        states = [str(item.status.value) for item in budget._reservations.values()]
        assert states == ["pending"]
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_real_http_egress_denied_zero_connections() -> None:
    """INTEGRATION：真实栈上无授权 → EGRESS_DENIED（服务端零连接）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    _GatewayHandler.mode = "json"
    _GatewayHandler.calls = 0
    server, thread, url = _start_server(_GatewayHandler)
    try:
        gateway, _, _, profile = _rich_stack(url, [])
        with pytest.raises(DomainError) as exc:
            gateway.invoke(_chat_request(profile.profile_id))
        assert exc.value.code == ErrorCode.EGRESS_DENIED
        assert _GatewayHandler.calls == 0
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_real_http_strict_guard_denies_unapproved_endpoint() -> None:
    """INTEGRATION（F3 整改）：严格守卫下未批准端点（回环明文）拨号前拒绝零连接。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    _GatewayHandler.mode = "json"
    _GatewayHandler.calls = 0
    server, thread, url = _start_server(_GatewayHandler)
    try:
        gateway, _, _, profile = _rich_stack(url, [_grant()], strict_adapter_guard=True)
        with pytest.raises(DomainError) as exc:
            gateway.invoke(_chat_request(profile.profile_id))
        assert exc.value.code == ErrorCode.EGRESS_DENIED
        assert _GatewayHandler.calls == 0
    finally:
        server.shutdown()
        thread.join(timeout=5)
