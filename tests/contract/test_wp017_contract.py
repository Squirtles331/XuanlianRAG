"""DS-0031 STEP-033 WP-017 契约轨测试：M03-FUNC（Embedding/Reranker 适配与元数据合同）。

验证冻结契约（M03-R01/R02、05、08）的对象边界与协议形状：
- ModelProfile 向量空间 meta（space/dimensions/metric）对 Embedding 的要求、
  非 Embedding 不得伪造；维度 > 0；price_revision 必填；
- ProviderProtocol 枚举封闭（仍仅 openai-compatible，不擅造协议）与
  (protocol, capability) → 端点路径显式分派；
- EmbeddingApiAdapter / RerankerApiAdapter 请求形态、参数白名单与响应合同；
- ModelResponse 基类字段集稳定；WP-017 扩展字段由 CapabilityModelResponse 承载；
- 网关端到端契约：model 由画像注入、路径/载荷形状、向量空间 meta 回传、
  重排索引/分数与价格 revision。
"""
import json
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    CapabilityModelResponse,
    EmbeddingApiAdapter,
    EmbeddingSpaceMeta,
    GatewayPolicyPort,
    HttpxProviderAdapter,
    ModelGateway,
    ModelKind,
    ModelProfile,
    ModelRequest,
    ModelResponse,
    OutboundGuard,
    ProviderProtocol,
    RerankCandidate,
    RerankerApiAdapter,
    RerankOutcome,
    SecretProvider,
)
from industrial_ai.platform.model_gateway.embedding_rerank import (
    build_capability_payload,
    resolve_endpoint_path,
)
from industrial_ai.platform.resources import PriceRegistry, PriceRevision

pytestmark = pytest.mark.contract

TENANT = uuid4()
NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)


def _guard() -> OutboundGuard:
    """构造离线测试用出站守卫（llm.test 固定解析为公网地址）。"""
    return OutboundGuard(
        resolver=lambda host: ["93.184.216.34"] if host == "llm.test" else []
    )


def _embedding_profile(**overrides) -> ModelProfile:
    """构造合法 Embedding 契约测试画像（默认 space-a/4/cosine）。"""
    base = dict(
        profile_id=uuid4(),
        kind=ModelKind.EMBEDDING,
        provider="emb",
        model="embed-a",
        api_endpoint="https://llm.test/v1",
        embedding_space="space-a",
        embedding_dimensions=4,
        embedding_metric="cosine",
        max_batch_size=3,
        max_input_tokens=100,
        price_revision=1,
    )
    base.update(overrides)
    return ModelProfile(**base)


def _rerank_profile(**overrides) -> ModelProfile:
    """构造合法 Reranker 契约测试画像（默认批量 4/窗口 100）。"""
    base = dict(
        profile_id=uuid4(),
        kind=ModelKind.RERANKER,
        provider="rr",
        model="rerank-a",
        api_endpoint="https://llm.test/v1",
        max_batch_size=4,
        max_input_tokens=100,
        price_revision=1,
    )
    base.update(overrides)
    return ModelProfile(**base)


def _registry(*profiles: ModelProfile) -> PriceRegistry:
    """为契约测试画像注册有效 CNY 价格 revision（output 为 0）。"""
    registry = PriceRegistry(FrozenClock(NOW))
    for profile in profiles:
        registry.register(
            PriceRevision(
                revision=profile.price_revision,
                model_profile_id=profile.profile_id,
                currency="CNY",
                input_per_1k=Decimal("0.002"),
                output_per_1k=Decimal("0"),
                effective_at=NOW,
            )
        )
    return registry


def test_embedding_profile_meta_contract_and_non_embedding_cannot_forge() -> None:
    """M03-FUNC：Embedding 空间 meta 合同（缺省 metric 归一、非法维度/空串拒绝）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    legacy = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.EMBEDDING,
        provider="emb",
        model="embed-a",
        api_endpoint="https://llm.test/v1",
        embedding_space="  space-a  ",
        embedding_dimensions=4,
        price_revision=1,
    )
    # WP-016 历史画像未声明 metric：归一为平台基线 cosine 并裁剪 space。
    assert legacy.embedding_space == "space-a"
    assert legacy.embedding_metric == "cosine"
    meta = legacy.embedding_space_meta()
    assert meta is not None
    assert (meta.space, meta.dimensions, meta.metric) == ("space-a", 4, "cosine")
    assert meta.profile_id == legacy.profile_id and meta.profile_revision == 1
    # 显式 metric 规范化小写；meta 反映观测修订字段。
    dot = _embedding_profile(
        embedding_metric="  DOT ", observed_provider_revision="rev-2026-12"
    )
    assert dot.embedding_metric == "dot"
    assert dot.embedding_space_meta().observed_provider_revision == "rev-2026-12"
    # 非法维度：0 / 负数一律拒绝。
    with pytest.raises(ValidationError):
        _embedding_profile(embedding_dimensions=0)
    with pytest.raises(ValidationError):
        _embedding_profile(embedding_dimensions=-4)
    # 空串 space/metric 拒绝。
    with pytest.raises(ValidationError):
        _embedding_profile(embedding_space="   ")
    with pytest.raises(ValidationError):
        _embedding_profile(embedding_metric="   ")
    # 非 Embedding 不得伪造 embedding 元数据。
    with pytest.raises(ValidationError):
        _rerank_profile(embedding_space="forged")
    with pytest.raises(ValidationError):
        _rerank_profile(embedding_dimensions=4)
    with pytest.raises(ValidationError):
        _rerank_profile(embedding_metric="cosine")
    assert _rerank_profile().embedding_space_meta() is None
    # price_revision 必填（不得缺省假 0）。
    with pytest.raises(ValidationError):
        ModelProfile(
            profile_id=uuid4(),
            kind=ModelKind.RERANKER,
            provider="rr",
            model="rerank-a",
            api_endpoint="https://llm.test/v1",
        )
    # 缺 space/dimensions 的 Embedding 能力画像：meta 为 None（调用前拒绝）。
    incomplete = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.EMBEDDING,
        provider="emb",
        model="embed-a",
        api_endpoint="https://llm.test/v1",
        price_revision=1,
    )
    assert incomplete.embedding_space_meta() is None


def test_embedding_product_effective_batch_limit_precedence() -> None:
    """M03-FUNC：Embedding 生效批量上限 batch_limit 优先于 max_batch_size。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    default = _embedding_profile(max_batch_size=3, batch_limit=None)
    assert default.effective_batch_limit == 3
    override = _embedding_profile(max_batch_size=3, batch_limit=2)
    assert override.effective_batch_limit == 2


def test_protocol_enum_closed_and_capability_endpoint_dispatch_contract() -> None:
    """M03-FUNC：协议枚举保持封闭；端点路径按 (protocol, capability) 显式分派。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert [p.value for p in ProviderProtocol] == ["openai-compatible"]
    assert (
        resolve_endpoint_path(ProviderProtocol.OPENAI_COMPATIBLE, ModelKind.EMBEDDING)
        == "/embeddings"
    )
    assert (
        resolve_endpoint_path(ProviderProtocol.OPENAI_COMPATIBLE, ModelKind.RERANKER)
        == "/rerank"
    )
    for kind in (
        ModelKind.CHAT,
        ModelKind.JUDGE,
        ModelKind.VLM,
        ModelKind.OCR,
    ):
        path = resolve_endpoint_path(ProviderProtocol.OPENAI_COMPATIBLE, kind)
        assert path == "/chat/completions"
    with pytest.raises(DomainError) as exc:
        resolve_endpoint_path("grpc", ModelKind.EMBEDDING)  # type: ignore[arg-type]
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert exc.value.retryable is False


def test_embedding_adapter_request_and_payload_contract() -> None:
    """M03-FUNC：Embedding 适配器请求形态/参数白名单/载荷形状合同。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    adapter = EmbeddingApiAdapter()
    profile = _embedding_profile()
    assert adapter.validate_request({"input": "单条"}, profile) == 1
    assert adapter.validate_request({"input": ["a", "b", "c"]}, profile) == 3
    payload = adapter.build_payload(
        {
            "input": ["a"],
            "dimensions": 4,
            "encoding_format": "float",
            "user": "u1",
            "model": "override",
            "api_key": "forbidden",
            "unknown": "drop",
        },
        profile,
    )
    assert payload == {
        "input": ["a"],
        "dimensions": 4,
        "encoding_format": "float",
        "user": "u1",
        "model": "embed-a",
    }
    with pytest.raises(DomainError) as exc:
        adapter.validate_request({"input": ["a"] * 4}, profile)
    assert exc.value.code == ErrorCode.DOC_LIMIT
    with pytest.raises(DomainError) as exc2:
        adapter.validate_request({"input": "a", "dimensions": 3}, profile)
    assert exc2.value.code == ErrorCode.PROVIDER_UNAVAILABLE


def test_reranker_adapter_request_and_payload_contract() -> None:
    """M03-FUNC：Reranker 适配器 query/documents/top_n 与参数白名单合同。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    adapter = RerankerApiAdapter()
    profile = _rerank_profile()
    assert adapter.validate_request(
        {"query": "q", "documents": ["a", "b"], "top_n": 2}, profile
    ) == (2, 2)
    assert adapter.validate_request({"query": "q", "documents": ["a"]}, profile) == (
        1,
        None,
    )
    assert adapter.expected_result_count(3, 2) == 2
    assert adapter.expected_result_count(3, None) == 3
    payload = adapter.build_payload(
        {
            "query": "q",
            "documents": ["a", "b"],
            "top_n": 1,
            "return_documents": False,
            "instruction": "排序",
            "model": "override",
            "api_key": "forbidden",
            "unknown": "drop",
        },
        profile,
    )
    assert payload == {
        "query": "q",
        "documents": ["a", "b"],
        "top_n": 1,
        "return_documents": False,
        "instruction": "排序",
        "model": "rerank-a",
    }
    for bad in (
        {"query": "", "documents": ["a"]},
        {"query": "q", "documents": []},
        {"query": "q", "documents": ["a"], "top_n": 2},
        {"query": "q", "documents": ["a"], "top_n": 0},
    ):
        with pytest.raises(DomainError) as exc:
            adapter.validate_request(bad, profile)
        assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    # 冻结规格的批量上限仅约束 Embedding；Reranker 文档规模由检索层与窗口上界约束。
    assert adapter.validate_request(
        {"query": "q", "documents": ["a"] * 20}, profile
    ) == (20, None)


def test_capability_embedding_response_contract_and_order_restoration() -> None:
    """M03-FUNC：Embedding 响应按 index 恢复原顺序并回传空间 meta。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    adapter = EmbeddingApiAdapter()
    profile = _embedding_profile()
    vectors, meta = adapter.validate_response(
        {
            "data": [
                {"index": 1, "embedding": [2.0, 2.0, 2.0, 2.0]},
                {"index": 0, "embedding": [1.0, 1.0, 1.0, 1.0]},
            ]
        },
        profile,
        2,
        uuid4(),
    )
    assert vectors == [[1.0, 1.0, 1.0, 1.0], [2.0, 2.0, 2.0, 2.0]]
    assert isinstance(meta, EmbeddingSpaceMeta)
    with pytest.raises(DomainError) as exc:
        adapter.validate_response(
            {"data": [{"index": 0, "embedding": [1.0, 2.0]}]}, profile, 1, uuid4()
        )
    assert exc.value.code == ErrorCode.EMBED_SPACE_MISMATCH
    with pytest.raises(DomainError) as exc2:
        adapter.validate_response({"data": []}, profile, 1, uuid4())
    assert exc2.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_capability_reranker_response_contract() -> None:
    """M03-FUNC：Reranker 响应索引/分数/数量合同（含 relevance_score 别名）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    adapter = RerankerApiAdapter()
    indices, scores = adapter.validate_response(
        {
            "results": [
                {"index": 2, "score": 0.9},
                {"index": 0, "relevance_score": 0.1},
            ]
        },
        3,
        2,
        uuid4(),
    )
    assert indices == [2, 0] and scores == [0.9, 0.1]
    with pytest.raises(DomainError) as exc:
        adapter.validate_response(
            {"results": [{"index": 0, "score": 0.5}]}, 3, 2, uuid4()
        )
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    with pytest.raises(DomainError) as exc2:
        adapter.validate_response(
            {"results": [{"index": 0, "score": "0.5"}]}, 1, None, uuid4()
        )
    assert exc2.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_chat_payload_passthrough_still_injects_model_contract() -> None:
    """M03-FUNC：chat 族载荷形状保持（透传业务字段 + 画像 model 强制注入）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider="llm",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        price_revision=1,
    )
    payload = build_capability_payload(
        profile,
        {"messages": [{"role": "user", "content": "hi"}], "temperature": 0.1},
    )
    assert payload == {
        "messages": [{"role": "user", "content": "hi"}],
        "temperature": 0.1,
        "model": "gpt-x",
    }


def test_wp017_response_extension_fields_and_base_response_stability() -> None:
    """M03-FUNC：WP-016 基类字段集稳定；WP-017 扩展字段由子类承载。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    base = ModelResponse(
        request_id=uuid4(),
        profile_id=uuid4(),
        model="gpt-x",
        content="ok",
        input_tokens=1,
        output_tokens=2,
        cost=("0.001", "CNY"),
        finished_at=NOW,
    )
    assert set(base.model_dump()) == {
        "response_id", "request_id", "profile_id", "model", "content",
        "structured", "vectors", "scores", "input_tokens", "output_tokens",
        "cost", "latency_ms", "finished_at", "partial", "finish_reason",
        "provider_request_id", "usage_status",
    }
    assert issubclass(CapabilityModelResponse, ModelResponse)
    extended = CapabilityModelResponse(
        request_id=uuid4(),
        profile_id=uuid4(),
        model="embed-a",
        input_tokens=3,
        price_revision=1,
        usage_source="estimated",
        batch_size=2,
        embedding_space=EmbeddingSpaceMeta(space="s", dimensions=2, metric="cosine"),
        rerank_indices=[1, 0],
    )
    assert isinstance(extended, ModelResponse)
    assert extended.embedding_space is not None
    assert extended.embedding_space.space == "s"
    assert extended.usage_source == "estimated"
    assert extended.price_revision == 1 and extended.batch_size == 2
    assert extended.rerank_indices == [1, 0]
    candidate = RerankCandidate(index=1, score=0.5, score_source="rrf")
    assert candidate.score_source == "rrf"
    outcome = RerankOutcome(
        candidates=(candidate,), degraded=True, source="rrf",
        degradation_reason="PROVIDER_UNAVAILABLE", rerank_required=False,
    )
    assert outcome.degraded is True and outcome.source == "rrf"
    assert outcome.response is None


def test_model_request_rejects_credential_model_override_for_embedding() -> None:
    """M03-FUNC：Embedding/Reranker 请求同样禁止 api_key/base_url/model 覆盖。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for key in ("api_key", "base_url", "model"):
        with pytest.raises(ValidationError):
            ModelRequest(
                tenant_id=TENANT,
                kind=ModelKind.EMBEDDING,
                payload={"input": ["x"], key: "forbidden"},
            )


def test_gateway_embedding_and_rerank_end_to_end_protocol_contract() -> None:
    """M03-FUNC：网关端到端契约（路径/载荷/model 注入/meta/索引/价格 revision）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    embedding = _embedding_profile()
    rerank = _rerank_profile()
    profiles = [embedding, rerank]
    prices = _registry(*profiles)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = json.loads(request.content)
        if request.url.path == "/v1/embeddings":
            return httpx.Response(
                200,
                json={
                    "model": "embed-a",
                    "data": [
                        {"index": 1, "embedding": [2.0, 2.0, 2.0, 2.0]},
                        {"index": 0, "embedding": [1.0, 1.0, 1.0, 1.0]},
                    ],
                    "usage": {"prompt_tokens": 8},
                },
            )
        assert body["query"] == "q"
        return httpx.Response(
            200,
            json={
                "model": "rerank-a",
                "results": [{"index": 1, "score": 0.7}],
                "usage": {"total_tokens": 5},
            },
        )

    noop = GatewayPolicyPort(
        egress_checker=lambda r, p: None,
        budget_checker=lambda r, p: None,
        reserve=lambda r, p: object(),
        settle=lambda r, p, res, resp: None,
        release=lambda r, p, res: None,
        settle_pending=lambda r, p, res, reason: None,
        audit=lambda *args, **kwargs: None,
        record_attempt=lambda *args, **kwargs: None,
    )
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: "sk-contract" if ref else None),
        transport=httpx.MockTransport(handler),
        egress_guard=_guard(),
        sleep_fn=lambda _s: None,
        jitter=lambda: 0.0,
    )
    gateway = ModelGateway(
        adapter,
        profiles,
        prices,
        noop,
        SecretProvider(lambda ref: "sk-contract"),
        egress_guard=_guard(),
        now_fn=lambda: NOW,
    )
    emb_response = gateway.invoke(
        ModelRequest(
            tenant_id=TENANT,
            profile_id=embedding.profile_id,
            kind=ModelKind.EMBEDDING,
            payload={"input": ["甲", "乙"]},
        )
    )
    assert isinstance(emb_response, ModelResponse)
    assert emb_response.vectors == [[1.0] * 4, [2.0] * 4]
    assert emb_response.embedding_space is not None
    assert emb_response.embedding_space.space == "space-a"
    assert emb_response.price_revision == 1
    assert emb_response.usage_source == "provider"
    assert emb_response.cost is not None
    assert Decimal(emb_response.cost[0]) == Decimal("0.000016")

    rr_response = gateway.invoke(
        ModelRequest(
            tenant_id=TENANT,
            profile_id=rerank.profile_id,
            kind=ModelKind.RERANKER,
            payload={"query": "q", "documents": ["a", "b"], "top_n": 1},
        )
    )
    assert rr_response.rerank_indices == [1] and rr_response.scores == [0.7]
    assert rr_response.price_revision == 1 and rr_response.input_tokens == 5
    assert Decimal(rr_response.cost[0]) == Decimal("0.00001")
    paths = [r.url.path for r in seen]
    assert paths == ["/v1/embeddings", "/v1/rerank"]
    emb_sent = json.loads(seen[0].content)
    rr_sent = json.loads(seen[1].content)
    assert emb_sent == {"input": ["甲", "乙"], "model": "embed-a"}
    assert rr_sent == {
        "query": "q",
        "documents": ["a", "b"],
        "top_n": 1,
        "model": "rerank-a",
    }


def test_gateway_unknown_price_and_bad_protocol_are_fail_closed_contract() -> None:
    """M03-FUNC：价格未知与未知协议组合 fail-closed（不假 0、不回落本地）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _embedding_profile()
    gateway = ModelGateway(
        HttpxProviderAdapter(
            SecretProvider(lambda ref: "sk-contract"),
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"data": []})
            ),
            egress_guard=_guard(),
        ),
        [profile],
        PriceRegistry(FrozenClock(NOW)),
        GatewayPolicyPort(
            egress_checker=lambda r, p: None,
            budget_checker=lambda r, p: None,
            reserve=lambda r, p: object(),
            settle=lambda r, p, res, resp: None,
            release=lambda r, p, res: None,
            settle_pending=lambda r, p, res, reason: None,
        ),
        SecretProvider(lambda ref: "sk-contract"),
        egress_guard=_guard(),
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(
            ModelRequest(
                tenant_id=TENANT,
                profile_id=profile.profile_id,
                kind=ModelKind.EMBEDDING,
                payload={"input": ["x"]},
            )
        )
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN
