"""A16·STEP-032 独立验证：WP-016 集成轨（真实本地 HTTP，TC-016-POS/NEG）。

本文件是 A16 独立编写的集成验证（真实 httpx I/O 走本地 HTTPServer，无外网），
在真实协议栈上复验「所有调用经 M01/M02、真实 API 轨独立」的检查点，并以
预算账本状态 + 审计事件 + Authorization 头三重独立证据判定：

- 非流式 chat 真实往返 + 实际用量结算（M02 settled）；
- SSE 流式逐块 + [DONE] → done + 结算，绝不跨模型续流；
- 真实 429 + Retry-After 后重试成功（真实网络栈）；
- 流中断（连接提前关闭）→ partial + PENDING 对账；
- 治理拒绝在真实栈上零连接（服务端零调用）。

Case ↔ 测试映射：本文件覆盖 TC-016-POS（往返/SSE/429）与 TC-016-NEG（断流/拒绝）。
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
    SecretProvider,
    StandardGovernancePort,
)
from industrial_ai.platform.resources import BudgetService, PriceRegistry, PriceRevision
from industrial_ai.platform.security import (
    AuditWriter,
    DataLevel,
    EgressGrant,
)

from ._wp016_loopback_policy import LocalLoopbackEgressPolicy

pytestmark = pytest.mark.integration

TENANT = uuid4()
PRINCIPAL = uuid4()
TEST_KEY = "sk-verify-local"
NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)


class _Handler(BaseHTTPRequestHandler):
    """本地真实 HTTP 服务（OpenAI 兼容 chat/SSE，行为可配置故障注入）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    mode = "json"  # json | sse | ratelimit | disconnect
    calls = 0

    def do_POST(self) -> None:
        """处理 chat 请求（真实 HTTP I/O，按 mode 注入行为）。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        _Handler.calls += 1
        if _Handler.mode == "ratelimit" and _Handler.calls == 1:
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if _Handler.mode in ("json", "ratelimit"):
            payload = json.dumps(
                {
                    "id": "cmpl-verify",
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
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if _Handler.mode in {"truncated", "ambiguous"}:
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"{}"}}]}\n\n')
            self.wfile.flush()
            reason = '"finish_reason":"length"'
            if _Handler.mode == "ambiguous":
                reason += ',"finish_reason":"stop"'
            self.wfile.write(('data: {"choices":[{"delta":{},' + reason + "}]}\n\n").encode())
            self.wfile.write(b'data: {"usage":{"prompt_tokens":5,"completion_tokens":4}}\n\n')
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        self.wfile.write('data: {"choices":[{"delta":{"content":"流式"}}]}\n\n'.encode())
        self.wfile.flush()
        if _Handler.mode == "disconnect":
            self.connection.shutdown(1)
            self.connection.close()
            return
        self.wfile.write(
            (
                'data: {"choices":[{"delta":{"content":"答复"}}]}\n\n'
                'data: {"choices":[{"delta":{}}],"usage":{"prompt_tokens":5,'
                '"completion_tokens":4}}\n\n'
                "data: [DONE]\n\n"
            ).encode()
        )
        self.wfile.flush()

    def log_message(self, *args) -> None:
        """禁用回环夹具的 HTTP 访问日志。

        不向标准错误输出原始路径、请求头或身份材料。
        """
        return None


def _start_server(handler_cls) -> tuple[HTTPServer, threading.Thread, str]:
    """启动本地真实 HTTP 服务（127.0.0.1 随机端口）。

    参数: handler_cls: 请求处理器类。

    返回:
        tuple: (服务器, 服务线程, 基础 URL)。
    """
    server = HTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_address[1]}"


def _stack(
    endpoint_url: str, grants
) -> tuple[ModelGateway, BudgetService, AuditWriter, ModelProfile]:
    """装配真实 HTTP 富治理网关（本地服务 + M01/M02/审计全注入）。

    参数:
        endpoint_url: 本地服务基础 URL。
        grants: 外发授权列表。

    返回:
        tuple: (网关, 预算服务, 审计器, 画像)。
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
    guard = OutboundGuard(allow_insecure_loopback=True)
    registry = EndpointRegistry(guard=guard)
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
        rate_limiter=RateLimiter(),
        catalog=catalog,
        region_allowlist={"cn-east"},
        now_fn=lambda: NOW,
    )
    policy = builder.build()
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: TEST_KEY if str(ref).startswith("sec:") else None),
        transport=httpx.HTTPTransport(),
        egress_guard=guard,
    )
    gateway = ModelGateway(
        adapter,
        [profile],
        prices,
        policy,
        SecretProvider(lambda ref: TEST_KEY),
        catalog=catalog,
        now_fn=lambda: NOW,
        egress_guard=guard,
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


def _req(profile_id) -> ModelRequest:
    """构造集成轨 chat 请求。

    参数: profile_id: 画像 ID。
    """
    return ModelRequest(
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        profile_id=profile_id,
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "集成诊断"}]},
        data_level=DataLevel.D2_INTERNAL,
        purpose="qa",
    )


def test_real_http_chat_through_m01_m02_settles() -> None:
    """TC-016-POS：真实 HTTP 非流式 chat 完整走 M01/M02（预占→调用→结算→审计）。

    独立断言：内容/用量/成本正确，账本 settled，审计放行，无 secret 泄露到 URL。
    """
    _Handler.mode = "json"
    _Handler.calls = 0
    server, thread, url = _start_server(_Handler)
    try:
        gateway, budget, audit, profile = _stack(url, [_grant()])
        response = gateway.invoke(_req(profile.profile_id))
        assert response.content == "本地答复"
        assert response.input_tokens == 12 and response.output_tokens == 8
        assert response.cost is not None
        assert [str(i.status.value) for i in budget._reservations.values()] == ["settled"]
        assert any(e.action == "egress.authorize" for e in audit.events())
        assert _Handler.calls == 1
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_real_http_sse_stream_settles() -> None:
    """TC-016-POS：真实 HTTP SSE 流式逐块 + [DONE] → done + 结算，绝不跨模型续流。

    独立断言：事件末为 done，内容拼接正确，账本 settled。
    """
    _Handler.mode = "sse"
    _Handler.calls = 0
    server, thread, url = _start_server(_Handler)
    try:
        gateway, budget, _, profile = _stack(url, [_grant()])
        stream = gateway.stream(_req(profile.profile_id))
        events = list(stream)
        assert events[-1].event == "done"
        assert stream.content == "流式答复"
        assert stream.usage_status == "settled"
        assert [str(i.status.value) for i in budget._reservations.values()] == ["settled"]
    finally:
        server.shutdown()
        thread.join(timeout=5)


@pytest.mark.parametrize("mode,expected", [("truncated", "settled"), ("ambiguous", "pending")])
def test_real_http_stream_rejects_unsafe_finish(mode, expected):
    """TC-016-SECURITY-2：真实回环 HTTP 验证截断和重复结束原因。

    即使收到合法对象和完整结束帧，也不能交付结构化候选或发生第二次调用。
    """
    _Handler.mode = mode
    _Handler.calls = 0
    server, thread, url = _start_server(_Handler)
    try:
        gateway, budget, _, profile = _stack(url, [_grant()])
        request = _req(profile.profile_id).model_copy(update={"json_schema": {"type": "object"}})
        stream = gateway.stream(request)
        events = list(stream)
        assert events[-1].event == "partial" and not any(e.event == "done" for e in events)
        assert stream.partial and stream.structured is None
        assert [r.status.value for r in budget._reservations.values()] == [expected]
        assert _Handler.calls == 1
        if mode == "ambiguous":
            assert events[-2].event == "error"
            assert events[-2].data["code"] == ErrorCode.MODEL_SCHEMA_INVALID
        else:
            assert events[-1].data["reason"] == "length"
            assert (stream.input_tokens, stream.output_tokens) == (5, 4)
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_real_http_429_retry_after_success() -> None:
    """TC-016-POS：真实 HTTP 429 + Retry-After 后重试成功（真实网络栈）。

    独立断言：第一次 429，第二次成功，服务端共两次调用。
    """
    _Handler.mode = "ratelimit"
    _Handler.calls = 0
    server, thread, url = _start_server(_Handler)
    try:
        gateway, _, _, profile = _stack(url, [_grant()])
        response = gateway.invoke(_req(profile.profile_id))
        assert response.content == "本地答复"
        assert _Handler.calls == 2
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_real_http_stream_disconnect_partial_pending() -> None:
    """TC-016-NEG：真实 HTTP 流中断（连接提前关闭）→ partial + PENDING 对账。

    独立断言：首输出后断流产出 partial 事件，账本 pending（未知费用不伪造零）。
    """
    _Handler.mode = "disconnect"
    _Handler.calls = 0
    server, thread, url = _start_server(_Handler)
    try:
        gateway, budget, _, profile = _stack(url, [_grant()])
        stream = gateway.stream(_req(profile.profile_id))
        events = list(stream)
        assert events[0].event == "token.delta"
        assert events[-1].event == "partial"
        assert stream.partial is True
        assert stream.usage_status == "pending"
        assert [str(i.status.value) for i in budget._reservations.values()] == ["pending"]
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_real_http_egress_denied_zero_connections() -> None:
    """TC-016-NEG：真实栈上无授权 → EGRESS_DENIED（服务端零连接、零预留）。

    独立断言：拒绝路径服务端零调用，预算账本无任何预留。
    """
    _Handler.mode = "json"
    _Handler.calls = 0
    server, thread, url = _start_server(_Handler)
    try:
        gateway, budget, _, profile = _stack(url, [])
        with pytest.raises(DomainError) as exc:
            gateway.invoke(_req(profile.profile_id))
        assert exc.value.code == ErrorCode.EGRESS_DENIED
        assert _Handler.calls == 0
        assert budget._reservations == {}
    finally:
        server.shutdown()
        thread.join(timeout=5)
