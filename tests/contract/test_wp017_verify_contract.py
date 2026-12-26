"""DS-0034 STEP-034 WP-017 独立合同验证（CONTRACT 轨：M03-FUNC）。

期望值取自冻结契约 05（模型配置/向量空间/回退/重试）、08（字段与运行时
默认）、M03-R01 与 execution/TEST_CASES.json 的 M03-FUNC：协议—能力
端点分派、请求载荷白名单与 model 注入、向量空间 meta 约束（metric 缺省
边界、非 Embedding 禁伪造）、observed_provider_revision、响应扩展字段、
price_revision 精确口径、chat/结构化输出回归。

离线（MockTransport 边界，无外网、无真实 provider）；不代表 MODEL 轨。
"""
import json
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    CapabilityModelResponse,
    EmbeddingSpaceMeta,
    ModelKind,
    ModelProfile,
    ModelRequest,
    ModelResponse,
    ProviderProtocol,
    RerankCandidate,
    RerankOutcome,
)
from industrial_ai.platform.model_gateway.embedding_rerank import (
    EmbeddingApiAdapter,
    RerankerApiAdapter,
    build_capability_payload,
    resolve_endpoint_path,
)
from industrial_ai.platform.resources import PriceRegistry, PriceRevision

_UNIT_DIR = Path(__file__).resolve().parents[1] / "unit"
if str(_UNIT_DIR) not in sys.path:
    sys.path.insert(0, str(_UNIT_DIR))

from _wp017_verify_support import (  # noqa: E402
    _build_offline_stack,
    _embed_ok,
    _expected_error,
    _json_reply,
    _make_chat_profile,
    _make_embedding_profile,
    _make_reranker_profile,
    _rerank_ok,
)

pytestmark = pytest.mark.contract


def _clone_profile(profile: ModelProfile, **updates: object) -> ModelProfile:
    """基于已构造画像重建并覆盖字段（会重新触发模型校验器）。

    参数:
        profile: 原画像；updates: 需覆盖的画像字段。
    返回:
        ModelProfile: 重新校验后的画像（非法覆盖将抛 ValidationError）。
    """
    data = profile.model_dump()
    data.update(updates)
    return ModelProfile(**data)


# ---------------------------------------------------------------------------
# M03-FUNC：协议/能力端点分派与载荷合同
# ---------------------------------------------------------------------------


def test_m03_func_endpoint_dispatch_matrix_per_protocol_and_kind() -> None:
    """M03-FUNC：按 (协议, 能力) 查表分派端点，未知组合 fail-closed。

    冻结协议仅 openai-compatible：chat/judge/vlm/ocr → /chat/completions；
    embedding → /embeddings；reranker → /rerank；未知协议/能力 → PROVIDER_UNAVAILABLE。
    """
    expected = {
        ModelKind.CHAT: "/chat/completions",
        ModelKind.JUDGE: "/chat/completions",
        ModelKind.VLM: "/chat/completions",
        ModelKind.OCR: "/chat/completions",
        ModelKind.EMBEDDING: "/embeddings",
        ModelKind.RERANKER: "/rerank",
    }
    assert set(expected) == set(ModelKind)
    for kind, path in expected.items():
        assert resolve_endpoint_path(ProviderProtocol.OPENAI_COMPATIBLE, kind) == path

    with pytest.raises(DomainError) as excinfo:
        resolve_endpoint_path("anthropic-compatible", ModelKind.CHAT)  # type: ignore[arg-type]
    assert excinfo.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert excinfo.value.retryable is False
    assert any(d.type == "unsupported_protocol" for d in excinfo.value.details)

    with pytest.raises(DomainError) as excinfo2:
        resolve_endpoint_path(ProviderProtocol.OPENAI_COMPATIBLE, "audio")  # type: ignore[arg-type]
    assert excinfo2.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert any(d.type == "unsupported_protocol" for d in excinfo2.value.details)


def test_m03_func_embedding_and_rerank_payload_whitelist_model_injection() -> None:
    """M03-FUNC：Embedding/Reranker 外部载荷白名单过滤且 model 由画像强制注入。

    Embedding 仅保留 input/dimensions/encoding_format/user；Reranker 仅保留
    query/documents/top_n/return_documents/instruction/max_chunks_per_doc/
    rank_fields；凭据/覆盖字段与未知字段不进入外部载荷；external_model_id
    优先于 model。chat 族保持原有载荷字段并注入 model。
    """
    embed_profile = _make_embedding_profile(external_model_id="ext-embed-7")
    shaped = build_capability_payload(
        embed_profile,
        {
            "input": ["a", "b"],
            "dimensions": 4,
            "encoding_format": "float",
            "user": "u-1",
            "api_key": "leak",
            "base_url": "https://evil.test",
            "instruction": "not-for-embedding",
            "temperature": 0.2,
        },
    )
    assert shaped == {
        "input": ["a", "b"],
        "dimensions": 4,
        "encoding_format": "float",
        "user": "u-1",
        "model": "ext-embed-7",
    }
    assert "api_key" not in shaped and "base_url" not in shaped

    plain_embed = _make_embedding_profile(model="base-embed")
    assert EmbeddingApiAdapter().build_payload({"input": "x"}, plain_embed) == {
        "input": "x",
        "model": "base-embed",
    }

    rerank_profile = _make_reranker_profile(model="rerank-base")
    rerank_shaped = build_capability_payload(
        rerank_profile,
        {
            "query": "q",
            "documents": ["d0", "d1"],
            "top_n": 1,
            "return_documents": False,
            "instruction": "instr",
            "max_chunks_per_doc": 3,
            "rank_fields": ["text"],
            "unknown_field": "drop",
            "api_key": "leak",
            "model": "evil-override",
        },
    )
    assert rerank_shaped == {
        "query": "q",
        "documents": ["d0", "d1"],
        "top_n": 1,
        "return_documents": False,
        "instruction": "instr",
        "max_chunks_per_doc": 3,
        "rank_fields": ["text"],
        "model": "rerank-base",
    }
    assert RerankerApiAdapter().build_payload(
        {"query": "q", "documents": ["d0"]}, rerank_profile
    ) == {"query": "q", "documents": ["d0"], "model": "rerank-base"}

    chat_profile = _make_chat_profile(model="chat-base")
    chat_shaped = build_capability_payload(
        chat_profile,
        {"messages": [{"role": "user", "content": "hi"}], "temperature": 0.2},
    )
    assert chat_shaped == {
        "messages": [{"role": "user", "content": "hi"}],
        "temperature": 0.2,
        "model": "chat-base",
    }


# ---------------------------------------------------------------------------
# M03-FUNC：向量空间 meta 合同
# ---------------------------------------------------------------------------


def test_m03_func_embedding_metric_default_cosine_boundary() -> None:
    """M03-FUNC：Embedding 画像缺省 metric 归一 cosine，并进入同一 meta 口径。

    缺省 metric → embedding_metric == "cosine" 且 meta.metric == "cosine"；
    显式空白/大小写被 strip/lower；缺失 space 或 dimensions 时 meta 为 None
    （网关发送前 EMBED_SPACE_MISMATCH 拒绝，见下方用例）。
    """
    default = _make_embedding_profile(metric=None)
    assert default.embedding_metric == "cosine"
    meta = default.embedding_space_meta()
    assert meta is not None and meta.metric == "cosine"
    assert meta.space == "space-verify" and meta.dimensions == 4

    normalized = _make_embedding_profile(space="  spaced  ", metric=" Cosine ")
    assert normalized.embedding_space == "spaced"
    assert normalized.embedding_metric == "cosine"
    meta2 = normalized.embedding_space_meta()
    assert meta2 is not None and meta2.space == "spaced"

    assert _make_embedding_profile(space=None).embedding_space_meta() is None
    assert _make_embedding_profile(dims=None).embedding_space_meta() is None
    assert _make_embedding_profile(space=None, dims=None).embedding_space_meta() is None


@pytest.mark.parametrize(
    "updates",
    [
        pytest.param({"embedding_space": ""}, id="empty_space"),
        pytest.param({"embedding_space": "   "}, id="blank_space"),
        pytest.param({"embedding_metric": ""}, id="empty_metric"),
        pytest.param({"embedding_metric": "   "}, id="blank_metric"),
        pytest.param({"embedding_dimensions": 0}, id="dimensions_zero"),
        pytest.param({"embedding_dimensions": -4}, id="dimensions_negative"),
    ],
)
def test_m03_func_embedding_profile_invalid_meta_rejected(updates: dict) -> None:
    """M03-FUNC：Embedding 画像空 space/metric 或维度 <= 0 在构造期拒绝。

    冻结 08：embedding 要求维数 > 0 且绑定 space；非法元数据不得进入画像。
    """
    with pytest.raises(ValidationError):
        _clone_profile(_make_embedding_profile(), **updates)


@pytest.mark.parametrize(
    ("kind", "field_name", "field_value"),
    [
        pytest.param("chat", "embedding_space", "space-x", id="chat_space"),
        pytest.param("chat", "embedding_dimensions", 4, id="chat_dims"),
        pytest.param("chat", "embedding_metric", "cosine", id="chat_metric"),
        pytest.param("rerank", "embedding_space", "space-x", id="rerank_space"),
        pytest.param("rerank", "embedding_dimensions", 4, id="rerank_dims"),
        pytest.param("rerank", "embedding_metric", "cosine", id="rerank_metric"),
    ],
)
def test_m03_func_non_embedding_profile_cannot_forge_embedding_fields(
    kind: str, field_name: str, field_value: object
) -> None:
    """M03-FUNC：非 Embedding 画像不得伪造 embedding_space/dimensions/metric。

    冻结 08「其他不得假造」：CHAT 与 RERANKER 携带任一 embedding 字段须拒绝。
    """
    base = _make_chat_profile() if kind == "chat" else _make_reranker_profile()
    assert base.embedding_space_meta() is None
    with pytest.raises(ValidationError):
        _clone_profile(base, **{field_name: field_value})


def test_m03_func_embedding_space_meta_observed_revision_and_frozen_contract() -> None:
    """M03-FUNC：EmbeddingSpaceMeta 携带画像修订/观测供应商修订且合同封闭。

    profile_revision、model_revision、observed_provider_revision 必须回传；
    dimensions<=0 与额外字段被拒绝；模型冻结不可就地改写。
    """
    profile = _make_embedding_profile(observed_revision="prov-rev-2026-12")
    profile = _clone_profile(profile, revision=3, observed_provider_revision="prov-rev-9")
    meta = profile.embedding_space_meta()
    assert meta is not None
    assert meta.profile_id == profile.profile_id
    assert meta.profile_revision == 3
    assert meta.model_revision == "prov-rev-9"
    assert meta.observed_provider_revision == "prov-rev-9"
    assert meta.space == "space-verify" and meta.dimensions == 4 and meta.metric == "cosine"

    with pytest.raises(ValidationError):
        EmbeddingSpaceMeta(space="s", dimensions=0, metric="cosine")
    with pytest.raises(ValidationError):
        EmbeddingSpaceMeta(space="s", dimensions=4, metric="cosine", unexpected=1)
    with pytest.raises(ValidationError):
        meta.metric = "dot"  # 冻结模型不可变


def test_m03_func_capability_response_extends_base_without_changing_base_fields() -> None:
    """M03-FUNC：扩展响应字段由 CapabilityModelResponse 承载，基类字段集稳定。

    ModelResponse 字段集保持 WP-016 已验收的 17 个；CapabilityModelResponse
    以子类追加 embedding_space/rerank_indices/usage_source/price_revision/
    batch_size；RerankCandidate / RerankOutcome 必填与约束生效。
    """
    base_fields = {
        "response_id",
        "request_id",
        "profile_id",
        "model",
        "content",
        "structured",
        "vectors",
        "scores",
        "input_tokens",
        "output_tokens",
        "cost",
        "latency_ms",
        "finished_at",
        "partial",
        "finish_reason",
        "provider_request_id",
        "usage_status",
    }
    assert set(ModelResponse.model_fields) == base_fields
    assert issubclass(CapabilityModelResponse, ModelResponse)
    extra = set(CapabilityModelResponse.model_fields) - base_fields
    assert extra == {
        "embedding_space",
        "rerank_indices",
        "usage_source",
        "price_revision",
        "batch_size",
    }

    with pytest.raises(ValidationError):
        RerankCandidate(index=-1, score=0.5, score_source="rrf")
    with pytest.raises(ValidationError):
        RerankOutcome()  # type: ignore[call-arg]
    ok = RerankOutcome(
        source="rrf",
        degraded=True,
        rerank_required=False,
        candidates=(RerankCandidate(index=0, score=0.5, score_source="rrf"),),
    )
    assert ok.response is None and ok.degraded is True


# ---------------------------------------------------------------------------
# M03-FUNC：网关端到端响应合同 / price_revision / chat 回归
# ---------------------------------------------------------------------------


def test_m03_func_gateway_embedding_response_contract_fields() -> None:
    """M03-FUNC：网关 Embedding 响应为 CapabilityModelResponse 且字段契约齐备。

    校验 embedding_space/usage_source/price_revision/batch_size/usage_status 与
    vectors；chat 扩展字段为 None，不混淆能力。
    """
    profile = _make_embedding_profile()
    body = _embed_ok(
        [[0.1, 0.2, 0.3, 0.4]],
        indices=[0],
        usage={"prompt_tokens": 10},
    )
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    response = stack.gateway.invoke(stack.request(profile, {"input": "x"}))

    assert isinstance(response, CapabilityModelResponse)
    assert isinstance(response, ModelResponse)
    assert response.embedding_space is not None
    assert response.embedding_space.space == "space-verify"
    assert response.embedding_space.observed_provider_revision == "prov-rev-2026-12"
    assert response.usage_source == "provider"
    assert response.price_revision == 1
    assert response.batch_size == 1
    assert response.usage_status == "settled"
    assert response.vectors == [[0.1, 0.2, 0.3, 0.4]]
    assert response.content is None and response.structured is None
    assert response.scores is None and response.rerank_indices is None
    assert response.cost is not None and response.cost[1] == "CNY"
    assert Decimal(response.cost[0]) == Decimal("0.00002")


def test_m03_func_gateway_rerank_response_contract_fields() -> None:
    """M03-FUNC：网关 Reranker 响应字段契约（indices/scores 一一对应、无向量）。

    校验 scores/rerank_indices/batch_size/usage_source/price_revision；
    embedding_space 必须为 None（不得伪造向量空间）。
    """
    profile = _make_reranker_profile()
    body = _rerank_ok(
        [{"index": 1, "score": 0.9}, {"index": 0, "score": 0.2}],
        usage={"total_tokens": 20},
    )
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    response = stack.gateway.invoke(
        stack.request(
            profile, {"query": "q", "documents": ["d0", "d1"], "top_n": 2}
        )
    )

    assert isinstance(response, CapabilityModelResponse)
    assert response.rerank_indices == [1, 0]
    assert response.scores == [0.9, 0.2]
    assert response.embedding_space is None
    assert response.vectors is None
    assert response.batch_size == 2
    assert response.input_tokens == 20 and response.output_tokens == 0
    assert response.usage_source == "provider"
    assert response.price_revision == 1
    assert response.usage_status == "settled"
    assert Decimal(response.cost[0]) == Decimal("0.00004")


def test_m03_func_embedding_meta_incomplete_rejected_pre_send() -> None:
    """M03-FUNC：Embedding 画像缺 space/dimensions 时发送前 EMBED_SPACE_MISMATCH。

    画像可构造但 meta 不完整 → 网关零 HTTP、零预占、可诊断拒绝，不进入回退链。
    """
    incomplete = _make_embedding_profile(space=None, dims=None)
    stack = _build_offline_stack(
        [incomplete], lambda request: _json_reply(200, _embed_ok([[0.0] * 4]))
    )
    request = stack.request(incomplete, {"input": "x"})
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(
        excinfo.value, ErrorCode.EMBED_SPACE_MISMATCH, request, retryable=False
    )
    assert any(d.type == "embedding_meta_incomplete" for d in excinfo.value.details)
    assert stack.requests == []
    assert stack.rec.reservations == []
    assert stack.rec.egress_calls == 0


def test_m03_func_chat_and_json_schema_unchanged_through_gateway() -> None:
    """M03-FUNC：WP-016 chat 路径/结构化输出原行为不回归（同栈对照）。

    chat 请求仍走 /v1/chat/completions、model 由画像注入、content/usage 正常；
    json_schema 成功产出 structured；嵌入/Rerank 扩展字段不污染 chat 响应。
    """
    profile = _make_chat_profile(model="chat-a")
    body = {
        "model": "chat-a",
        "choices": [
            {"message": {"content": '{"answer": "ok"}'}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
    }
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    schema = {
        "type": "object",
        "required": ["answer"],
        "properties": {"answer": {"type": "string"}},
    }
    request = stack.request(
        profile,
        {"messages": [{"role": "user", "content": "hi"}], "temperature": 0.2},
        json_schema=schema,
    )
    response = stack.gateway.invoke(request)

    assert isinstance(response, CapabilityModelResponse)
    assert response.content == '{"answer": "ok"}'
    assert response.structured == {"answer": "ok"}
    assert response.embedding_space is None
    assert response.rerank_indices is None
    assert response.scores is None and response.vectors is None
    assert response.usage_source == "provider"
    assert response.input_tokens == 3 and response.output_tokens == 2
    assert response.usage_status == "settled"
    sent = stack.requests[0]
    assert sent.url.path == "/v1/chat/completions"
    payload = json.loads(sent.content)
    assert payload["model"] == "chat-a"
    assert payload["messages"] == [{"role": "user", "content": "hi"}]
    assert len(stack.rec.settles) == 1 and stack.rec.releases == []


def test_m03_func_chat_json_schema_violation_is_diagnostic_failure() -> None:
    """M03-FUNC：结构化输出违反 schema → MODEL_SCHEMA_INVALID，预留释放不结算。

    冻结 05：无法解析/不符合 schema 的输出明确失败，不产生假成功。
    """
    profile = _make_chat_profile()
    body = {
        "model": "chat-a",
        "choices": [{"message": {"content": '{"answer": 42}'}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
    }
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    schema = {
        "type": "object",
        "required": ["answer"],
        "properties": {"answer": {"type": "string"}},
    }
    request = stack.request(
        profile,
        {"messages": [{"role": "user", "content": "hi"}]},
        json_schema=schema,
    )
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(
        excinfo.value, ErrorCode.MODEL_SCHEMA_INVALID, request, retryable=False
    )
    assert len(stack.rec.reservations) == 1
    assert len(stack.rec.releases) == 1
    assert stack.rec.settles == []


def test_m03_func_price_revision_exact_lookup_contract() -> None:
    """M03-FUNC：价格按画像声明的 revision 精确匹配，未知 revision fail-closed。

    注册 rev1/rev2 后按 revision=1 读取仍是 rev1 价（不被最新版本替换）；
    未知 revision 抛 PRICE_UNKNOWN 不可重试。
    """
    now = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    profile = _make_embedding_profile(price_revision=1)
    registry = PriceRegistry(FrozenClock(now))
    for revision, price in ((1, "0.002"), (2, "0.004")):
        registry.register(
            PriceRevision(
                revision=revision,
                model_profile_id=profile.profile_id,
                currency="CNY",
                input_per_1k=Decimal(price),
                output_per_1k=Decimal("0"),
                effective_at=now,
            )
        )
    assert registry.revision(profile.profile_id, 1).input_per_1k == Decimal("0.002")
    assert registry.current(profile.profile_id).revision == 2
    with pytest.raises(DomainError) as excinfo:
        registry.revision(profile.profile_id, 99)
    assert excinfo.value.code == ErrorCode.PRICE_UNKNOWN
    assert excinfo.value.retryable is False


def test_m03_func_request_cannot_self_assert_identity_or_carry_model_override() -> None:
    """M03-FUNC：请求合同禁止自报 tenant/roles、凭据、端点与 model 覆盖字段。

    冻结 05「禁止请求中直接传 api key/base URL」：构造期 ValidationError。
    """
    profile = _make_embedding_profile()
    for key in ("api_key", "base_url", "model", "tenant_id", "roles"):
        with pytest.raises(ValidationError):
            ModelRequest(
                tenant_id=uuid4(),
                profile_id=profile.profile_id,
                kind=ModelKind.EMBEDDING,
                payload={"input": "x", key: "x"},
            )
    ok = ModelRequest(
        tenant_id=uuid4(),
        profile_id=profile.profile_id,
        kind=ModelKind.EMBEDDING,
        payload={"input": "x"},
    )
    assert ok.kind == ModelKind.EMBEDDING
    assert "api_key" not in ok.payload


def test_m03_func_httpx_adapter_uses_protocol_specific_path_for_both_kinds() -> None:
    """M03-FUNC：经真实 HttpxProviderAdapter 发送时按能力落到正确端点路径。

    两个独立栈分别抓取 URL：embedding → /v1/embeddings；reranker → /v1/rerank；
    且外部载荷均含由画像注入的 model。
    """
    embed_profile = _make_embedding_profile()
    embed_stack = _build_offline_stack(
        [embed_profile],
        lambda request: _json_reply(
            200, _embed_ok([[0.0, 0.0, 0.0, 0.0]], indices=[0], usage={"prompt_tokens": 5})
        ),
    )
    embed_stack.gateway.invoke(embed_stack.request(embed_profile, {"input": "x"}))
    assert embed_stack.requests[0].url.path == "/v1/embeddings"
    assert json.loads(embed_stack.requests[0].content)["model"] == embed_profile.model
    assert embed_stack.requests[0].method == "POST"

    rerank_profile = _make_reranker_profile()
    rerank_stack = _build_offline_stack(
        [rerank_profile],
        lambda request: _json_reply(
            200,
            _rerank_ok([{"index": 0, "score": 0.5}], usage={"total_tokens": 5}),
        ),
    )
    rerank_stack.gateway.invoke(
        rerank_stack.request(
            rerank_profile, {"query": "q", "documents": ["d0"], "top_n": 1}
        )
    )
    assert rerank_stack.requests[0].url.path == "/v1/rerank"
    assert json.loads(rerank_stack.requests[0].content)["model"] == rerank_profile.model
