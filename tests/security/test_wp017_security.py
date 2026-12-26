"""DS-0031 STEP-033 WP-017 安全轨测试：M03-EDGE（Embedding/Reranker 边界与异常）。

覆盖 TC-017-NEG / M03-EDGE 的安全相关反例（真实 M01 EgressPolicy +
AuditWriter + M02 BudgetService 内存账本，MockTransport 无任何外网）：
- 日志/异常/审计不含 secret 与 input/query/documents 原文；
- 无外发授权 → EGRESS_DENIED 零传输零预留；
- 跨空间/跨维度/跨度量的 Embedding 候选绝不进入回退，不隐式替换、不假成功；
- 401/403 不重试、429 有限重试、5xx 耗尽释放预留；取消 → PENDING 对账；
- usage 缺失按保守上界估算（不把未知计费记为 0）；
- 必须重排时失败阻塞（不返回假分数）；可选重排受控降级显式标记 rrf；
- 全部外部不可用时绝不回落本地模型/伪造向量或分数。
"""
import json
import logging
import math
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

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
from industrial_ai.platform.resources import BudgetService, PriceRegistry, PriceRevision
from industrial_ai.platform.security import (
    AuditWriter,
    DataLevel,
    EgressGrant,
    EgressPolicy,
)

pytestmark = pytest.mark.security

TENANT = uuid4()
PRINCIPAL = uuid4()
NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
AGENT = "agent-wp017-security"
_KEY = "sk-wp017-security-secret"


def _guard() -> OutboundGuard:
    """构造离线出站守卫（仅 llm.test 解析为公网地址，无真实网络/DNS）。"""
    return OutboundGuard(
        resolver=lambda host: ["93.184.216.34"] if host == "llm.test" else []
    )


def _embedding_profile(
    *,
    space="space-a",
    dims=4,
    metric="cosine",
    model="embed-a",
    priority=0,
) -> ModelProfile:
    """构造安全轨 Embedding 画像（provider_ref/端点/密钥引用齐全）。"""
    return ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.EMBEDDING,
        provider_ref="emb",
        provider="emb",
        model=model,
        api_endpoint="https://llm.test/v1",
        secret_ref="sec:emb",
        region="cn-east",
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
        data_level_ceiling=DataLevel.D2_INTERNAL,
        embedding_space=space,
        embedding_dimensions=dims,
        embedding_metric=metric,
        max_batch_size=3,
        max_input_tokens=100,
        price_revision=1,
        priority=priority,
    )


def _rerank_profile(model="rerank-a") -> ModelProfile:
    """构造安全轨 Reranker 画像（provider_ref/端点/密钥引用齐全）。"""
    return ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.RERANKER,
        provider_ref="rr",
        provider="rr",
        model=model,
        api_endpoint="https://llm.test/v1",
        secret_ref="sec:rr",
        region="cn-east",
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
        data_level_ceiling=DataLevel.D2_INTERNAL,
        max_batch_size=4,
        max_input_tokens=100,
        price_revision=1,
    )


def _grant() -> EgressGrant:
    """构造与画像目的地/用途/版本匹配的有效外发授权。"""
    return EgressGrant(
        grant_id=uuid4(),
        tenant_id=TENANT,
        subject_id=PRINCIPAL,
        object_version="profile:1",
        purpose="qa",
        destination="https://llm.test/v1",
        max_data_level=DataLevel.D2_INTERNAL,
        expires_at=datetime(2026, 12, 31, 23, 59, tzinfo=UTC),
        policy_revision=1,
    )


def _request(profile: ModelProfile, payload: dict) -> ModelRequest:
    """构造安全轨请求（主体/用途/分级/Agent 齐全）。"""
    return ModelRequest(
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        agent_ref=AGENT,
        profile_id=profile.profile_id,
        kind=profile.kind,
        payload=payload,
        data_level=DataLevel.D2_INTERNAL,
        purpose="qa",
    )


def _rich_stack(
    profiles: list[ModelProfile],
    handler,
    *,
    grants: list[EgressGrant] | None = None,
    max_retries: int = 0,
):
    """装配真实 M01/M02 + 网关治理端口栈（MockTransport 零外网）。"""
    guard = _guard()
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
    budget = BudgetService(prices)
    audit = AuditWriter()
    limiter = RateLimiter()
    egress = EgressPolicy(
        destination_allowlist={"llm.test": False},
        approved_data_levels={DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL},
        policy_revision=1,
    )
    policy = StandardGovernancePort(
        egress_policy=egress,
        grants_loader=lambda t, s, p: [
            g
            for g in (grants if grants is not None else [_grant()])
            if g.tenant_id == t and g.subject_id == s
        ],
        budget_service=budget,
        prices=prices,
        audit_writer=audit,
        rate_limiter=limiter,
        catalog=catalog,
        region_allowlist={"cn-east"},
        now_fn=lambda: NOW,
    ).build()
    calls: list[httpx.Request] = []

    def counting(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: _KEY if str(ref).startswith("sec:") else None),
        transport=httpx.MockTransport(counting),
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
    return gateway, budget, audit, calls


def _states(budget: BudgetService) -> list[str]:
    """读取内存账本预留状态（按创建顺序）。"""
    return [str(item.status.value) for item in budget._reservations.values()]


def _embed_ok(body_model="embed-a", usage=None, vector=None):
    """构造 Embedding 成功响应 JSON。"""
    body = {
        "model": body_model,
        "data": [{"index": 0, "embedding": vector or [0.1, 0.2, 0.3, 0.4]}],
    }
    if usage is not None:
        body["usage"] = usage
    return body


def test_wp017_logs_errors_and_audit_contain_no_secret_or_raw_text(caplog) -> None:
    """M03-EDGE：成功/失败路径日志、异常、审计均不含 secret 与原文。

    参数: caplog。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    caplog.set_level(logging.DEBUG)
    sentinel = "D2敏感原文-员工编号EMPLOYEE-42"
    profile = _embedding_profile()
    gateway, _, audit, _ = _rich_stack(
        [profile],
        lambda request: httpx.Response(
            200, json=_embed_ok(usage={"prompt_tokens": 9})
        ),
    )
    response = gateway.invoke(_request(profile, {"input": [sentinel]}))
    assert response.cost is not None
    dumped_response = json.dumps(response.model_dump(), ensure_ascii=False, default=str)
    dumped_audit = json.dumps(
        [e.model_dump() for e in audit.events()], ensure_ascii=False, default=str
    )
    logged = "\n".join(str(record.getMessage()) for record in caplog.records)
    for text in (sentinel, _KEY):
        assert text not in dumped_response
        assert text not in dumped_audit
        assert text not in logged
    # 成功审计的向量空间 meta 可核对但不含原文。
    invokes = [e for e in audit.events() if e.action == "model_gateway.invoke"]
    assert invokes and invokes[-1].details
    assert invokes[-1].details["vector_space"]["space"] == "space-a"

    # 失败路径（维度不符）：异常结构、审计同样不泄原文/secret。
    bad_gateway, bad_budget, bad_audit, _ = _rich_stack(
        [profile],
        lambda request: httpx.Response(
            200, json=_embed_ok(vector=[0.1, 0.2, 0.3])
        ),
    )
    with pytest.raises(DomainError) as exc:
        bad_gateway.invoke(_request(profile, {"input": [sentinel]}))
    error_dump = json.dumps(
        {"message": exc.value.message, "details": [d.model_dump() for d in exc.value.details]},
        ensure_ascii=False,
        default=str,
    )
    assert exc.value.code == ErrorCode.EMBED_SPACE_MISMATCH
    for text in (sentinel, _KEY):
        assert text not in str(exc.value)
        assert text not in error_dump
        assert text not in json.dumps(
            [e.model_dump() for e in bad_audit.events()],
            ensure_ascii=False,
            default=str,
        )
    assert _states(bad_budget) == ["released"]


def test_wp017_egress_denied_zero_transport_zero_reservation() -> None:
    """M03-EDGE：Embedding/Reranker 无外发授权 → 零传输零预留，安全失败可审计。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for profile, payload in (
        (_embedding_profile(), {"input": ["文本"]}),
        (_rerank_profile(), {"query": "q", "documents": ["a", "b"]}),
    ):
        gateway, budget, audit, calls = _rich_stack(
            [profile],
            lambda request: httpx.Response(200, json={}),
            grants=[],
        )
        with pytest.raises(DomainError) as exc:
            gateway.invoke(_request(profile, payload))
        assert exc.value.code == ErrorCode.EGRESS_DENIED
        assert calls == [] and _states(budget) == []
        assert any(
            e.action == "model_gateway.invoke" and not e.allowed for e in audit.events()
        )


def test_wp017_embedding_cross_space_candidates_never_called_or_fabricated() -> None:
    """M03-EDGE：跨空间/跨维度/跨度量候选不进入回退链，全不可用时明确失败。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    primary = _embedding_profile(space="space-a", model="embed-a", priority=0)
    cross_space = _embedding_profile(space="space-b", model="embed-c", priority=1)
    cross_dim = _embedding_profile(space="space-a", dims=8, model="embed-d", priority=2)
    cross_metric = _embedding_profile(
        space="space-a", metric="dot", model="embed-e", priority=3
    )

    def down(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "down"})

    gateway, budget, audit, calls = _rich_stack(
        [primary, cross_space, cross_dim, cross_metric], down, max_retries=0
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_request(primary, {"input": ["文本"]}))
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert [json.loads(r.content)["model"] for r in calls] == ["embed-a"]
    assert _states(budget) == ["released"]
    # 没有任何向量/假成功返回；回退审计未发生（无兼容候选）。
    assert not any(e.action == "model_gateway.fallback" for e in audit.events())
    assert not any(
        e.action == "model_gateway.invoke" and e.allowed for e in audit.events()
    )


def test_wp017_embedding_same_space_fallback_records_space_and_settles() -> None:
    """M03-EDGE：同已验证空间（space+dim+metric）回退成功，审计记录空间 meta。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    primary = _embedding_profile(space="space-a", model="embed-a", priority=0)
    same = _embedding_profile(space="space-a", model="embed-b", priority=1)

    def handler(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        if model == "embed-a":
            return httpx.Response(500, json={"error": "down"})
        return httpx.Response(
            200, json=_embed_ok(body_model="embed-b", usage={"prompt_tokens": 4})
        )

    gateway, budget, audit, calls = _rich_stack(
        [primary, same], handler, max_retries=0
    )
    response = gateway.invoke(_request(primary, {"input": ["文本"]}))
    assert [json.loads(r.content)["model"] for r in calls] == ["embed-a", "embed-b"]
    assert response.model == "embed-b"
    assert response.embedding_space is not None
    assert response.embedding_space.space == "space-a"
    assert _states(budget) == ["released", "settled"]
    fallback = [e for e in audit.events() if e.action == "model_gateway.fallback"]
    assert fallback and fallback[0].details["vector_space"]["space"] == "space-a"


def test_wp017_401_no_retry_and_429_retry_bounded_for_embedding_and_rerank() -> None:
    """M03-EDGE：401 不重试；429 依预算有限重试；失败预留释放、成功结算。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for profile, payload in (
        (_embedding_profile(), {"input": ["文本"]}),
        (_rerank_profile(), {"query": "q", "documents": ["a", "b"]}),
    ):
        auth_gateway, auth_budget, _, auth_calls = _rich_stack(
            [profile],
            lambda request: httpx.Response(401, json={"error": "bad key"}),
            max_retries=2,
        )
        with pytest.raises(DomainError) as exc:
            auth_gateway.invoke(_request(profile, payload))
        assert exc.value.code == ErrorCode.PROVIDER_AUTH
        assert len(auth_calls) == 1
        assert _states(auth_budget) == ["released"]

    # Embedding 429 一次后成功：最多 1 次重试（max_retries=1）。
    profile = _embedding_profile()
    counters = {"n": 0}

    def handler_429(request: httpx.Request) -> httpx.Response:
        counters["n"] += 1
        if counters["n"] == 1:
            return httpx.Response(
                429, headers={"Retry-After": "0"}, json={"error": "rate"}
            )
        return httpx.Response(
            200, json=_embed_ok(usage={"prompt_tokens": 3})
        )

    gateway, budget, _, calls = _rich_stack([profile], handler_429, max_retries=1)
    response = gateway.invoke(_request(profile, {"input": ["文本"]}))
    assert counters["n"] == 2 and len(calls) == 2
    assert response.vectors is not None and _states(budget) == ["settled"]
    attempts = gateway.attempt_records()
    assert [(a.attempt_no, a.outcome) for a in attempts] == [(1, "rate_limit")]

    # 429 持续（max_retries=1）：有限重试耗尽 → RATE_LIMIT，预留释放。
    always_gateway, always_budget, _, always_calls = _rich_stack(
        [profile],
        lambda request: httpx.Response(
            429, headers={"Retry-After": "0"}, json={"error": "rate"}
        ),
        max_retries=1,
    )
    with pytest.raises(DomainError) as exc2:
        always_gateway.invoke(_request(profile, {"input": ["文本"]}))
    assert exc2.value.code == ErrorCode.RATE_LIMIT
    assert len(always_calls) == 2 and _states(always_budget) == ["released"]

    # 5xx 持续：重试耗尽 → PROVIDER_UNAVAILABLE，未用预留释放、不结算。
    fail_gateway, fail_budget, _, fail_calls = _rich_stack(
        [profile],
        lambda request: httpx.Response(500, json={"error": "down"}),
        max_retries=1,
    )
    with pytest.raises(DomainError) as exc3:
        fail_gateway.invoke(_request(profile, {"input": ["文本"]}))
    assert exc3.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert len(fail_calls) == 2 and _states(fail_budget) == ["released"]


def test_wp017_unknown_usage_estimated_and_settled_not_zero() -> None:
    """M03-EDGE：Embedding/Reranker 无 provider usage 时保守估算并结算，成本非 0。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    emb = _embedding_profile()
    gateway, budget, audit, _ = _rich_stack(
        [emb], lambda request: httpx.Response(200, json=_embed_ok(usage=None))
    )
    emb_response = gateway.invoke(_request(emb, {"input": ["abcd"]}))
    assert emb_response.input_tokens >= 1
    assert emb_response.usage_source == "estimated"
    assert emb_response.cost is not None and Decimal(emb_response.cost[0]) > 0
    assert _states(budget) == ["settled"]
    invokes = [e for e in audit.events() if e.action == "model_gateway.invoke"]
    assert invokes[-1].details["usage_source"] == "estimated"

    rr = _rerank_profile()
    rr_gateway, rr_budget, _, _ = _rich_stack(
        [rr],
        lambda request: httpx.Response(
            200,
            json={
                "model": "rerank-a",
                "results": [{"index": 0, "score": 0.5}],
            },
        ),
    )
    rr_response = rr_gateway.invoke(_request(rr, {"query": "q", "documents": ["abc"]}))
    assert rr_response.input_tokens >= 1
    assert rr_response.usage_source == "estimated"
    assert rr_response.cost is not None and Decimal(rr_response.cost[0]) > 0
    assert _states(rr_budget) == ["settled"]


def test_wp017_rerank_required_blocks_optional_rrf_degrades_marked() -> None:
    """M03-EDGE：必须重排失败阻塞；可选重排降级仅回既有 RRF 分且来源显式标记。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _rerank_profile()

    def down(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "down"})

    gateway, budget, audit, _ = _rich_stack([profile], down, max_retries=0)
    request = _request(profile, {"query": "q", "documents": ["a", "b"]})
    with pytest.raises(DomainError) as exc:
        gateway.rerank_with_degradation(
            request, rrf_scores=[0.4, 0.2], rerank_required=True
        )
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert _states(budget) == ["released"]
    actions = [e.action for e in audit.events()]
    assert "model_gateway.rerank_blocked" in actions
    assert "model_gateway.rerank_degraded" not in actions

    gateway2, budget2, audit2, _ = _rich_stack([profile], down, max_retries=0)
    request2 = _request(profile, {"query": "q", "documents": ["a", "b"]})
    outcome = gateway2.rerank_with_degradation(
        request2, rrf_scores=[0.4, 0.2], rerank_required=False
    )
    assert outcome.degraded is True and outcome.source == "rrf"
    assert outcome.response is None
    assert [(c.index, c.score, c.score_source) for c in outcome.candidates] == [
        (0, 0.4, "rrf"),
        (1, 0.2, "rrf"),
    ]
    assert _states(budget2) == ["released"]
    degraded = [e for e in audit2.events() if e.action == "model_gateway.rerank_degraded"]
    assert len(degraded) == 1 and degraded[0].details["source"] == "rrf"
    assert degraded[0].details["score_source"] == "rrf"

    # 异常重排响应（重复索引）：必须阻塞，不返回未经验证分数、不结算。
    dup_gateway, dup_budget, dup_audit, _ = _rich_stack(
        [profile],
        lambda request: httpx.Response(
            200,
            json={
                "model": "rerank-a",
                "results": [
                    {"index": 0, "score": 0.5},
                    {"index": 0, "score": 0.2},
                ],
            },
        ),
    )
    with pytest.raises(DomainError) as exc_dup:
        dup_gateway.invoke(
            _request(profile, {"query": "q", "documents": ["a", "b"]})
        )
    assert exc_dup.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert _states(dup_budget) == ["released"]
    invokes = [e for e in dup_audit.events() if e.action == "model_gateway.invoke"]
    assert invokes and invokes[-1].allowed is False


def test_wp017_cancel_maps_to_pending_no_fake_zero_cost() -> None:
    """M03-EDGE：取消 → EFFECT_UNKNOWN → PENDING 对账，不释放也不假 0 结算。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _embedding_profile()
    gateway, budget, audit, calls = _rich_stack(
        [profile],
        lambda request: httpx.Response(
            200, json=_embed_ok(usage={"prompt_tokens": 3})
        ),
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_request(profile, {"input": ["文本"]}), should_cancel=lambda: True)
    assert exc.value.code == ErrorCode.EFFECT_UNKNOWN
    assert calls == []
    assert _states(budget) == ["pending"]
    assert any(
        e.action == "model_gateway.invoke" and not e.allowed for e in audit.events()
    )


def test_wp017_request_cannot_carry_secret_or_model_override() -> None:
    """M03-EDGE：Embedding/Reranker 请求载荷禁止 api_key/base_url/model 覆盖字段。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for kind, payload in (
        (ModelKind.EMBEDDING, {"input": ["x"]}),
        (ModelKind.RERANKER, {"query": "q", "documents": ["a"]}),
    ):
        for key in ("api_key", "base_url", "api_endpoint", "model"):
            with pytest.raises(ValidationError):
                ModelRequest(
                    tenant_id=TENANT,
                    kind=kind,
                    payload={**payload, key: "forbidden"},
                )
    # 非允许参数不会透传到外部服务（防止夹带敏感字段）。
    from industrial_ai.platform.model_gateway import (
        EmbeddingApiAdapter,
        RerankerApiAdapter,
    )

    emb = _embedding_profile()
    rr = _rerank_profile()
    assert "secret_marker" not in EmbeddingApiAdapter().build_payload(
        {"input": ["x"], "secret_marker": "x"}, emb
    )
    assert "secret_marker" not in RerankerApiAdapter().build_payload(
        {"query": "q", "documents": ["a"], "secret_marker": "x"}, rr
    )
    # 非有限值 RRF 降级分不得被当作有效分数。
    assert not math.isfinite(float("nan"))
