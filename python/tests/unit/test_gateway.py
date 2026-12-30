"""S02/WP-016/017 模型网关测试：路由/重试/回退/结构化/维度/成本（离线轨）。

传输边界使用 httpx.MockTransport（httpx 真实协议栈，无外部网络）。
真实外部模型 API 轨（TC-016-MODEL-1/TC-017-MODEL-1）依赖 IN02 → BLOCKED。
本文件覆盖 TC-016-POS/NEG 核心控制分支：治理前置、错误分类、回退
（同空间/同授权域）、结构化校验、维度校验、成本记录、无 secret 日志。
"""

import logging
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from _wp016_helpers import make_test_guard

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    GatewayError,
    GatewayPolicyPort,
    HttpxProviderAdapter,
    ModelGateway,
    ModelKind,
    ModelProfile,
    ModelRequest,
    RoutePolicy,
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
RERANK_PROFILE = uuid4()
# 显式路由白名单登记的测试 Agent（F4 整改后显式路由必须登记主体）。
AGENT = "agent-gw-test"


def _prices():
    """注册网关所需价格版本（chat/embedding A/B/rerank 四条价格线）。"""
    registry = PriceRegistry()
    for profile_id, out in (
        (CHAT_PROFILE, Decimal("0.004")),
        (EMBED_PROFILE, Decimal("0.0002")),
        (EMBED_FALLBACK, Decimal("0.0003")),
        (RERANK_PROFILE, Decimal("0.001")),
    ):
        registry.register(
            PriceRevision(
                revision=1,
                model_profile_id=profile_id,
                currency="CNY",
                input_per_1k=Decimal("0.002"),
                output_per_1k=out,
                effective_at=NOW,
            )
        )
    return registry


def _profiles():
    """构造画像集：chat + embedding（A/B 同空间不同优先级）+ reranker。"""
    chat = ModelProfile(
        profile_id=CHAT_PROFILE,
        kind=ModelKind.CHAT,
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        price_revision=1,
        data_level_ceiling=DataLevel.D2_INTERNAL,
        stream_supported=True,
    )
    embed_a = ModelProfile(
        profile_id=EMBED_PROFILE,
        kind=ModelKind.EMBEDDING,
        provider="openai",
        model="embed-a",
        api_endpoint="https://llm.test/v1",
        embedding_space="space-v3",
        embedding_dimensions=4,
        max_batch_size=2,
        price_revision=1,
        priority=50,
    )
    embed_b = ModelProfile(
        profile_id=EMBED_FALLBACK,
        kind=ModelKind.EMBEDDING,
        provider="openai",
        model="embed-b",
        api_endpoint="https://llm.test/v1",
        embedding_space="space-v3",
        embedding_dimensions=4,
        max_batch_size=2,
        price_revision=1,
        priority=90,
    )
    rerank = ModelProfile(
        profile_id=RERANK_PROFILE,
        kind=ModelKind.RERANKER,
        provider="openai",
        model="rerank-x",
        api_endpoint="https://llm.test/v1",
        price_revision=1,
    )
    return [embed_b, chat, embed_a, rerank]


def _policy_ok():
    """放行型治理端口（记录调用次数；F2 整改后生命周期钩子必须齐备）。

    返回:
        tuple: (政策端口, 判定调用计数)。
    """
    calls = {"egress": 0, "budget": 0}
    lifecycle = {"reserve": 0, "settle": 0}
    policy = GatewayPolicyPort(
        egress_checker=lambda r, p: calls.__setitem__("egress", calls["egress"] + 1),
        budget_checker=lambda r, p: calls.__setitem__("budget", calls["budget"] + 1),
        reserve=lambda r, p: lifecycle.__setitem__("reserve", lifecycle["reserve"] + 1),
        settle=lambda r, p, res, resp: lifecycle.__setitem__("settle", lifecycle["settle"] + 1),
        release=lambda r, p, res: None,
        settle_pending=lambda r, p, res, reason: None,
    )
    return policy, calls


def _route_policy(profiles):
    """构造显式路由白名单（全部画像登记给测试 Agent，F4 整改后必需）。

    参数: profiles: 画像列表。返回: RoutePolicy: 白名单路由策略。
    """
    return RoutePolicy(
        profiles,
        explicit_whitelist={
            AGENT: {
                CHAT_PROFILE,
                EMBED_PROFILE,
                EMBED_FALLBACK,
                RERANK_PROFILE,
            }
        },
    )


def _gateway(handler, policy=None, **kwargs):
    """构建网关（MockTransport 注入真实 httpx 协议栈，出站守卫 stub 注入）。

    参数: handler: MockTransport 处理器。policy: 治理端口。kwargs: 覆盖参数。
    """
    transport = httpx.MockTransport(handler)
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda provider: "sk-test" if provider == "openai" else None),
        transport=transport,
        egress_guard=make_test_guard(),
    )
    return ModelGateway(
        adapter,
        _profiles(),
        _prices(),
        policy or _policy_ok()[0],
        SecretProvider(lambda provider: "sk-test"),
        route_policy=_route_policy(_profiles()),
        egress_guard=make_test_guard(),
        **kwargs,
    )


def _chat_request(**overrides):
    """构造 chat 请求基线（含白名单登记 Agent）。

    参数: overrides: 覆盖字段。
    """
    base = dict(
        tenant_id=TENANT,
        profile_id=CHAT_PROFILE,
        kind=ModelKind.CHAT,
        agent_ref=AGENT,
        payload={"messages": [{"role": "user", "content": "诊断帮助"}]},
        data_level=DataLevel.D2_INTERNAL,
    )
    base.update(overrides)
    return ModelRequest(**base)


def _chat_payload(content='{"diagnosis": "ok"}'):
    """构造 OpenAI 兼容 chat 响应。"""
    return {
        "id": "cmpl-123",
        "model": "gpt-x",
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
    }


def test_chat_invoke_records_cost_and_governance() -> None:
    """POS：治理前置执行、响应规范化、成本按价格版本记录、provider 请求 ID 透传。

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
    assert response.provider_request_id == "cmpl-123"
    assert response.finish_reason == "stop"
    assert response.usage_status == "settled"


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
    assert exc.value.retryable is False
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
    """NEG：5xx 重试耗尽后 PROVIDER_UNAVAILABLE（明确失败，可重试标注）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    attempts = {"n": 0}

    def handler(request):
        attempts["n"] += 1
        return httpx.Response(500, json={"error": "boom"})

    with pytest.raises(DomainError) as exc:
        _gateway(handler).invoke(_chat_request())
    assert exc.value.code.value == "PROVIDER_UNAVAILABLE"
    assert exc.value.retryable is True
    assert attempts["n"] == 4  # 1 原始 + 3 重试（预算退避）


def test_structured_output_schema_failure() -> None:
    """NEG：结构化输出缺失必需字段 → MODEL_SCHEMA_INVALID。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    request = _chat_request(
        json_schema={"required": ["diagnosis", "severity"]},
    )
    with pytest.raises(DomainError) as exc:
        _gateway(lambda request_: httpx.Response(200, json=_chat_payload())).invoke(request)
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
        tenant_id=TENANT,
        profile_id=EMBED_PROFILE,
        kind=ModelKind.EMBEDDING,
        agent_ref=AGENT,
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
        tenant_id=TENANT,
        profile_id=EMBED_PROFILE,
        kind=ModelKind.EMBEDDING,
        agent_ref=AGENT,
        payload={"input": ["文本"]},
    )
    response = _gateway(handler).invoke(request)
    assert response.model == "embed-b"
    assert response.vectors == [[0.1, 0.2, 0.3, 0.4]]
    assert response.cost is not None
    assert len(calls["hosts"]) >= 2  # 主画像 4 次尝试 + 回退画像成功


def test_reranker_scores_normalized() -> None:
    """POS：重排结果规范化为分数列表（索引唯一且范围合法），空结果明确失败。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    ok = {
        "model": "rerank-x",
        "results": [{"index": 0, "score": 0.9}, {"index": 1, "score": 0.4}],
    }
    request = ModelRequest(
        tenant_id=TENANT,
        profile_id=RERANK_PROFILE,
        kind=ModelKind.RERANKER,
        agent_ref=AGENT,
        payload={"query": "q", "documents": ["a", "b"]},
    )
    response = _gateway(lambda request_: httpx.Response(200, json=ok)).invoke(request)
    assert response.scores == [0.9, 0.4]


def test_reranker_index_out_of_range_refused() -> None:
    """NEG：重排索引越界/重复 → MODEL_SCHEMA_INVALID（可诊断拒绝）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    bad = {
        "model": "rerank-x",
        "results": [{"index": 0, "score": 0.9}, {"index": 2, "score": 0.4}],
    }
    request = ModelRequest(
        tenant_id=TENANT,
        profile_id=RERANK_PROFILE,
        kind=ModelKind.RERANKER,
        agent_ref=AGENT,
        payload={"query": "q", "documents": ["a", "b"]},
    )
    with pytest.raises(DomainError) as exc:
        _gateway(lambda request_: httpx.Response(200, json=bad)).invoke(request)
    assert exc.value.code.value == "MODEL_SCHEMA_INVALID"


def test_no_secret_in_logs(caplog) -> None:
    """SECURITY：网关日志与异常不含 secret/原文（sk-test 不出现）。

    参数: caplog。异常与事务/幂等约束见模块级说明与冻结契约。
    """
    caplog.set_level(logging.DEBUG)

    def handler(request):
        return httpx.Response(403, json={"error": "forbidden"})

    with pytest.raises(DomainError):
        _gateway(handler).invoke(_chat_request())
    log_text = "\n".join(str(r.getMessage()) for r in caplog.records)
    assert "sk-test" not in log_text


def test_empty_response_diagnosed() -> None:
    """NEG：提供商空响应（无 content）→ MODEL_SCHEMA_INVALID，不产生假成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    empty = {
        "model": "gpt-x",
        "choices": [{"message": {"role": "assistant", "content": None}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 0},
    }
    with pytest.raises(DomainError) as exc:
        _gateway(lambda request_: httpx.Response(200, json=empty)).invoke(_chat_request())
    assert exc.value.code.value == "MODEL_SCHEMA_INVALID"


def test_input_over_window_rejected_before_call() -> None:
    """NEG：输入超画像窗口 → DOC_LIMIT，发送前拒绝（传输零调用）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_chat_payload())

    gateway = _gateway(handler)
    tiny = _profiles()[1].model_copy(update={"max_input_tokens": 2, "hard_max_input_tokens": 2})
    profiles = [tiny] + [p for p in _profiles() if p.profile_id != CHAT_PROFILE]
    transport = httpx.MockTransport(handler)
    adapter = HttpxProviderAdapter(SecretProvider(lambda provider: "sk-test"), transport=transport)
    gateway = ModelGateway(
        adapter,
        profiles,
        _prices(),
        _policy_ok()[0],
        SecretProvider(lambda provider: "sk-test"),
        route_policy=_route_policy(profiles),
        egress_guard=make_test_guard(),
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request())
    assert exc.value.code.value == "DOC_LIMIT"
    assert calls["n"] == 0


def test_output_over_cap_rejected_before_call() -> None:
    """NEG：max_tokens 超画像输出上限 → DOC_LIMIT，发送前拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_chat_payload())

    request = _chat_request(
        payload={"messages": [{"role": "user", "content": "诊断帮助"}], "max_tokens": 4097},
    )
    with pytest.raises(DomainError) as exc:
        _gateway(handler).invoke(request)
    assert exc.value.code.value == "DOC_LIMIT"
    assert calls["n"] == 0


def test_auth_error_no_fallback_to_other_profile() -> None:
    """NEG：鉴权失败（不可回退错误）不尝试回退链其他画像。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    attempts = {"n": 0}

    def handler(request):
        attempts["n"] += 1
        return httpx.Response(403, json={"error": "forbidden"})

    with pytest.raises(DomainError) as exc:
        _gateway(handler).invoke(_chat_request())
    assert exc.value.code.value == "PROVIDER_AUTH"
    assert attempts["n"] == 1


def test_gateway_error_carries_correlation_id() -> None:
    """POS/NEG：网关错误携带关联 ID（与请求 ID 一致）且 problem 结构稳定。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    request = _chat_request()

    def handler(request_):
        return httpx.Response(500, json={"error": "boom"})

    with pytest.raises(GatewayError) as exc:
        _gateway(handler).invoke(request)
    assert exc.value.correlation_id == request.request_id
    problem = exc.value.to_problem()
    assert problem["code"] == "PROVIDER_UNAVAILABLE"
    assert any(d["type"] == "correlation_id" for d in problem["details"])


def test_embedding_batch_over_limit_rejected() -> None:
    """NEG：Embedding 批量超画像上限 → DOC_LIMIT，发送前拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    request = ModelRequest(
        tenant_id=TENANT,
        profile_id=EMBED_PROFILE,
        kind=ModelKind.EMBEDDING,
        agent_ref=AGENT,
        payload={"input": ["a", "b", "c"]},
    )
    with pytest.raises(DomainError) as exc:
        _gateway(lambda request_: httpx.Response(200, json={})).invoke(request)
    assert exc.value.code.value == "DOC_LIMIT"


def test_missing_secret_fail_closed() -> None:
    """NEG：secret 端口无密钥 → PROVIDER_AUTH（fail-closed，不发起 HTTP）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_chat_payload())

    transport = httpx.MockTransport(handler)
    adapter = HttpxProviderAdapter(SecretProvider(lambda ref: None), transport=transport)
    gateway = ModelGateway(
        adapter,
        _profiles(),
        _prices(),
        _policy_ok()[0],
        SecretProvider(lambda ref: None),
        route_policy=_route_policy(_profiles()),
        egress_guard=make_test_guard(),
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request())
    assert exc.value.code.value == "PROVIDER_AUTH"
    assert calls["n"] == 0


def test_payload_api_key_rejected_at_model() -> None:
    """NEG：请求载荷携带 api_key → 构造即拒绝（不进入网关/HTTP）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(ValueError):
        ModelRequest(
            tenant_id=TENANT,
            profile_id=CHAT_PROFILE,
            kind=ModelKind.CHAT,
            payload={"messages": [{"role": "user", "content": "hi"}], "api_key": "sk-test"},
        )


def test_request_kind_mismatch_refused() -> None:
    """NEG：请求能力与画像不匹配 → PROVIDER_UNAVAILABLE（可诊断拒绝）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    request = ModelRequest(
        tenant_id=TENANT,
        profile_id=CHAT_PROFILE,
        kind=ModelKind.EMBEDDING,
        agent_ref=AGENT,
        payload={"input": ["x"]},
    )
    with pytest.raises(DomainError) as exc:
        _gateway(lambda request_: httpx.Response(200, json={})).invoke(request)
    assert exc.value.code.value == ErrorCode.PROVIDER_UNAVAILABLE.value


def test_payload_model_field_rejected_before_call() -> None:
    """NEG（F1 整改）：载荷携带 model 覆盖字段 → 网关拒绝，零传输。

    ModelRequest 构造期已拒绝同名字段；本用例在构造后原地篡改 payload
    （绕过构造期校验），断言网关层纵深防御同样拒绝（防计费/价格版本错配）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_chat_payload())

    request = _chat_request()
    # 构造后原地篡改 payload（绕过 ModelRequest 构造期校验，模拟载荷篡改）。
    request.payload["model"] = "gpt-999-expensive"
    with pytest.raises(DomainError) as exc:
        _gateway(handler).invoke(request)
    assert exc.value.code.value == ErrorCode.EGRESS_DENIED.value
    assert calls["n"] == 0


def test_outbound_payload_model_injected_from_profile() -> None:
    """POS（F1 整改）：实际外发载荷 model 恒为画像注入值（禁止载荷覆盖）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    captured = {"body": None}

    def handler(request):
        captured["body"] = request.content.decode()
        return httpx.Response(200, json=_chat_payload())

    _gateway(handler).invoke(_chat_request())
    import json as _json

    body = _json.loads(captured["body"])
    # 画像 model 为 gpt-x：外发载荷必须与画像一致（计费口径与价格版本对齐）。
    assert body["model"] == "gpt-x"


def test_lifecycle_hooks_missing_fail_closed() -> None:
    """NEG（F2 整改）：生命周期钩子缺失 → 外发前 PRICE_UNKNOWN 拒绝，零传输。

    仅注入 egress/budget checker（无 reserve/settle/release/settle_pending）
    时网关必须 fail-closed：不真实外发、不返回成功、不假标 settled。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_chat_payload())

    policy = GatewayPolicyPort(egress_checker=lambda r, p: None, budget_checker=lambda r, p: None)
    gateway = _gateway(handler, policy)
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request())
    assert exc.value.code.value == ErrorCode.PRICE_UNKNOWN.value
    assert calls["n"] == 0


def test_route_failure_audited() -> None:
    """NEG（F8 整改）：路由失败（未登记 Agent 显式路由）→ 审计拒绝后上抛。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from industrial_ai.platform.security import AuditWriter

    audit = AuditWriter()
    policy = GatewayPolicyPort(
        egress_checker=lambda r, p: None,
        budget_checker=lambda r, p: None,
        reserve=lambda r, p: None,
        settle=lambda r, p, res, resp: None,
        release=lambda r, p, res: None,
        settle_pending=lambda r, p, res, reason: None,
        audit=lambda action, allowed, reason, details, request: audit.record(
            tenant_id=request.tenant_id if request else TENANT,
            actor_id=uuid4(),
            action=action,
            object_ref="model",
            allowed=allowed,
            reason=reason,
            details=details,
        ),
    )
    gateway = _gateway(lambda request: httpx.Response(200, json=_chat_payload()), policy)
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(agent_ref="unregistered-agent"))
    assert exc.value.code.value == ErrorCode.ACL_DENIED.value
    assert any(e.action == "model_gateway.route" and not e.allowed for e in audit.events())


def test_chain_resolve_failure_falls_back() -> None:
    """POS（F8 整改）：链中画像 resolve 失败（提供商停用）→ 审计并回退成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    # 两个同等级 chat 画像：primary 提供商停用（resolve 失败）、fallback 可用。
    from _wp016_helpers import build_rich_stack, make_chat_profile, make_grant

    principal = uuid4()
    primary = make_chat_profile(priority=50)
    fallback = make_chat_profile(priority=90, provider_ref="openai-2", model="gpt-fallback")
    calls = {"models": []}

    def handler(request):
        import json

        body = json.loads(request.content.decode())
        calls["models"].append(body.get("model"))
        return httpx.Response(
            200,
            json={
                "id": "cmpl-fb",
                "model": "gpt-fallback",
                "choices": [{"message": {"role": "assistant", "content": "回退答复"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    gateway, _, audit, _, _ = build_rich_stack(
        [primary, fallback],
        [make_grant(TENANT, principal)],
        handler,
        tenant_id=TENANT,
        principal_id=principal,
    )
    # 停用主画像提供商（resolve 失败路径；fallback 提供商键不同不受影响）。
    gateway._catalog._providers["openai"] = gateway._catalog._providers["openai"].model_copy(
        update={"enabled": False}
    )
    response = gateway.invoke(
        ModelRequest(
            tenant_id=TENANT,
            principal_id=principal,
            profile_id=primary.profile_id,
            kind=ModelKind.CHAT,
            agent_ref="agent-wp016",
            payload={"messages": [{"role": "user", "content": "诊断帮助"}]},
            data_level=DataLevel.D2_INTERNAL,
            purpose="qa",
        )
    )
    assert response.model == "gpt-fallback"
    assert calls["models"] == ["gpt-fallback"]
    assert any(e.action == "model_gateway.catalog" and not e.allowed for e in audit.events())


def test_intermediate_retry_attempts_recorded() -> None:
    """POS（F6 整改）：同预留内 5xx 中间尝试登记对账记录（未知费用可追溯）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json=_chat_payload())

    gateway = _gateway(handler)
    gateway.invoke(_chat_request())
    records = gateway.attempt_records()
    assert [r.attempt_no for r in records] == [1, 2]
    assert all(r.outcome == "server_error" for r in records)
    assert all(r.profile_id == CHAT_PROFILE for r in records)
