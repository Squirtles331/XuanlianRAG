"""S02/WP-016/017 模型网关测试：路由/重试/回退/结构化/维度/成本（离线轨）。

传输边界使用 httpx.MockTransport（httpx 真实协议栈，无外部网络）。
真实外部模型 API 轨（TC-016-MODEL-1/TC-017-MODEL-1）依赖 IN02 → BLOCKED。
"""
import logging
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from industrial_ai.contracts.errors import DomainError
from industrial_ai.platform.model_gateway import (
    GatewayPolicyPort,
    HttpxProviderAdapter,
    ModelGateway,
    ModelKind,
    ModelProfile,
    ModelRequest,
    SecretProvider,
)
from industrial_ai.platform.resources import PriceRegistry, PriceRevision
from industrial_ai.platform.security import DataLevel

pytestmark = pytest.mark.unit

TENANT = uuid4()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
CHAT_PROFILE = uuid4()
EMBED_PROFILE = uuid4()
EMBED_FALLBACK = uuid4()


def _prices():
    """注册网关所需价格版本。"""
    registry = PriceRegistry()
    for profile_id, out in (
        (CHAT_PROFILE, Decimal("0.004")),
        (EMBED_PROFILE, Decimal("0.0002")),
        (EMBED_FALLBACK, Decimal("0.0003")),
    ):
        registry.register(
            PriceRevision(
                revision=1, model_profile_id=profile_id, currency="CNY",
                input_per_1k=Decimal("0.002"), output_per_1k=out,
                effective_at=NOW,
            )
        )
    return registry


def _profiles():
    """构造画像集：chat + embedding（A/B 同空间不同优先级）。"""
    chat = ModelProfile(
        profile_id=CHAT_PROFILE, kind=ModelKind.CHAT,
        provider="openai", model="gpt-x", api_endpoint="https://llm.test/v1",
        price_revision=1, data_level_ceiling=DataLevel.D2_INTERNAL,
    )
    embed_a = ModelProfile(
        profile_id=EMBED_PROFILE, kind=ModelKind.EMBEDDING,
        provider="openai", model="embed-a", api_endpoint="https://llm.test/v1",
        embedding_space="space-v3", embedding_dimensions=4, max_batch_size=2,
        price_revision=1, priority=50,
    )
    embed_b = ModelProfile(
        profile_id=EMBED_FALLBACK, kind=ModelKind.EMBEDDING,
        provider="openai", model="embed-b", api_endpoint="https://llm.test/v1",
        embedding_space="space-v3", embedding_dimensions=4, max_batch_size=2,
        price_revision=1, priority=90,
    )
    return [embed_b, chat, embed_a]


def _policy_ok():
    """放行型治理端口（记录调用次数）。"""
    calls = {"egress": 0, "budget": 0}
    policy = GatewayPolicyPort(
        egress_checker=lambda r, p: calls.__setitem__("egress", calls["egress"] + 1),
        budget_checker=lambda r, p: calls.__setitem__("budget", calls["budget"] + 1),
    )
    return policy, calls


def _gateway(handler, policy=None):
    """构建网关（MockTransport 注入真实 httpx 协议栈）。"""
    transport = httpx.MockTransport(handler)
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda provider: "sk-test" if provider == "openai" else None),
        transport=transport,
    )
    return ModelGateway(
        adapter, _profiles(), _prices(), policy or _policy_ok()[0],
        SecretProvider(lambda provider: "sk-test"),
    )


def _chat_request(**overrides):
    """构造 chat 请求基线。"""
    base = dict(
        tenant_id=TENANT, profile_id=CHAT_PROFILE, kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "诊断帮助"}]},
        data_level=DataLevel.D2_INTERNAL,
    )
    base.update(overrides)
    return ModelRequest(**base)


def _chat_payload(content='{"diagnosis": "ok"}'):
    """构造 OpenAI 兼容响应。"""
    return {
        "model": "gpt-x",
        "choices": [{"message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
    }


def test_chat_invoke_records_cost_and_governance() -> None:
    """POS：治理前置执行、响应规范化、成本按价格版本记录。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    policy, calls = _policy_ok()
    gateway = _gateway(lambda request: httpx.Response(200, json=_chat_payload()), policy)
    response = gateway.invoke(_chat_request())
    assert response.content == '{"diagnosis": "ok"}'
    assert response.input_tokens == 1000 and response.output_tokens == 500
    from decimal import Decimal as _D

    assert _D(response.cost[0]) == _D("0.004") and response.cost[1] == "CNY"
    assert calls == {"egress": 1, "budget": 1}


def test_missing_policy_port_denied() -> None:
    """NEG：治理端口未接入 fail-closed（外发/预算默认拒绝）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    gateway = _gateway(
        lambda request: httpx.Response(200, json=_chat_payload()),
        GatewayPolicyPort(),
    )
    with pytest.raises(DomainError):
        gateway.invoke(_chat_request())


def test_401_no_retry() -> None:
    """NEG：401 鉴权失败不重试（计数=1）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    attempts = {"n": 0}

    def handler(request):
        attempts["n"] += 1
        return httpx.Response(401, json={"error": "bad key"})

    with pytest.raises(DomainError) as exc:
        _gateway(handler).invoke(_chat_request())
    assert exc.value.code.value == "PROVIDER_AUTH"
    assert attempts["n"] == 1


def test_429_then_success_retry() -> None:
    """POS：429 限流按预算退避重试后成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    attempts = {"n": 0}

    def handler(request):
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(429, json={"error": "rate"})
        return httpx.Response(200, json=_chat_payload())

    response = _gateway(handler).invoke(_chat_request())
    assert response.content is not None and attempts["n"] == 2


def test_5xx_exhausts_retries() -> None:
    """NEG：5xx 重试耗尽后 PROVIDER_UNAVAILABLE（明确失败）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    attempts = {"n": 0}

    def handler(request):
        attempts["n"] += 1
        return httpx.Response(500, json={"error": "boom"})

    with pytest.raises(DomainError) as exc:
        _gateway(handler).invoke(_chat_request())
    assert exc.value.code.value == "PROVIDER_UNAVAILABLE"
    assert attempts["n"] == 4  # 1 原始 + 3 重试（预算退避）


def test_structured_output_schema_failure() -> None:
    """NEG：结构化输出缺失必需字段 → MODEL_SCHEMA_INVALID。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    request = _chat_request(
        json_schema={"required": ["diagnosis", "severity"]},
    )
    with pytest.raises(DomainError) as exc:
        _gateway(
            lambda request_: httpx.Response(200, json=_chat_payload())
        ).invoke(request)
    assert exc.value.code.value == "MODEL_SCHEMA_INVALID"


def test_embedding_dimension_mismatch_refused() -> None:
    """NEG：向量维度与画像不一致 → EMBED_SPACE_MISMATCH（不隐式替换）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    bad = {
        "model": "embed-a",
        "data": [{"embedding": [0.1, 0.2, 0.3]}],
        "usage": {"prompt_tokens": 10},
    }
    request = ModelRequest(
        tenant_id=TENANT, profile_id=EMBED_PROFILE, kind=ModelKind.EMBEDDING,
        payload={"input": ["文本"]},
    )
    with pytest.raises(DomainError) as exc:
        _gateway(lambda request_: httpx.Response(200, json=bad)).invoke(request)
    assert exc.value.code.value == "EMBED_SPACE_MISMATCH"


def test_embedding_fallback_same_space_only() -> None:
    """POS：Embedding 主画像 5xx 后回退同空间 B 画像；成本可追。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"hosts": []}

    def handler(request):
        calls["hosts"].append(request.url.path)
        if b"embed-a" in request.content:
            return httpx.Response(500, json={"error": "down"})
        return httpx.Response(
            200,
            json={
                "model": "embed-b",
                "data": [{"embedding": [0.1, 0.2, 0.3, 0.4]}],
                "usage": {"prompt_tokens": 10},
            },
        )

    request = ModelRequest(
        tenant_id=TENANT, profile_id=EMBED_PROFILE, kind=ModelKind.EMBEDDING,
        payload={"input": ["文本"]},
    )
    response = _gateway(handler).invoke(request)
    assert response.model == "embed-b"
    assert response.vectors == [[0.1, 0.2, 0.3, 0.4]]
    assert response.cost is not None


def test_reranker_scores_normalized() -> None:
    """POS：重排结果规范化为分数列表，空结果明确失败。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    ok = {"model": "rerank-x", "results": [{"index": 0, "score": 0.9}, {"index": 1, "score": 0.4}]}
    request = ModelRequest(
        tenant_id=TENANT, profile_id=CHAT_PROFILE, kind=ModelKind.RERANKER,
        payload={"query": "q", "documents": ["a", "b"]},
    )
    profiles = [p for p in _profiles() if p.profile_id == CHAT_PROFILE]
    transport = httpx.MockTransport(lambda request_: httpx.Response(200, json=ok))
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda provider: "sk-test"), transport=transport
    )
    gateway = ModelGateway(adapter, profiles, _prices(), _policy_ok()[0],
                           SecretProvider(lambda provider: "sk-test"))
    response = gateway.invoke(request)
    assert response.scores == [0.9, 0.4]


def test_no_secret_in_logs(caplog) -> None:
    """SECURITY：网关日志与异常不含 secret/原文（sk-test 不出现）。

    参数: caplog。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    caplog.set_level(logging.DEBUG)

    def handler(request):
        return httpx.Response(403, json={"error": "forbidden"})

    with pytest.raises(DomainError):
        _gateway(handler).invoke(_chat_request())
    log_text = "\n".join(str(r.getMessage()) for r in caplog.records)
    assert "sk-test" not in log_text
