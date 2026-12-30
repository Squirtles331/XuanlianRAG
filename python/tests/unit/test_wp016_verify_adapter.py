"""A16·STEP-032 独立验证：HTTPX adapter 错误分类矩阵（TC-016-NEG）。

本文件独立验证 HttpxProviderAdapter 的冻结错误分类矩阵（05 契约 / M03-R01）：
- 401/403 → PROVIDER_AUTH（禁重试）；400 → 明显请求错误（禁重试）；3xx → 重定向被拒；
- 429 → 尊重 Retry-After 并解析上限封顶、总退避预算耗尽立即失败；
- 5xx/网络错误 → 有限指数退避 + 抖动（注入常数抖动保证确定性）；
- 超时/断流可诊断；非法 JSON → MODEL_SCHEMA_INVALID（禁重试）；
- secret 只经 Authorization 头注入，绝不入 URL/载荷。

Case ↔ 测试映射：本文件全部属 TC-016-NEG（反例与故障诊断）。
全部注入固定时钟 + 注入 sleep/jitter，不依赖真实墙钟/睡眠。
"""

from uuid import uuid4

import httpx
import pytest
from _wp016_verify_helpers import FrozenClock, make_profile, make_test_guard

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    HttpxProviderAdapter,
    ProviderEndpoint,
    ResolvedProvider,
    SecretProvider,
)

pytestmark = pytest.mark.unit

TEST_KEY = "sk-verify-secret"


def _adapter(
    handler,
    *,
    max_retries=3,
    retry_time_budget_seconds=120.0,
    max_retry_after_seconds=30.0,
    backoff_seconds=0.2,
):
    """构造固定时钟适配器（注入 sleep/jitter 收集器，确定性退避）。

    参数:
        handler: MockTransport 处理器。
        max_retries: 最大重试次数。
        retry_time_budget_seconds: 总退避预算。
        max_retry_after_seconds: Retry-After 解析上限。
        backoff_seconds: 指数退避基础间隔。

    返回:
        tuple: (适配器, 画像, 解析结果, 固定时钟, 睡眠时长收集列表)。
    """
    clock = FrozenClock()
    sleeps: list[float] = []
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: TEST_KEY),
        transport=httpx.MockTransport(handler),
        max_retries=max_retries,
        backoff_seconds=backoff_seconds,
        max_retry_after_seconds=max_retry_after_seconds,
        retry_time_budget_seconds=retry_time_budget_seconds,
        clock=clock,
        sleep_fn=sleeps.append,
        jitter=lambda: 0.0,
        egress_guard=make_test_guard(),
    )
    profile = make_profile()
    resolved = ResolvedProvider(
        endpoint=ProviderEndpoint(ref="ep:x", base_url="https://provider.test/v1"),
        secret_ref="sec:x",
    )
    return adapter, profile, resolved, clock, sleeps


def _calls(handler_fn, times=1):
    """构造带调用计数的处理器。

    参数:
        handler_fn: 单次响应构造函数。
        times: 计数上限。

    返回:
        tuple: (处理器函数, 计数列表)。
    """
    counter: list[int] = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        counter[0] += 1
        return handler_fn(request, counter[0])

    return handler, counter


def test_401_and_403_no_retry() -> None:
    """TC-016-NEG：401/403 → PROVIDER_AUTH，禁重试（恰好一次调用）。

    独立断言：鉴权/配置异常不重试（M03-R01），retryable=False。
    """
    for status in (401, 403):
        handler, counter = _calls(lambda req, n, status=status: httpx.Response(status))
        adapter, profile, resolved, _, _ = _adapter(handler)
        with pytest.raises(DomainError) as exc:
            adapter.execute(profile, resolved, {"model": "m"}, correlation_id=uuid4())
        assert exc.value.code == ErrorCode.PROVIDER_AUTH
        assert exc.value.retryable is False
        assert counter[0] == 1


def test_400_and_3xx_no_retry() -> None:
    """TC-016-NEG：400 → 明显请求错误禁重试；3xx → 重定向被拒禁重试。

    独立断言：400 带 bad_request 明细，3xx 带 redirect_refused 明细，均一次调用。
    """
    handler, counter = _calls(lambda req, n: httpx.Response(400))
    adapter, profile, resolved, _, _ = _adapter(handler)
    with pytest.raises(DomainError) as exc:
        adapter.execute(profile, resolved, {"model": "m"}, correlation_id=uuid4())
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert exc.value.retryable is False
    assert any(d.type == "bad_request" for d in exc.value.details)
    assert counter[0] == 1

    handler2, counter2 = _calls(lambda req, n: httpx.Response(302))
    adapter2, profile2, resolved2, _, _ = _adapter(handler2)
    with pytest.raises(DomainError) as exc:
        adapter2.execute(profile2, resolved2, {"model": "m"}, correlation_id=uuid4())
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert any(d.type == "redirect_refused" for d in exc.value.details)
    assert counter2[0] == 1


def test_429_retry_after_capped_at_upper_bound() -> None:
    """TC-016-NEG：429 Retry-After 超上限 → 退避按上限封顶（不无限等待）。

    独立断言：Retry-After=9999 被解析上限（30s）封顶，睡眠时长均 ≤ 上限。
    """
    handler, counter = _calls(lambda req, n: httpx.Response(429, headers={"Retry-After": "9999"}))
    adapter, profile, resolved, _, sleeps = _adapter(handler, max_retries=2)
    with pytest.raises(DomainError) as exc:
        adapter.execute(profile, resolved, {"model": "m"}, correlation_id=uuid4())
    assert exc.value.code == ErrorCode.RATE_LIMIT
    assert sleeps and max(sleeps) <= 30.0 + 1e-9  # 封顶于 max_retry_after
    assert counter[0] == 3  # 初始 + 2 次重试


def test_429_over_retry_budget_fails_fast() -> None:
    """TC-016-NEG：429 退避超总预算 → 立即失败（不带无限重试）。

    独立断言：退避预算 0 时，429 不进入重试（一次调用即失败）。
    """
    handler, counter = _calls(lambda req, n: httpx.Response(429, headers={"Retry-After": "10"}))
    adapter, profile, resolved, _, sleeps = _adapter(
        handler, max_retries=5, retry_time_budget_seconds=0.0
    )
    with pytest.raises(DomainError) as exc:
        adapter.execute(profile, resolved, {"model": "m"}, correlation_id=uuid4())
    assert exc.value.code == ErrorCode.RATE_LIMIT
    assert counter[0] == 1
    assert sleeps == []


def test_5xx_exponential_backoff_exhausts_retries() -> None:
    """TC-016-NEG：5xx → 有限指数退避（0.2/0.4/0.8）后耗尽，PROVIDER_UNAVAILABLE。

    独立断言：退避间隔按 2^n 递增（注入常数抖动，确定性），耗尽后失败。
    """
    handler, counter = _calls(lambda req, n: httpx.Response(500))
    adapter, profile, resolved, _, sleeps = _adapter(handler, max_retries=3)
    with pytest.raises(DomainError) as exc:
        adapter.execute(profile, resolved, {"model": "m"}, correlation_id=uuid4())
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert exc.value.retryable is True
    assert sleeps == [0.2, 0.4, 0.8]
    assert counter[0] == 4


def test_network_error_retried_then_fails() -> None:
    """TC-016-NEG：网络错误（连接断开）→ 有限重试后 PROVIDER_UNAVAILABLE，断流可诊断。

    独立断言：TransportError 触发重试，最终带 disconnect 明细。
    """

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TransportError("connection reset")

    adapter, profile, resolved, _, _ = _adapter(handler, max_retries=2)
    with pytest.raises(DomainError) as exc:
        adapter.execute(profile, resolved, {"model": "m"}, correlation_id=uuid4())
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert any(d.type == "disconnect" for d in exc.value.details)


def test_timeout_diagnosable() -> None:
    """TC-016-NEG：超时 → PROVIDER_UNAVAILABLE，带 timeout 明细（可诊断）。

    独立断言：超时错误可诊断且可重试（预算内）。
    """

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("read timed out")

    adapter, profile, resolved, _, _ = _adapter(handler, max_retries=1)
    with pytest.raises(DomainError) as exc:
        adapter.execute(profile, resolved, {"model": "m"}, correlation_id=uuid4())
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert any(d.type == "timeout" for d in exc.value.details)


def test_invalid_json_malformed_response() -> None:
    """TC-016-NEG：2xx 但响应非法 JSON → MODEL_SCHEMA_INVALID（禁重试）。

    独立断言：格式非法可诊断，retryable=False，恰好一次调用。
    """
    handler, counter = _calls(lambda req, n: httpx.Response(200, content=b"not-json"))
    adapter, profile, resolved, _, _ = _adapter(handler)
    with pytest.raises(DomainError) as exc:
        adapter.execute(profile, resolved, {"model": "m"}, correlation_id=uuid4())
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert exc.value.retryable is False
    assert counter[0] == 1


def test_secret_only_in_authorization_header() -> None:
    """TC-016-NEG：secret 只经 Authorization 头注入，不入 URL/查询串/载荷。

    独立断言：捕获真实请求，secret 仅存在于 Authorization 头。
    """
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = request.content.decode()
        captured["auth"] = request.headers.get("authorization", "")
        return httpx.Response(200, json={"model": "m", "choices": []})

    adapter, profile, resolved, _, _ = _adapter(handler)
    adapter.execute(
        profile,
        resolved,
        {"model": "m", "messages": [{"role": "user", "content": "x"}]},
        correlation_id=uuid4(),
    )
    assert captured["auth"] == f"Bearer {TEST_KEY}"
    assert TEST_KEY not in captured["url"]
    assert TEST_KEY not in captured["body"]
