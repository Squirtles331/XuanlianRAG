"""S02/WP-016 HTTPX 适配器测试（TC-016-NEG：401/429/5xx/断流/超时/格式失败）。

覆盖适配器错误分类矩阵与重试语义（M03-R01/R02、05 契约）：
- 401/403 禁重试；400/3xx 禁重试；非法 JSON/非法 SSE 禁重试；
- 429 尊重 Retry-After（数值上限封顶、超预算立即失败）；
- 5xx/网络错误有限指数退避 + 抖动（固定时钟/记录睡眠，不依赖墙钟）；
- 超时/断流可诊断；取消 → EFFECT_UNKNOWN（费用未知对账）；
- 流式 SSE 逐行解析（data:/[DONE]/注释），断流/超时 StreamInterrupted。
传输边界：httpx.MockTransport（真实 httpx 协议栈，无外部网络）。
"""

from uuid import uuid4

import httpx
import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    GatewayError,
    HttpxProviderAdapter,
    ModelKind,
    ModelProfile,
    OutboundGuard,
    ProviderEndpoint,
    ResolvedProvider,
    SecretProvider,
    StreamInterrupted,
)

pytestmark = pytest.mark.unit

PROFILE = ModelProfile(
    profile_id=uuid4(),
    kind=ModelKind.CHAT,
    provider="openai",
    model="gpt-x",
    api_endpoint="https://llm.test/v1",
    price_revision=1,
)
RESOLVED = ResolvedProvider(
    endpoint=ProviderEndpoint(ref="inline:openai", base_url="https://llm.test/v1"),
    secret_ref="openai",
)
PAYLOAD = {"model": "gpt-x", "messages": [{"role": "user", "content": "hi"}]}


def _test_guard() -> OutboundGuard:
    """构造离线测试用出站守卫（llm.test 固定解析为公网地址）。

    返回:
        OutboundGuard: 注入 stub resolver 的守卫。
    """
    return OutboundGuard(resolver=lambda host: ["93.184.216.34"] if host == "llm.test" else [])


class _Clock:
    """固定单调时钟（测试可推进，不依赖真实墙钟）。"""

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


def _adapter(handler, **kwargs):
    """构造适配器（固定时钟 + 睡眠记录 + 零抖动，保持确定性）。

    参数: handler: MockTransport 处理器。kwargs: 覆盖默认重试参数。
    """
    sleeps: list[float] = []
    clock = _Clock()
    transport = httpx.MockTransport(handler)
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: "sk-test" if ref == "openai" else None),
        transport=transport,
        clock=clock,
        sleep_fn=sleeps.append,
        jitter=lambda: 0.0,
        egress_guard=_test_guard(),
        **kwargs,
    )
    return adapter, clock, sleeps


def test_401_no_retry_and_classified() -> None:
    """NEG：401 → PROVIDER_AUTH（禁重试，仅一次请求）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(401, json={"error": "bad key"})

    adapter, _, _ = _adapter(handler)
    with pytest.raises(GatewayError) as exc:
        adapter.execute(PROFILE, RESOLVED, PAYLOAD)
    assert exc.value.code == ErrorCode.PROVIDER_AUTH
    assert exc.value.retryable is False
    assert calls["n"] == 1


def test_403_no_retry() -> None:
    """NEG：403 → PROVIDER_AUTH（禁重试，仅一次请求）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(403, json={"error": "forbidden"})

    adapter, _, _ = _adapter(handler)
    with pytest.raises(GatewayError) as exc:
        adapter.execute(PROFILE, RESOLVED, PAYLOAD)
    assert exc.value.code == ErrorCode.PROVIDER_AUTH
    assert calls["n"] == 1


def test_429_respects_retry_after_seconds() -> None:
    """POS：429 尊重 Retry-After 秒数（睡眠时长精确记录）后重试成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "5"}, json={})
        return httpx.Response(
            200,
            json={
                "model": "gpt-x",
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {},
            },
        )

    adapter, _, sleeps = _adapter(handler)
    result = adapter.execute(PROFILE, RESOLVED, PAYLOAD)
    assert result["choices"][0]["message"]["content"] == "ok"
    assert calls["n"] == 2
    assert sleeps == [5.0]


def test_429_retry_after_capped_at_upper_bound() -> None:
    """NEG：Retry-After 超过上限 → 按上限封顶退避（不无限等待）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "3600"}, json={})
        return httpx.Response(200, json={"model": "gpt-x", "choices": [], "usage": {}})

    adapter, _, sleeps = _adapter(handler, max_retry_after_seconds=30.0)
    adapter.execute(PROFILE, RESOLVED, PAYLOAD)
    assert sleeps == [30.0]


def test_429_over_retry_budget_fails_fast() -> None:
    """NEG：429 退避超出总预算 → 立即 RATE_LIMIT 失败（不带无限重试）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def handler(request):
        return httpx.Response(429, headers={"Retry-After": "25"}, json={})

    adapter, _, sleeps = _adapter(handler, retry_time_budget_seconds=10.0)
    with pytest.raises(GatewayError) as exc:
        adapter.execute(PROFILE, RESOLVED, PAYLOAD)
    assert exc.value.code == ErrorCode.RATE_LIMIT
    assert sleeps == []  # 预算不足 → 未睡眠直接失败


def test_5xx_exponential_backoff_with_jitter() -> None:
    """NEG：5xx 指数退避（0.2/0.4/0.8 基址递增）后耗尽抛出 PROVIDER_UNAVAILABLE。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def handler(request):
        return httpx.Response(500, json={"error": "boom"})

    adapter, _, sleeps = _adapter(handler, max_retries=3, backoff_seconds=0.2)
    with pytest.raises(GatewayError) as exc:
        adapter.execute(PROFILE, RESOLVED, PAYLOAD)
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert sleeps == [0.2, 0.4, 0.8]


def test_network_error_retry_then_success() -> None:
    """POS：连接错误（瞬时网络）预算内重试后成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("connection refused")
        return httpx.Response(
            200,
            json={
                "model": "gpt-x",
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {},
            },
        )

    adapter, _, sleeps = _adapter(handler, backoff_seconds=0.2)
    result = adapter.execute(PROFILE, RESOLVED, PAYLOAD)
    assert result["choices"][0]["message"]["content"] == "ok"
    assert len(sleeps) == 1


def test_timeout_classified_as_unavailable() -> None:
    """NEG：请求超时 → PROVIDER_UNAVAILABLE（details.type=timeout，可诊断）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def handler(request):
        raise httpx.ReadTimeout("timeout")

    adapter, _, _ = _adapter(handler, max_retries=0)
    with pytest.raises(GatewayError) as exc:
        adapter.execute(PROFILE, RESOLVED, PAYLOAD)
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert exc.value.retryable is True
    assert any(d.type == "timeout" for d in exc.value.details)


def test_invalid_json_response_no_retry() -> None:
    """NEG：响应非合法 JSON → MODEL_SCHEMA_INVALID（禁重试，可诊断）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, content=b"not-json{{{")

    adapter, _, _ = _adapter(handler)
    with pytest.raises(GatewayError) as exc:
        adapter.execute(PROFILE, RESOLVED, PAYLOAD)
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert exc.value.retryable is False
    assert calls["n"] == 1


def test_400_bad_request_no_retry() -> None:
    """NEG：400 明显请求错误 → PROVIDER_UNAVAILABLE（details=bad_request，禁重试）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(400, json={"error": "schema unsupported"})

    adapter, _, _ = _adapter(handler)
    with pytest.raises(GatewayError) as exc:
        adapter.execute(PROFILE, RESOLVED, PAYLOAD)
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert exc.value.retryable is False
    assert calls["n"] == 1


def test_redirect_refused_no_retry() -> None:
    """NEG：3xx 重定向被拒（follow_redirects=False）→ 禁重试可诊断。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def handler(request):
        return httpx.Response(302, headers={"Location": "https://evil.test/x"})

    adapter, _, _ = _adapter(handler)
    with pytest.raises(GatewayError) as exc:
        adapter.execute(PROFILE, RESOLVED, PAYLOAD)
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert exc.value.retryable is False
    assert any(d.type == "redirect_refused" for d in exc.value.details)


def test_cancel_probe_effect_unknown() -> None:
    """NEG：取消探针触发 → EFFECT_UNKNOWN（费用未知，进入对账）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json={})

    adapter, _, _ = _adapter(handler)
    with pytest.raises(GatewayError) as exc:
        adapter.execute(PROFILE, RESOLVED, PAYLOAD, should_cancel=lambda: True)
    assert exc.value.code == ErrorCode.EFFECT_UNKNOWN
    assert exc.value.retryable is False
    assert calls["n"] == 0


def test_missing_secret_fail_closed_no_request() -> None:
    """NEG：secret 缺失 → PROVIDER_AUTH（不发 HTTP 请求）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json={})

    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: None), transport=httpx.MockTransport(handler)
    )
    with pytest.raises(GatewayError) as exc:
        adapter.execute(PROFILE, RESOLVED, PAYLOAD)
    assert exc.value.code == ErrorCode.PROVIDER_AUTH
    assert calls["n"] == 0


def _sse_body(lines: list[str]) -> bytes:
    """拼接 SSE 响应体（空行分隔）。

    参数: lines: SSE 行列表。返回: bytes: 响应体。
    """
    return ("\n".join(lines) + "\n\n").encode()


class _ChunkStream(httpx.SyncByteStream):
    """惰性字节流：按需迭代分块（MockTransport 流式响应需要真实字节流接口）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, chunks) -> None:
        """绑定分块迭代器（迭代中抛异常即模拟断流/超时）。

        参数: chunks: 可迭代的分块生成器。
        """
        self._chunks = iter(chunks)

    def __iter__(self):
        """迭代分块（异常原样上抛供适配器分类）。

        返回: Iterator[bytes]: 分块迭代器。
        """
        return self._chunks


def test_stream_sse_parse_delta_and_done() -> None:
    """POS：流式 SSE 逐行解析（data 块/[DONE]/注释行被忽略）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def handler(request):
        body = _sse_body(
            [
                ": keep-alive",
                'data: {"choices":[{"delta":{"content":"你"}}]}',
                'data: {"choices":[{"delta":{"content":"好"}}]}',
                'data: {"choices":[{"delta":{}}],"usage":'
                '{"prompt_tokens":3,"completion_tokens":2}}',
                "data: [DONE]",
            ]
        )
        return httpx.Response(200, content=body)

    adapter, _, _ = _adapter(handler)
    events = list(adapter.stream(PROFILE, RESOLVED, PAYLOAD))
    assert [e["event"] for e in events] == ["delta", "delta", "delta", "done"]


def test_stream_malformed_sse_data_diagnosed() -> None:
    """NEG：SSE data 载荷非 JSON → MODEL_SCHEMA_INVALID（禁重试）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def handler(request):
        return httpx.Response(200, content=_sse_body(["data: not-json{{"]))

    adapter, _, _ = _adapter(handler)
    with pytest.raises(GatewayError) as exc:
        list(adapter.stream(PROFILE, RESOLVED, PAYLOAD))
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_stream_disconnect_mid_stream_interrupted() -> None:
    """NEG：流中断（连接断开）→ StreamInterrupted(reason=disconnect)。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def chunks():
        """分段迭代：先给一个数据块，再抛连接错误（模拟断流）。

        返回: Iterator[bytes]: 分段内容。
        """
        yield b'data: {"choices":[{"delta":{"content":"a"}}]}\n\n'
        raise httpx.ConnectError("peer closed")

    def handler(request):
        return httpx.Response(200, stream=_ChunkStream(chunks()))

    adapter, _, _ = _adapter(handler)
    with pytest.raises(StreamInterrupted) as exc:
        for _event in adapter.stream(PROFILE, RESOLVED, PAYLOAD):
            pass
    assert exc.value.reason == "disconnect"


def test_stream_timeout_mid_stream_interrupted() -> None:
    """NEG：流中读超时 → StreamInterrupted(reason=timeout)。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def chunks():
        """分段迭代：先给一个数据块，再抛读超时（模拟流超时）。

        返回: Iterator[bytes]: 分段内容。
        """
        yield b'data: {"choices":[{"delta":{"content":"a"}}]}\n\n'
        raise httpx.ReadTimeout("read timeout")

    def handler(request):
        return httpx.Response(200, stream=_ChunkStream(chunks()))

    adapter, _, _ = _adapter(handler)
    with pytest.raises(StreamInterrupted) as exc:
        for _event in adapter.stream(PROFILE, RESOLVED, PAYLOAD):
            pass
    assert exc.value.reason == "timeout"


def test_stream_status_error_before_output_raises() -> None:
    """NEG：流式首响应 429 → RATE_LIMIT 上抛（首输出前，由网关决定重试）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def handler(request):
        return httpx.Response(429, headers={"Retry-After": "1"}, json={})

    adapter, _, _ = _adapter(handler)
    with pytest.raises(GatewayError) as exc:
        list(adapter.stream(PROFILE, RESOLVED, PAYLOAD))
    assert exc.value.code == ErrorCode.RATE_LIMIT


def test_stream_429_carries_retry_after_detail() -> None:
    """POS（F7 整改）：流式 429 解析 Retry-After 并经 details 携带退避秒数。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def handler(request):
        return httpx.Response(429, headers={"Retry-After": "5"}, json={})

    adapter, _, _ = _adapter(handler)
    with pytest.raises(GatewayError) as exc:
        list(adapter.stream(PROFILE, RESOLVED, PAYLOAD))
    retry_after = [d for d in exc.value.details if d.type == "retry_after"]
    assert retry_after and retry_after[0].message == "5.000"


def test_stream_429_without_header_no_retry_after_detail() -> None:
    """NEG（F7 整改）：429 无 Retry-After 头部 → 不带 retry_after 明细（网关走指数退避）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def handler(request):
        return httpx.Response(429, json={})

    adapter, _, _ = _adapter(handler)
    with pytest.raises(GatewayError) as exc:
        list(adapter.stream(PROFILE, RESOLVED, PAYLOAD))
    assert not any(d.type == "retry_after" for d in exc.value.details)


def test_on_attempt_callback_fires_for_intermediate_retries() -> None:
    """POS（F6 整改）：适配器中间尝试（5xx）经 on_attempt 回调上报对账。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}
    attempts: list[tuple[int, str]] = []

    def handler(request):
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json={"model": "gpt-x", "choices": [], "usage": {}})

    adapter, _, _ = _adapter(handler)
    adapter.execute(
        PROFILE,
        RESOLVED,
        PAYLOAD,
        on_attempt=lambda attempt_no, outcome: attempts.append((attempt_no, outcome)),
    )
    assert attempts == [(1, "server_error"), (2, "server_error")]


def test_adapter_guard_denies_unapproved_endpoint_before_dial() -> None:
    """NEG（F3 整改）：严格守卫下未批准端点（私网 IP）在拨号前拒绝，零传输。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json={})

    strict = OutboundGuard()
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: "sk-test"),
        transport=httpx.MockTransport(handler),
        egress_guard=strict,
    )
    private = ResolvedProvider(
        endpoint=ProviderEndpoint(ref="bad", base_url="https://10.0.0.8/v1"),
        secret_ref="openai",
    )
    with pytest.raises(DomainError) as exc:
        adapter.execute(PROFILE, private, PAYLOAD)
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert calls["n"] == 0
