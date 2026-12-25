"""DS-0034 STEP-034 WP-017 独立验证（OFFLINE 轨：TC-017-POS / TC-017-NEG）。

本文件由 A16 独立编写，不复跑/照抄 A09 自测断言；期望值取自冻结规格
（M03-R01/R02、05_MODEL_SECURITY_RELEASE、08_FIELDS_AND_RUNTIME_DEFAULTS、
execution/TEST_CASES.json 的 TC-017-*）。覆盖：两类外部 API 适配、向量空间
meta、维数/批量/重排校验、同空间回退与跨空间拒绝、受控 RRF 降级、
price_revision 精确计费与未知/过期 fail-closed、429/401/5xx/取消/中间尝试。

仅验证本地控制分支（MockTransport 作传输边界，无外网、无真实 provider、
无付费调用）；不代表 TC-017-MODEL-1（IN02 NOT_PROVIDED → BLOCKED）。
"""
import json
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from _wp017_verify_support import (
    NOW,
    _build_offline_stack,
    _embed_ok,
    _expected_error,
    _json_reply,
    _make_embedding_profile,
    _make_reranker_profile,
    _rerank_ok,
)
from pydantic import ValidationError

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    ModelKind,
    ModelProfile,
    ModelRequest,
    RoutePolicy,
)
from industrial_ai.platform.resources import PriceRegistry, PriceRevision
from industrial_ai.platform.security import DataLevel

pytestmark = pytest.mark.unit


class _ForcedChain:
    """测试替身路由：无视画像兼容性，强制返回给定的候选链。

    用于验证网关层「路由策略之外的第二道防线」是否真的拦截跨空间候选。
    """

    def __init__(self, chain: list[ModelProfile]) -> None:
        """保存强制返回的候选链（顺序即尝试顺序）。"""
        self._chain = list(chain)

    def route(self, request: ModelRequest) -> tuple[list[ModelProfile], str]:
        """返回预置链（不经过 RoutePolicy 兼容性判定）。

        参数:
            request: 模型请求（本替身不读取其内容）。
        返回:
            tuple: (预置候选链, 固定路由原因)。
        """
        return list(self._chain), "forced-for-verify"


def _embedding_handler(body: dict) -> httpx.Response:
    """返回 200 JSON 响应的 Embedding 处理器（离线固定响应）。"""
    return _json_reply(200, body)


# ---------------------------------------------------------------------------
# TC-017-POS：Embedding 正向协议 / 向量空间 meta / 批量顺序
# ---------------------------------------------------------------------------


def test_tc017_pos_embedding_meta_observed_revision_model_injection() -> None:
    """TC-017-POS：单条 Embedding 外部 API 正向、模型由画像注入、meta 回传修订。

    验证：POST /v1/embeddings；external_model_id 优先于 model 注入；
    响应 embedding_space 携带 space/dimensions/metric/profile_id/profile_revision/
    model_revision/observed_provider_revision；cost 由 usage 按价格版本 Decimal 计算；
    治理调用顺序为 外发→预算→预占→配额占用→结算→配额释放。
    """
    profile = _make_embedding_profile(
        external_model_id="prov-embed-v2",
        observed_revision="prov-rev-7",
    )
    body = _embed_ok(
        [[0.25, -0.5, 0.75, 1.0]],
        indices=[0],
        usage={"prompt_tokens": 10},
    )
    stack = _build_offline_stack([profile], lambda request: _embedding_handler(body))
    request = stack.request(
        profile,
        {"input": "验证文本", "user": "u-1", "encoding_format": "float"},
    )
    response = stack.gateway.invoke(request)
    assert response.vectors == [[0.25, -0.5, 0.75, 1.0]]
    assert response.scores is None and response.rerank_indices is None
    assert response.batch_size == 1
    assert response.usage_source == "provider"
    assert response.price_revision == 1
    assert response.input_tokens == 10 and response.output_tokens == 0
    assert response.cost is not None and response.cost[1] == "CNY"
    assert Decimal(response.cost[0]) == Decimal("0.00002")
    space = response.embedding_space
    assert space is not None
    assert space.model_dump(mode="json") == {
        "space": "space-verify",
        "dimensions": 4,
        "metric": "cosine",
        "profile_id": str(profile.profile_id),
        "profile_revision": 1,
        "model_revision": "prov-rev-7",
        "observed_provider_revision": "prov-rev-7",
    }
    # 请求路径/载荷：model 由画像注入且 external_model_id 优先，白名单外字段被过滤。
    assert len(stack.requests) == 1
    sent = stack.requests[0]
    assert sent.url.path == "/v1/embeddings"
    assert stack.last_sent() == {
        "input": "验证文本",
        "user": "u-1",
        "encoding_format": "float",
        "model": "prov-embed-v2",
    }
    assert sent.headers["Authorization"] == "Bearer ds0034-verify-synthetic-secret-not-real"
    # 生命周期顺序与次数不变量。
    assert stack.rec.calls == [
        "egress",
        "budget",
        "reserve",
        "quota_acquire",
        "settle",
        "quota_release",
    ]
    assert len(stack.rec.reservations) == 1
    assert len(stack.rec.settles) == 1
    assert stack.rec.settles[0].cost == response.cost
    assert stack.rec.releases == [] and stack.rec.pendings == []
    invokes = [a for a in stack.rec.audits if a[0] == "model_gateway.invoke"]
    assert invokes and invokes[-1][1] is True
    details = invokes[-1][3] or {}
    assert details["vector_space"] == space.model_dump(mode="json")
    assert details["price_revision"] == 1
    assert details["usage_source"] == "provider"
    assert details["input_tokens"] == 10 and details["output_tokens"] == 0


def test_tc017_pos_embedding_single_response_without_index_is_accepted() -> None:
    """TC-017-POS：单条请求响应缺 index 时按位置 0 兼容（批量仍必须给 index）。

    验证单条响应无 index 仍按原顺序返回向量，且 meta/结算正常。
    """
    profile = _make_embedding_profile()
    body = _embed_ok([[1.0, 2.0, 3.0, 4.0]], indices=None, usage={"prompt_tokens": 5})
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    response = stack.gateway.invoke(stack.request(profile, {"input": "单条"}))

    assert response.vectors == [[1.0, 2.0, 3.0, 4.0]]
    assert response.batch_size == 1
    assert response.embedding_space is not None
    assert response.embedding_space.space == "space-verify"
    assert len(stack.rec.settles) == 1
    assert Decimal(response.cost[0]) == Decimal("0.00001")


def test_tc017_pos_embedding_batch_permutation_restores_input_order() -> None:
    """TC-017-POS：批量 Embedding 以 data[].index 全排列映射恢复原始输入顺序。

    5 条输入、响应按打乱顺序 [3, 0, 4, 1, 2] 返回，向量须与输入下标对齐。
    """
    profile = _make_embedding_profile(max_batch=8)
    inputs = ["t0", "t1", "t2", "t3", "t4"]
    vectors = [[float(i)] * 4 for i in range(5)]
    indices = [3, 0, 4, 1, 2]
    body = _embed_ok(
        [vectors[i] for i in indices], indices=indices, usage={"prompt_tokens": 50}
    )
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    response = stack.gateway.invoke(stack.request(profile, {"input": inputs}))

    assert response.vectors == vectors
    assert response.batch_size == 5
    assert response.input_tokens == 50
    assert response.output_tokens == 0
    assert Decimal(response.cost[0]) == Decimal("0.0001")
    assert stack.last_sent()["input"] == inputs
    assert len(stack.rec.reservations) == 1 and len(stack.rec.settles) == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"max_batch": 8, "batch_limit": 3}, id="batch_limit_pinned"),
        pytest.param({"max_batch": 2, "batch_limit": None}, id="max_batch_size_fallback"),
    ],
)
def test_tc017_pos_embedding_batch_limit_precedence_and_exact_limit(
    kwargs: dict,
) -> None:
    """TC-017-POS：生效批量上限为 batch_limit ?? max_batch_size，恰达上限放行。

    验证 batch_limit 优先于 max_batch_size；未设 batch_limit 时回退
    max_batch_size；恰好等于上限的批量允许发送并返回全部向量。
    """
    profile = _make_embedding_profile(**kwargs)
    limit = profile.effective_batch_limit
    assert limit == (3 if kwargs.get("batch_limit") else 2)
    inputs = [f"item-{i}" for i in range(limit)]
    body = _embed_ok(
        [[float(i)] * 4 for i in range(limit)],
        indices=list(range(limit)),
        usage={"prompt_tokens": 30},
    )
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    response = stack.gateway.invoke(stack.request(profile, {"input": inputs}))

    assert len(response.vectors or []) == limit
    assert response.batch_size == limit
    assert len(stack.requests) == 1
    assert stack.last_sent()["input"] == inputs


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"max_batch": 8, "batch_limit": 3}, id="batch_limit_pinned"),
        pytest.param({"max_batch": 2, "batch_limit": None}, id="max_batch_size_fallback"),
    ],
)
def test_tc017_neg_embedding_batch_over_limit_rejected_pre_send(kwargs: dict) -> None:
    """TC-017-NEG：批量超过生效上限在发送前拒绝（DOC_LIMIT，零外发零预留）。

    验证 batch_limit 优先语义下超限同样拒绝：不进入外发判定/预占、无 HTTP。
    """
    profile = _make_embedding_profile(**kwargs)
    limit = profile.effective_batch_limit
    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(200, _embed_ok([[0.0] * 4]))
    )
    request = stack.request(
        profile, {"input": [f"x{i}" for i in range(limit + 1)]}
    )
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(excinfo.value, ErrorCode.DOC_LIMIT, request, retryable=False)
    assert stack.requests == []
    assert stack.rec.reservations == []
    assert stack.rec.egress_calls == 0
    assert stack.rec.settles == []
    assert any(
        d.type == "batch_limit" for d in excinfo.value.details
    ), "DOC_LIMIT 应携带 batch_limit 结构明细"


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing_input"),
        pytest.param({"input": ""}, id="empty_string"),
        pytest.param({"input": "   "}, id="blank_string"),
        pytest.param({"input": []}, id="empty_list"),
        pytest.param({"input": ["a", ""]}, id="blank_element"),
        pytest.param({"input": ["a", "  "]}, id="whitespace_element"),
        pytest.param({"input": [1]}, id="non_string_element"),
        pytest.param({"input": None}, id="none_input"),
        pytest.param({"input": 123}, id="int_input"),
    ],
)
def test_tc017_neg_embedding_bad_request_shape_rejected_pre_send(
    payload: dict,
) -> None:
    """TC-017-NEG：Embedding 请求形态非法（缺/空/非字符串）发送前可诊断拒绝。

    验证零 HTTP、零预占、零外发判定；错误为 PROVIDER_UNAVAILABLE 且携带结构明细。
    """
    profile = _make_embedding_profile()
    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(200, _embed_ok([[0.0] * 4]))
    )
    request = stack.request(profile, payload)
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(
        excinfo.value, ErrorCode.PROVIDER_UNAVAILABLE, request, retryable=False
    )
    assert any(d.type == "input" for d in excinfo.value.details)
    assert stack.requests == []
    assert stack.rec.reservations == []
    assert stack.rec.egress_calls == 0


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"input": "x", "dimensions": 4}, id="matching_dimensions"),
        pytest.param({"input": "x", "encoding_format": "float"}, id="float_encoding"),
    ],
)
def test_tc017_pos_embedding_request_dimensions_and_encoding_forwarded(
    payload: dict,
) -> None:
    """TC-017-POS：Embedding 合法可选参数（dimensions 一致/float 编码）透传。

    验证合法参数进入外部载荷，白名单外字段被过滤，model 仍由画像注入。
    """
    profile = _make_embedding_profile()
    body = _embed_ok([[0.1, 0.2, 0.3, 0.4]], indices=[0], usage={"prompt_tokens": 1})
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    response = stack.gateway.invoke(
        stack.request(profile, {**payload, "unexpected_field": "drop-me"})
    )

    assert response.vectors == [[0.1, 0.2, 0.3, 0.4]]
    sent = stack.last_sent()
    assert sent["model"] == "embed-a"
    assert "unexpected_field" not in sent
    for key, value in payload.items():
        assert sent[key] == value


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"input": "x", "dimensions": 3}, id="dimensions_mismatch"),
        pytest.param({"input": "x", "dimensions": True}, id="dimensions_bool"),
        pytest.param({"input": "x", "dimensions": "4"}, id="dimensions_str"),
        pytest.param({"input": "x", "encoding_format": "base64"}, id="encoding_base64"),
    ],
)
def test_tc017_neg_embedding_request_dimensions_or_encoding_rejected(
    payload: dict,
) -> None:
    """TC-017-NEG：请求 dimensions 与画像不一致/非整数、非 float 编码拒绝。

    验证发送前拒绝（零 HTTP 零预占），错误可诊断且不可重试。
    """
    profile = _make_embedding_profile()
    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(200, _embed_ok([[0.0] * 4]))
    )
    request = stack.request(profile, payload)
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(
        excinfo.value, ErrorCode.PROVIDER_UNAVAILABLE, request, retryable=False
    )
    assert any(
        d.type in ("dimensions", "encoding_format") for d in excinfo.value.details
    )
    assert stack.requests == []
    assert stack.rec.reservations == []


@pytest.mark.parametrize(
    "forbidden_key",
    ["api_key", "base_url", "api_endpoint", "tenant_id", "roles", "model"],
)
def test_tc017_neg_request_payload_credential_or_override_fields_rejected(
    forbidden_key: str,
) -> None:
    """TC-017-NEG：请求载荷禁止携带凭据/端点/身份自证/模型覆盖字段。

    构造 ModelRequest 即拒绝（ValidationError），不进入网关。
    """
    profile = _make_embedding_profile()
    with pytest.raises(ValidationError):
        ModelRequest(
            tenant_id=uuid4(),
            kind=ModelKind.EMBEDDING,
            profile_id=profile.profile_id,
            payload={"input": "x", forbidden_key: "evil-value"},
        )


# ---------------------------------------------------------------------------
# TC-017-NEG：Embedding 响应维数/条数/索引/非法响应矩阵
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("embedding", "expected_code", "detail_type"),
    [
        pytest.param([0.1, 0.2, 0.3], ErrorCode.EMBED_SPACE_MISMATCH,
                     "embedding_dimensions", id="dim3_too_short"),
        pytest.param([0.1, 0.2, 0.3, 0.4, 0.5], ErrorCode.EMBED_SPACE_MISMATCH,
                     "embedding_dimensions", id="dim5_too_long"),
        pytest.param([], ErrorCode.EMBED_SPACE_MISMATCH,
                     "embedding_dimensions", id="empty_vector"),
        pytest.param([0.1, float("nan"), 0.3, 0.4], ErrorCode.EMBED_SPACE_MISMATCH,
                     "embedding_value", id="nan"),
        pytest.param([0.1, float("inf"), 0.3, 0.4], ErrorCode.EMBED_SPACE_MISMATCH,
                     "embedding_value", id="inf"),
        pytest.param([0.1, float("-inf"), 0.3, 0.4], ErrorCode.EMBED_SPACE_MISMATCH,
                     "embedding_value", id="neg_inf"),
        pytest.param([0.1, True, 0.3, 0.4], ErrorCode.EMBED_SPACE_MISMATCH,
                     "embedding_value", id="bool"),
        pytest.param([0.1, "0.2", 0.3, 0.4], ErrorCode.EMBED_SPACE_MISMATCH,
                     "embedding_value", id="str"),
        pytest.param([0.1, None, 0.3, 0.4], ErrorCode.EMBED_SPACE_MISMATCH,
                     "embedding_value", id="none"),
        pytest.param("not-a-list", ErrorCode.MODEL_SCHEMA_INVALID,
                     "embedding_value", id="not_list"),
    ],
)
def test_tc017_neg_embedding_response_dimension_and_finite_matrix(
    embedding: object, expected_code: ErrorCode, detail_type: str
) -> None:
    """TC-017-NEG：向量维度不符/空向量/NaN/Inf/bool/非数值一律拒绝不假成功。

    逐例独立断言错误码、结构明细、可重试性、释放与零结算；不得返回 vectors。
    """
    profile = _make_embedding_profile()
    body = _embed_ok([embedding], indices=[0], usage={"prompt_tokens": 10})
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    request = stack.request(profile, {"input": "x"})
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(excinfo.value, expected_code, request, retryable=False)
    assert any(d.type == detail_type for d in excinfo.value.details), excinfo.value.details
    assert stack.requests != []
    assert len(stack.rec.reservations) == 1
    assert stack.rec.releases == stack.rec.reservations
    assert stack.rec.settles == []
    failed = [a for a in stack.rec.audits if a[0] == "model_gateway.invoke"]
    assert failed and failed[-1][1] is False


@pytest.mark.parametrize(
    "item",
    [
        pytest.param(["not", "object"], id="item_not_dict"),
        pytest.param({"index": 0}, id="missing_embedding"),
    ],
)
def test_tc017_neg_embedding_response_bad_item_structure_rejected(item: object) -> None:
    """TC-017-NEG：Embedding data 元素非对象或缺少 embedding 字段拒绝。

    验证非法响应结构 → MODEL_SCHEMA_INVALID，不可重试，释放未结算。
    """
    profile = _make_embedding_profile()
    body = {"model": "embed-a", "data": [item], "usage": {"prompt_tokens": 10}}
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    request = stack.request(profile, {"input": "x"})
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(
        excinfo.value, ErrorCode.MODEL_SCHEMA_INVALID, request, retryable=False
    )
    assert stack.rec.settles == []
    assert len(stack.rec.releases) == 1


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"model": "embed-a"}, id="data_missing"),
        pytest.param({"model": "embed-a", "data": []}, id="data_empty"),
        pytest.param({"model": "embed-a", "data": {"0": [0.1]}}, id="data_not_list"),
    ],
)
def test_tc017_neg_embedding_response_missing_or_empty_data_rejected(
    body: dict,
) -> None:
    """TC-017-NEG：Embedding 响应 data 缺失/为空/非列表 → MODEL_SCHEMA_INVALID。

    验证非法响应不产生假成功，预留释放且无回执结算。
    """
    profile = _make_embedding_profile()
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    request = stack.request(profile, {"input": "x"})
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(
        excinfo.value, ErrorCode.MODEL_SCHEMA_INVALID, request, retryable=False
    )
    assert stack.rec.settles == []
    assert len(stack.rec.releases) == 1


@pytest.mark.parametrize(
    ("data", "expected_code"),
    [
        pytest.param(
            [{"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]}],
            ErrorCode.EMBED_SPACE_MISMATCH,
            id="count_short",
        ),
        pytest.param(
            [
                {"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]},
                {"index": 1, "embedding": [0.1, 0.2, 0.3, 0.4]},
                {"index": 2, "embedding": [0.1, 0.2, 0.3, 0.4]},
            ],
            ErrorCode.EMBED_SPACE_MISMATCH,
            id="count_long",
        ),
        pytest.param(
            [
                {"embedding": [0.1, 0.2, 0.3, 0.4]},
                {"embedding": [0.5, 0.6, 0.7, 0.8]},
            ],
            ErrorCode.MODEL_SCHEMA_INVALID,
            id="batch_missing_index",
        ),
        pytest.param(
            [
                {"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]},
                {"embedding": [0.5, 0.6, 0.7, 0.8]},
            ],
            ErrorCode.MODEL_SCHEMA_INVALID,
            id="batch_partial_index",
        ),
        pytest.param(
            [
                {"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]},
                {"index": 0, "embedding": [0.5, 0.6, 0.7, 0.8]},
            ],
            ErrorCode.MODEL_SCHEMA_INVALID,
            id="duplicate_index",
        ),
        pytest.param(
            [
                {"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]},
                {"index": 2, "embedding": [0.5, 0.6, 0.7, 0.8]},
            ],
            ErrorCode.MODEL_SCHEMA_INVALID,
            id="index_out_of_range",
        ),
        pytest.param(
            [
                {"index": -1, "embedding": [0.1, 0.2, 0.3, 0.4]},
                {"index": 1, "embedding": [0.5, 0.6, 0.7, 0.8]},
            ],
            ErrorCode.MODEL_SCHEMA_INVALID,
            id="index_negative",
        ),
        pytest.param(
            [
                {"index": 0.0, "embedding": [0.1, 0.2, 0.3, 0.4]},
                {"index": 1.0, "embedding": [0.5, 0.6, 0.7, 0.8]},
            ],
            ErrorCode.MODEL_SCHEMA_INVALID,
            id="index_float",
        ),
        pytest.param(
            [
                {"index": True, "embedding": [0.1, 0.2, 0.3, 0.4]},
                {"index": 1, "embedding": [0.5, 0.6, 0.7, 0.8]},
            ],
            ErrorCode.MODEL_SCHEMA_INVALID,
            id="index_bool",
        ),
        pytest.param(
            [
                {"index": "0", "embedding": [0.1, 0.2, 0.3, 0.4]},
                {"index": "1", "embedding": [0.5, 0.6, 0.7, 0.8]},
            ],
            ErrorCode.MODEL_SCHEMA_INVALID,
            id="index_str",
        ),
    ],
)
def test_tc017_neg_embedding_response_count_and_index_matrix(
    data: list, expected_code: ErrorCode
) -> None:
    """TC-017-NEG：Embedding 条数不符与 index 缺失/重复/越界/非整数全部拒绝。

    以两条输入分别验证每类非法响应；均不结算、不返回 vectors。
    """
    profile = _make_embedding_profile()
    body = {"model": "embed-a", "data": data, "usage": {"prompt_tokens": 10}}
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    request = stack.request(profile, {"input": ["a", "b"]})
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(excinfo.value, expected_code, request, retryable=False)
    assert stack.rec.settles == []
    assert len(stack.rec.releases) == 1


# ---------------------------------------------------------------------------
# TC-017-POS / NEG：Reranker 正向与非法响应矩阵
# ---------------------------------------------------------------------------


def test_tc017_pos_reranker_top_n_order_alias_and_external_model() -> None:
    """TC-017-POS：Reranker /v1/rerank 正向、top_n 结果数、relevance_score 别名。

    4 文档 top_n=2，外部返回 index [3,1] 与 relevance_score 别名；响应保持
    外部顺序、scores/rerank_indices 一一对应，batch_size=文档数。
    """
    profile = _make_reranker_profile(model="rerank-a")
    results = [
        {"index": 3, "relevance_score": 0.9},
        {"index": 1, "score": 0.4},
    ]
    body = _rerank_ok(results, usage={"total_tokens": 20})
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    request = stack.request(
        profile,
        {
            "query": "故障诊断",
            "documents": ["d0", "d1", "d2", "d3"],
            "top_n": 2,
            "return_documents": False,
            "unrecognized_param": "dropped",
        },
    )
    response = stack.gateway.invoke(request)

    assert response.rerank_indices == [3, 1]
    assert response.scores == [0.9, 0.4]
    assert response.vectors is None
    assert response.batch_size == 4
    assert response.input_tokens == 20 and response.output_tokens == 0
    assert response.usage_source == "provider"
    assert response.price_revision == 1
    assert Decimal(response.cost[0]) == Decimal("0.00004")
    sent = stack.requests[0]
    assert sent.url.path == "/v1/rerank"
    assert stack.last_sent() == {
        "query": "故障诊断",
        "documents": ["d0", "d1", "d2", "d3"],
        "top_n": 2,
        "return_documents": False,
        "model": "rerank-a",
    }
    assert len(stack.rec.reservations) == 1 and len(stack.rec.settles) == 1
    invokes = [a for a in stack.rec.audits if a[0] == "model_gateway.invoke"]
    details = invokes[-1][3] or {}
    assert details["rerank_result_count"] == 2
    assert details["price_revision"] == 1


def test_tc017_pos_reranker_without_top_n_returns_all_documents() -> None:
    """TC-017-POS：未指定 top_n 时结果数量应为全部文档数（doc_count）。

    3 文档无 top_n，外部返回 3 条合法结果（乱序）时接受并保留外部顺序。
    """
    profile = _make_reranker_profile()
    results = [
        {"index": 2, "score": 0.8},
        {"index": 0, "score": 0.1},
        {"index": 1, "score": 0.5},
    ]
    body = _rerank_ok(results, usage={"total_tokens": 9})
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    request = stack.request(
        profile, {"query": "q", "documents": ["d0", "d1", "d2"]}
    )
    response = stack.gateway.invoke(request)

    assert response.rerank_indices == [2, 0, 1]
    assert response.scores == [0.8, 0.1, 0.5]
    assert "top_n" not in stack.last_sent()
    assert len(response.rerank_indices or []) == 3


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing_query"),
        pytest.param({"query": "", "documents": ["a"]}, id="empty_query"),
        pytest.param({"query": "   ", "documents": ["a"]}, id="blank_query"),
        pytest.param({"query": 123, "documents": ["a"]}, id="non_str_query"),
        pytest.param({"query": "q"}, id="missing_documents"),
        pytest.param({"query": "q", "documents": []}, id="empty_documents"),
        pytest.param({"query": "q", "documents": "abc"}, id="documents_not_list"),
        pytest.param({"query": "q", "documents": [1]}, id="non_str_document"),
        pytest.param({"query": "q", "documents": ["a"], "top_n": 0}, id="top_n_zero"),
        pytest.param({"query": "q", "documents": ["a"], "top_n": -1}, id="top_n_negative"),
        pytest.param({"query": "q", "documents": ["a"], "top_n": 2}, id="top_n_gt_docs"),
        pytest.param({"query": "q", "documents": ["a"], "top_n": True}, id="top_n_bool"),
        pytest.param({"query": "q", "documents": ["a"], "top_n": 1.5}, id="top_n_float"),
        pytest.param({"query": "q", "documents": ["a"], "top_n": "1"}, id="top_n_str"),
    ],
)
def test_tc017_neg_reranker_request_shape_rejected_pre_send(payload: dict) -> None:
    """TC-017-NEG：Reranker query/documents/top_n 形态非法发送前拒绝。

    验证零 HTTP、零外发判定、零预留，错误为 PROVIDER_UNAVAILABLE 不可重试。
    """
    profile = _make_reranker_profile()
    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(200, _rerank_ok([]))
    )
    request = stack.request(profile, payload)
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(
        excinfo.value, ErrorCode.PROVIDER_UNAVAILABLE, request, retryable=False
    )
    assert stack.requests == []
    assert stack.rec.reservations == []
    assert stack.rec.egress_calls == 0


def _rerank_invalid_case(body: dict, *, docs: int = 3, top_n: int | None = 3):
    """执行一次非法 Reranker 响应调用并返回 (请求, 栈, 捕获异常)。

    参数:
        body: 外部响应 JSON；docs: 文档数；top_n: 请求 top_n。
    返回:
        tuple: (request, stack, DomainError)。
    """
    profile = _make_reranker_profile()
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    payload: dict = {"query": "q", "documents": [f"d{i}" for i in range(docs)]}
    if top_n is not None:
        payload["top_n"] = top_n
    request = stack.request(profile, payload)
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)
    return request, stack, excinfo.value


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"model": "rerank-a"}, id="results_missing"),
        pytest.param({"model": "rerank-a", "results": []}, id="results_empty"),
        pytest.param({"model": "rerank-a", "results": "abc"}, id="results_not_list"),
        pytest.param(
            {"results": [1, 2, 3]}, id="items_not_objects"
        ),
        pytest.param(
            {"results": [{"index": 0}, {"index": 1}, {"index": 2}]},
            id="missing_score",
        ),
        pytest.param(
            {
                "results": [
                    {"index": 0, "score": None},
                    {"index": 1, "score": 0.2},
                    {"index": 2, "score": 0.3},
                ]
            },
            id="score_none",
        ),
        pytest.param(
            {
                "results": [
                    {"index": 0, "score": True},
                    {"index": 1, "score": 0.2},
                    {"index": 2, "score": 0.3},
                ]
            },
            id="score_bool",
        ),
        pytest.param(
            {
                "results": [
                    {"index": 0, "score": "0.5"},
                    {"index": 1, "score": 0.2},
                    {"index": 2, "score": 0.3},
                ]
            },
            id="score_str",
        ),
        pytest.param(
            {
                "results": [
                    {"index": 0, "score": float("nan")},
                    {"index": 1, "score": 0.2},
                    {"index": 2, "score": 0.3},
                ]
            },
            id="score_nan",
        ),
        pytest.param(
            {
                "results": [
                    {"index": 0, "score": float("inf")},
                    {"index": 1, "score": 0.2},
                    {"index": 2, "score": 0.3},
                ]
            },
            id="score_inf",
        ),
    ],
)
def test_tc017_neg_reranker_response_score_matrix_rejected(body: dict) -> None:
    """TC-017-NEG：重排 results 缺失/空/非对象、分数缺失/None/bool/str/NaN/Inf。

    逐例断言 MODEL_SCHEMA_INVALID、不可重试、无重排分数回传、释放未结算。
    """
    request, stack, exc = _rerank_invalid_case(body)
    _expected_error(exc, ErrorCode.MODEL_SCHEMA_INVALID, request, retryable=False)
    assert stack.rec.settles == []
    assert len(stack.rec.releases) == 1
    assert not any(a[0] == "model_gateway.invoke" and a[1] for a in stack.rec.audits)


@pytest.mark.parametrize(
    "results",
    [
        pytest.param(
            [{"index": 0, "score": 0.1}, {"score": 0.2}, {"index": 2, "score": 0.3}],
            id="index_missing",
        ),
        pytest.param(
            [{"index": True, "score": 0.1}, {"index": 1, "score": 0.2},
             {"index": 2, "score": 0.3}],
            id="index_bool",
        ),
        pytest.param(
            [{"index": 0.0, "score": 0.1}, {"index": 1.0, "score": 0.2},
             {"index": 2.0, "score": 0.3}],
            id="index_float",
        ),
        pytest.param(
            [{"index": "0", "score": 0.1}, {"index": "1", "score": 0.2},
             {"index": "2", "score": 0.3}],
            id="index_str",
        ),
        pytest.param(
            [{"index": -1, "score": 0.1}, {"index": 1, "score": 0.2},
             {"index": 2, "score": 0.3}],
            id="index_negative",
        ),
        pytest.param(
            [{"index": 0, "score": 0.1}, {"index": 1, "score": 0.2},
             {"index": 3, "score": 0.3}],
            id="index_out_of_range",
        ),
        pytest.param(
            [{"index": 0, "score": 0.1}, {"index": 0, "score": 0.2},
             {"index": 2, "score": 0.3}],
            id="index_duplicate",
        ),
        pytest.param(
            [{"index": 0, "score": 0.1}, {"index": 1, "score": 0.2}],
            id="count_too_few",
        ),
        pytest.param(
            [{"index": 0, "score": 0.1}, {"index": 1, "score": 0.2},
             {"index": 2, "score": 0.3}, {"index": 3, "score": 0.4}],
            id="count_too_many",
        ),
    ],
)
def test_tc017_neg_reranker_indices_and_count_matrix_rejected(results: list) -> None:
    """TC-017-NEG：重排 index 缺失/非整数/越界/重复与结果数量不符全部拒绝。

    逐例断言 MODEL_SCHEMA_INVALID；非法重排响应不得结算或回传分数。
    """
    body = {"model": "rerank-a", "results": results}
    request, stack, exc = _rerank_invalid_case(body)
    _expected_error(exc, ErrorCode.MODEL_SCHEMA_INVALID, request, retryable=False)
    assert stack.rec.settles == []
    assert len(stack.rec.releases) == 1


def test_tc017_neg_reranker_count_must_equal_min_top_n_and_docs() -> None:
    """TC-017-NEG：结果数量必须等于 min(top_n, doc_count)，多返/少返均拒绝。

    3 文档 top_n=2：返回 3 条（多于 top_n）拒绝；返回 1 条（少于 top_n）拒绝。
    """
    results3 = [{"index": i, "score": 0.1 * (i + 1)} for i in range(3)]
    request, stack, exc = _rerank_invalid_case(
        {"results": results3}, docs=3, top_n=2
    )
    _expected_error(exc, ErrorCode.MODEL_SCHEMA_INVALID, request, retryable=False)
    assert stack.rec.settles == []

    results1 = [{"index": 0, "score": 0.1}]
    request2, stack2, exc2 = _rerank_invalid_case(
        {"results": results1}, docs=3, top_n=2
    )
    _expected_error(exc2, ErrorCode.MODEL_SCHEMA_INVALID, request2, retryable=False)
    assert stack2.rec.settles == []

    # top_n 缺省时结果数不足 doc_count 同样拒绝。
    request3, stack3, exc3 = _rerank_invalid_case(
        {"results": results1}, docs=3, top_n=None
    )
    _expected_error(exc3, ErrorCode.MODEL_SCHEMA_INVALID, request3, retryable=False)
    assert stack3.rec.settles == []


# ---------------------------------------------------------------------------
# TC-017-POS / NEG：向量空间 meta、同空间回退、跨空间拒绝、网关双层防线
# ---------------------------------------------------------------------------


def test_tc017_pos_route_policy_embedding_space_triple_key() -> None:
    """TC-017-POS：Embedding 回退兼容仅同 space+dimensions+metric 三者一致。

    跨空间、跨维度、跨 metric、显式 fallback_refs 指向跨空间、meta 不完整
    均不进入路由链；同空间同维同metric 候选才进入。
    """
    primary = _make_embedding_profile(priority=10)
    same = _make_embedding_profile(priority=20, model="embed-b")
    cross_space = _make_embedding_profile(space="space-other", priority=1)
    cross_dims = _make_embedding_profile(dims=8, priority=2)
    cross_metric = _make_embedding_profile(metric="dot", priority=3)
    explicit_cross = _make_embedding_profile(space="space-explicit", priority=4)
    incomplete = _make_embedding_profile(space=None, dims=None, priority=5)
    other_kind = _make_reranker_profile(priority=1)
    primary = primary.model_copy(update={"fallback_refs": (explicit_cross.profile_id,)})
    profiles = [
        primary,
        same,
        cross_space,
        cross_dims,
        cross_metric,
        explicit_cross,
        incomplete,
        other_kind,
    ]
    stack = _build_offline_stack(
        profiles, lambda request: _json_reply(200, _embed_ok([[0.0] * 4]))
    )
    request = stack.request(primary, {"input": "x"})
    chain, reason = RoutePolicy(profiles).route(request)

    assert [p.profile_id for p in chain] == [primary.profile_id, same.profile_id]
    assert reason.startswith("explicit:")
    excluded = {
        cross_space.profile_id,
        cross_dims.profile_id,
        cross_metric.profile_id,
        explicit_cross.profile_id,
        incomplete.profile_id,
        other_kind.profile_id,
    }
    assert excluded.isdisjoint({p.profile_id for p in chain})


def test_tc017_pos_same_space_fallback_succeeds_and_audits_vector_space() -> None:
    """TC-017-POS：同空间候选在主模型 5xx 后接管，审计记录向量空间与来源。

    验证主模型失败→同空间备份被调用→返回备份画像的 meta；先释放再结算；
    回退审计 details 含 vector_space 与错误分类，不含跨空间候选。
    """
    primary = _make_embedding_profile(priority=10, model="embed-a")
    backup = _make_embedding_profile(priority=20, model="embed-b")
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """按模型名返回：embed-a 恒 500，embed-b 返回成功响应。"""
        body = json.loads(request.content)
        calls.append(body["model"])
        if body["model"] == "embed-a":
            return _json_reply(500, {"error": "temporary-down"})
        return _json_reply(
            200,
            _embed_ok([[2.0, 2.0, 2.0, 2.0]], indices=[0], usage={"prompt_tokens": 20}),
        )

    stack = _build_offline_stack([primary, backup], handler, max_retries=0)
    response = stack.gateway.invoke(stack.request(primary, {"input": "x"}))

    assert calls == ["embed-a", "embed-b"]
    assert response.embedding_space is not None
    assert response.embedding_space.profile_id == backup.profile_id
    assert response.embedding_space.space == "space-verify"
    assert response.vectors == [[2.0, 2.0, 2.0, 2.0]]
    assert len(stack.rec.reservations) == 2
    assert len(stack.rec.releases) == 1
    assert len(stack.rec.settles) == 1
    assert stack.rec.settles[0].profile_id == backup.profile_id
    fallback = [a for a in stack.rec.audits if a[0] == "model_gateway.fallback"]
    assert len(fallback) == 1 and fallback[0][1] is True
    details = fallback[0][3] or {}
    assert details["error"] == "PROVIDER_UNAVAILABLE"
    assert details["vector_space"]["space"] == "space-verify"
    assert details["vector_space"]["dimensions"] == 4
    assert details["vector_space"]["metric"] == "cosine"
    assert details["from"] == str(primary.profile_id)


@pytest.mark.parametrize(
    "candidate_kwargs",
    [
        pytest.param({"space": "space-other"}, id="cross_space"),
        pytest.param({"dims": 8}, id="cross_dimensions"),
        pytest.param({"metric": "dot"}, id="cross_metric"),
        pytest.param({"space": None, "dims": None}, id="meta_incomplete"),
    ],
)
def test_tc017_neg_gateway_blocks_forced_cross_space_fallback_chain(
    candidate_kwargs: dict,
) -> None:
    """TC-017-NEG：自定义路由绕过 RoutePolicy 时网关第二道防线拒绝跨空间回退。

    ForcedChain 返回 [primary, 非法候选]；primary 500 后网关必须抛
    EMBED_SPACE_MISMATCH，非法候选零 HTTP 调用、零结算。
    """
    primary = _make_embedding_profile(priority=10, model="embed-a")
    candidate = _make_embedding_profile(priority=20, model="embed-b", **candidate_kwargs)
    stack = _build_offline_stack(
        [primary, candidate],
        lambda request: _json_reply(500, {"error": "primary-down"}),
        max_retries=0,
        gateway_options={"route_policy": _ForcedChain([primary, candidate])},
    )
    request = stack.request(primary, {"input": "x"})
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(
        excinfo.value, ErrorCode.EMBED_SPACE_MISMATCH, request, retryable=False
    )
    assert any(
        d.type == "cross_space_fallback" for d in excinfo.value.details
    ), "跨空间拒绝必须携带 cross_space_fallback 明细"
    assert len(stack.requests) == 1, "非法候选不得被调用"
    assert json.loads(stack.requests[0].content)["model"] == "embed-a"
    assert stack.rec.settles == []
    assert len(stack.rec.releases) == 1


def test_tc017_neg_primary_failure_without_same_space_peer_does_not_substitute() -> None:
    """TC-017-NEG：主模型失败且无同空间候选时直接失败，不本地替换/不跨空间。

    路由链仅含主画像（跨空间候选被 RoutePolicy 排除）；失败后抛
    PROVIDER_UNAVAILABLE（可重试），零结算、释放预留、不返回伪造向量。
    """
    primary = _make_embedding_profile(priority=10, model="embed-a")
    cross_space = _make_embedding_profile(space="space-other", priority=1, model="embed-x")
    stack = _build_offline_stack(
        [primary, cross_space],
        lambda request: _json_reply(500, {"error": "down"}),
        max_retries=0,
    )
    request = stack.request(primary, {"input": "x"})
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(
        excinfo.value, ErrorCode.PROVIDER_UNAVAILABLE, request, retryable=True
    )
    assert len(stack.requests) == 1
    assert json.loads(stack.requests[0].content)["model"] == "embed-a"
    assert len(stack.rec.reservations) == 1
    assert len(stack.rec.releases) == 1
    assert stack.rec.settles == []


def test_tc017_neg_request_kind_mismatch_with_profile_rejected() -> None:
    """TC-017-NEG：请求能力与画像能力不匹配（RERANKER 请求走 Embedding 画像）拒绝。

    发送前拒绝 PROVIDER_UNAVAILABLE（不可重试），零 HTTP 零预占。
    """
    profile = _make_embedding_profile()
    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(200, _embed_ok([[0.0] * 4]))
    )
    request = stack.request(
        profile, {"query": "q", "documents": ["a"]}, kind=ModelKind.RERANKER
    )
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(
        excinfo.value, ErrorCode.PROVIDER_UNAVAILABLE, request, retryable=False
    )
    assert stack.requests == [] and stack.rec.reservations == []


# ---------------------------------------------------------------------------
# TC-017-POS / NEG：usage 估算、price_revision 精确计费、重试与取消
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "usage",
    [
        pytest.param(None, id="usage_absent"),
        pytest.param({}, id="usage_empty_dict"),
        pytest.param({"prompt_tokens": 0}, id="prompt_tokens_zero"),
        pytest.param({"prompt_tokens": True}, id="prompt_tokens_bool"),
        pytest.param({"prompt_tokens": "10"}, id="prompt_tokens_str"),
        pytest.param({"prompt_tokens": -3}, id="prompt_tokens_negative"),
        pytest.param({"prompt_tokens": 1.5}, id="prompt_tokens_float"),
        pytest.param({"total_tokens": 0}, id="total_tokens_zero"),
    ],
)
def test_tc017_pos_embedding_usage_missing_or_invalid_estimated_not_zero(
    usage: dict | None,
) -> None:
    """TC-017-POS：usage 缺失/非法/0 时按保守上界估算并标 estimated，绝不假 0。

    输入 "abcd" 估算 1 token；成本按画像价格 Decimal 计算（0.000002 CNY）；
    估算用量同样进入结算（settle 一次）。
    """
    profile = _make_embedding_profile()
    body = _embed_ok([[0.1, 0.2, 0.3, 0.4]], indices=[0])
    if usage is not None:
        body["usage"] = usage
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    response = stack.gateway.invoke(stack.request(profile, {"input": "abcd"}))

    assert response.usage_source == "estimated"
    assert response.input_tokens == 1
    assert response.output_tokens == 0
    assert response.cost is not None
    assert Decimal(response.cost[0]) == Decimal("0.000002")
    assert len(stack.rec.settles) == 1
    assert stack.rec.settles[0].usage_source == "estimated"
    invokes = [a for a in stack.rec.audits if a[0] == "model_gateway.invoke"]
    assert (invokes[-1][3] or {})["usage_source"] == "estimated"


def test_tc017_pos_embedding_cjk_estimate_upper_bound_differs_from_ascii() -> None:
    """TC-017-POS：保守估算对 CJK 与 ASCII 采用不同上界，且不少于 1。

    4 个 CJK 字符按冻结保守上界估算为 4 + 1 = 5 token（≥字符数，成本 0.00001 CNY，
    含至少 1 token 的保守余量）；ASCII "abcd" 估算 1 token。
    """
    profile = _make_embedding_profile()
    body = _embed_ok([[0.1, 0.2, 0.3, 0.4]], indices=[0])
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    cjk = stack.gateway.invoke(stack.request(profile, {"input": "一二三四"}))
    ascii_resp = stack.gateway.invoke(stack.request(profile, {"input": "abcd"}))

    assert cjk.input_tokens == 5 and cjk.usage_source == "estimated"
    assert cjk.input_tokens >= 4, "保守上界不得低于 CJK 字符数"
    assert Decimal(cjk.cost[0]) == Decimal("0.00001")
    assert ascii_resp.input_tokens == 1
    assert cjk.input_tokens > ascii_resp.input_tokens


@pytest.mark.parametrize(
    ("usage", "expected_tokens"),
    [
        pytest.param({"prompt_tokens": 30, "completion_tokens": 99}, 30,
                     id="prompt_tokens_first"),
        pytest.param({"input_tokens": 12}, 12, id="input_tokens"),
        pytest.param({"total_tokens": 7}, 7, id="total_tokens"),
        pytest.param({"prompt_tokens": 5, "input_tokens": 9}, 5,
                     id="prompt_tokens_precedence"),
    ],
)
def test_tc017_pos_embedding_provider_usage_keys_and_output_zero(
    usage: dict, expected_tokens: int
) -> None:
    """TC-017-POS：provider usage 合法时按约定键读取，Embedding 输出 token 恒 0。

    验证 prompt_tokens/input_tokens/total_tokens 优先级与 usage_source=provider。
    """
    profile = _make_embedding_profile()
    body = _embed_ok([[0.1, 0.2, 0.3, 0.4]], indices=[0], usage=usage)
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    response = stack.gateway.invoke(stack.request(profile, {"input": "x"}))

    assert response.input_tokens == expected_tokens
    assert response.output_tokens == 0
    assert response.usage_source == "provider"


def test_tc017_pos_price_revision_pinned_uses_profile_revision_not_latest() -> None:
    """TC-017-POS：画像 price_revision 精确计费，不被注册表更新后的新价格替换。

    同一画像注册 rev1(0.002) 与 rev2(0.004)；画像钉住 rev1；30 tokens 成本
    应为 rev1 的 0.00006 CNY 而非 rev2 的 0.00012 CNY；price_revision 回传 1。
    """
    profile = _make_embedding_profile(price_revision=1)
    registry = PriceRegistry(FrozenClock(NOW))
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile.profile_id,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0"),
            effective_at=NOW - timedelta(days=1),
        )
    )
    registry.register(
        PriceRevision(
            revision=2,
            model_profile_id=profile.profile_id,
            currency="CNY",
            input_per_1k=Decimal("0.004"),
            output_per_1k=Decimal("0"),
            effective_at=NOW,
        )
    )
    body = _embed_ok([[0.1, 0.2, 0.3, 0.4]], indices=[0], usage={"prompt_tokens": 30})
    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(200, body), prices=registry
    )
    response = stack.gateway.invoke(stack.request(profile, {"input": "x"}))

    assert response.price_revision == 1
    assert Decimal(response.cost[0]) == Decimal("0.00006")
    assert len(stack.rec.settles) == 1
    assert stack.rec.settles[0].price_revision == 1


@pytest.mark.parametrize(
    "price_setup",
    [
        pytest.param("unknown_profile", id="price_unregistered"),
        pytest.param("wrong_revision", id="price_revision_mismatch"),
        pytest.param("expired", id="price_expired"),
        pytest.param("not_yet_effective", id="price_not_yet_effective"),
    ],
)
@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_tc017_neg_price_unknown_or_expired_fail_closed_zero_outbound(
    price_setup: str, kind: str
) -> None:
    """TC-017-NEG：价格未知/修订错配/过期/未生效 → PRICE_UNKNOWN，零外发零预留。

    覆盖 Embedding 与 Reranker 两类画像：fail-closed 不产生付费调用。
    """
    profile = (
        _make_embedding_profile(price_revision=1)
        if kind == "embedding"
        else _make_reranker_profile(price_revision=1)
    )
    registry = PriceRegistry(FrozenClock(NOW))
    if price_setup == "wrong_revision":
        registry.register(
            PriceRevision(
                revision=2,
                model_profile_id=profile.profile_id,
                currency="CNY",
                input_per_1k=Decimal("0.002"),
                output_per_1k=Decimal("0"),
                effective_at=NOW - timedelta(days=1),
            )
        )
    elif price_setup == "expired":
        registry.register(
            PriceRevision(
                revision=1,
                model_profile_id=profile.profile_id,
                currency="CNY",
                input_per_1k=Decimal("0.002"),
                output_per_1k=Decimal("0"),
                effective_at=NOW - timedelta(days=1),
                expires_at=NOW,
            )
        )
    elif price_setup == "not_yet_effective":
        registry.register(
            PriceRevision(
                revision=1,
                model_profile_id=profile.profile_id,
                currency="CNY",
                input_per_1k=Decimal("0.002"),
                output_per_1k=Decimal("0"),
                effective_at=NOW + timedelta(hours=1),
            )
        )
    stack = _build_offline_stack(
        [profile],
        lambda request: _json_reply(200, _embed_ok([[0.0] * 4])),
        prices=registry,
    )
    payload = (
        {"input": "x"}
        if kind == "embedding"
        else {"query": "q", "documents": ["d0"]}
    )
    request = stack.request(profile, payload)
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    # PRICE_UNKNOWN 由 M02 PriceRegistry 直接抛出（纯 DomainError，无 correlation_id
    # details）——这是 WP-016 既有口径；本 WP 验证 fail-closed 终态：零外发/零预留。
    assert excinfo.value.code == ErrorCode.PRICE_UNKNOWN
    assert excinfo.value.retryable is False
    assert stack.requests == []
    assert stack.rec.reservations == []
    assert stack.rec.settles == []
    assert stack.rec.egress_calls == 0


def test_tc017_pos_retry_5xx_records_attempt_and_settles_once() -> None:
    """TC-017-POS：Embedding 5xx 有限重试仅结一次，中间 attempt 逐条登记。

    第 1 次 500 → 退避 0.2s → 第 2 次 200；保留同一预占，final 结算 1 次；
    attempt_records 含 (request_id, profile_id, 1, server_error)。
    """
    profile = _make_embedding_profile()
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """首次返回 500，其后返回带 usage 的合法响应。"""
        attempts.append(1)
        if len(attempts) == 1:
            return _json_reply(500, {"error": "temporary"})
        return _json_reply(
            200, _embed_ok([[0.1, 0.2, 0.3, 0.4]], indices=[0], usage={"prompt_tokens": 10})
        )

    stack = _build_offline_stack([profile], handler, max_retries=1)
    request = stack.request(profile, {"input": "x"})
    response = stack.gateway.invoke(request)

    assert len(stack.requests) == 2
    assert response.input_tokens == 10
    assert len(stack.rec.reservations) == 1
    assert len(stack.rec.settles) == 1
    assert stack.rec.releases == []
    assert stack.rec.attempts == [(1, "server_error")]
    assert stack.clock.sleeps == [0.2]
    records = stack.gateway.attempt_records()
    assert len(records) == 1
    assert records[0].request_id == request.request_id
    assert records[0].profile_id == profile.profile_id
    assert records[0].attempt_no == 1 and records[0].outcome == "server_error"


def test_tc017_neg_retry_429_respects_retry_after_and_is_bounded() -> None:
    """TC-017-NEG：429 尊重 Retry-After 并在 max_retries 上限耗尽后失败。

    首次 429(Retry-After: 1.5) 后成功 → 睡眠记录 1.5；
    持续 429(max_retries=2) → 恰 3 次请求、2 次 attempt、RATE_LIMIT 可重试、
    释放 1 次、零结算。
    """
    profile = _make_embedding_profile()
    calls: list[int] = []

    def flaky(request: httpx.Request) -> httpx.Response:
        """首次 429 带 Retry-After，之后返回合法响应。"""
        calls.append(1)
        if len(calls) == 1:
            return _json_reply(429, {"error": "slow down"}, headers={"Retry-After": "1.5"})
        return _json_reply(
            200, _embed_ok([[0.1, 0.2, 0.3, 0.4]], indices=[0], usage={"prompt_tokens": 10})
        )

    stack = _build_offline_stack([profile], flaky, max_retries=1)
    response = stack.gateway.invoke(stack.request(profile, {"input": "x"}))
    assert len(calls) == 2
    assert stack.clock.sleeps == [1.5]
    assert stack.rec.attempts == [(1, "rate_limit")]
    assert len(stack.rec.settles) == 1 and stack.rec.releases == []
    assert response.input_tokens == 10

    bounded = _build_offline_stack(
        [profile],
        lambda request: _json_reply(429, {"error": "slow"}, headers={"Retry-After": "2"}),
        max_retries=2,
    )
    request = bounded.request(profile, {"input": "x"})
    with pytest.raises(DomainError) as excinfo:
        bounded.gateway.invoke(request)
    _expected_error(excinfo.value, ErrorCode.RATE_LIMIT, request, retryable=True)
    assert len(bounded.requests) == 3
    assert bounded.rec.attempts == [(1, "rate_limit"), (2, "rate_limit")]
    assert bounded.clock.sleeps == [2.0, 2.0]
    assert len(bounded.rec.reservations) == 1
    assert len(bounded.rec.releases) == 1 and bounded.rec.settles == []


def test_tc017_neg_retry_after_beyond_cap_is_clamped() -> None:
    """TC-017-NEG：Retry-After 超出上限按上限封顶（不得无限退避）。

    配置 max_retry_after_seconds=3，Retry-After: 99999 → 睡眠恰为 3.0 后重试。
    """
    profile = _make_embedding_profile()
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """首次 429 带超大 Retry-After，之后返回合法响应。"""
        calls.append(1)
        if len(calls) == 1:
            return _json_reply(
                429, {"error": "slow"}, headers={"Retry-After": "99999"}
            )
        return _json_reply(
            200, _embed_ok([[0.1, 0.2, 0.3, 0.4]], indices=[0], usage={"prompt_tokens": 5})
        )

    stack = _build_offline_stack(
        [profile], handler, max_retries=1,
        adapter_options={"max_retry_after_seconds": 3.0},
    )
    stack.gateway.invoke(stack.request(profile, {"input": "x"}))
    assert stack.clock.sleeps == [3.0]


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_tc017_neg_401_403_never_retried_and_released(status: int, kind: str) -> None:
    """TC-017-NEG：401/403 鉴权/权限异常禁重试（两类能力一致），释放未用预留。

    即使 max_retries=2 也只发送 1 次；PROVIDER_AUTH 不可重试；零 attempt 登记。
    """
    profile = (
        _make_embedding_profile()
        if kind == "embedding"
        else _make_reranker_profile()
    )
    stack = _build_offline_stack(
        [profile],
        lambda request: _json_reply(status, {"error": "auth"}),
        max_retries=2,
    )
    payload = (
        {"input": "x"}
        if kind == "embedding"
        else {"query": "q", "documents": ["d0", "d1"]}
    )
    request = stack.request(profile, payload)
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(excinfo.value, ErrorCode.PROVIDER_AUTH, request, retryable=False)
    assert len(stack.requests) == 1
    assert stack.rec.attempts == []
    assert stack.clock.sleeps == []
    assert len(stack.rec.reservations) == 1
    assert len(stack.rec.releases) == 1
    assert stack.rec.settles == []


def test_tc017_neg_5xx_exhausted_released_and_attempts_recorded() -> None:
    """TC-017-NEG：5xx 持续失败耗尽重试 → 可重试 PROVIDER_UNAVAILABLE，释放预留。

    max_retries=2 → 恰 3 次请求，登记 2 个被放弃的 server_error attempt，
    预留释放 1 次、零结算、无假成功。
    """
    profile = _make_embedding_profile()
    stack = _build_offline_stack(
        [profile],
        lambda request: _json_reply(503, {"error": "down"}),
        max_retries=2,
    )
    request = stack.request(profile, {"input": "x"})
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(excinfo.value, ErrorCode.PROVIDER_UNAVAILABLE, request, retryable=True)
    assert len(stack.requests) == 3
    assert stack.rec.attempts == [(1, "server_error"), (2, "server_error")]
    assert len(stack.rec.reservations) == 1
    assert len(stack.rec.releases) == 1
    assert stack.rec.settles == []
    invokes = [a for a in stack.rec.audits if a[0] == "model_gateway.invoke"]
    assert invokes and invokes[-1][1] is False


def test_tc017_neg_cancel_maps_to_pending_not_fake_zero_cost() -> None:
    """TC-017-NEG：取消探针触发 EFFECT_UNKNOWN → PENDING 对账，绝不假 0。

    取消发生在发送前 → 无 HTTP、不释放、不结算；预算转 PENDING 一次。
    """
    profile = _make_embedding_profile()
    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(200, _embed_ok([[0.0] * 4]))
    )
    request = stack.request(profile, {"input": "x"})
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request, should_cancel=lambda: True)

    _expected_error(excinfo.value, ErrorCode.EFFECT_UNKNOWN, request, retryable=False)
    assert stack.requests == []
    assert len(stack.rec.reservations) == 1
    assert len(stack.rec.pendings) == 1
    assert stack.rec.pendings[0][0] is stack.rec.reservations[0]
    assert stack.rec.releases == [] and stack.rec.settles == []
    assert stack.rec.calls == [
        "egress",
        "budget",
        "reserve",
        "quota_acquire",
        "pending",
        "quota_release",
    ]


# ---------------------------------------------------------------------------
# TC-017-POS / NEG：rerank_with_degradation 的阻塞 / 降级 / 治理不掩盖
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "expected_code"),
    [
        pytest.param("server_error", ErrorCode.PROVIDER_UNAVAILABLE, id="http_500"),
        pytest.param("auth", ErrorCode.PROVIDER_AUTH, id="http_401"),
        pytest.param("rate_limit", ErrorCode.RATE_LIMIT, id="http_429"),
        pytest.param("dup_index", ErrorCode.MODEL_SCHEMA_INVALID, id="bad_rerank_index"),
    ],
)
def test_tc017_neg_rerank_required_blocks_any_failure_with_audit(
    failure: str, expected_code: ErrorCode
) -> None:
    """TC-017-NEG：rerank_required=True 任何外部失败阻塞并审计 rerank_blocked。

    逐类失败：即使提供合法 RRF 分也绝不降级；无 rerank_degraded、零结算、
    预留释放、不返回任何伪造分数。
    """
    profile = _make_reranker_profile()

    def handler(request: httpx.Request) -> httpx.Response:
        """按 failure 类别返回对应失败/非法重排响应。"""
        if failure == "server_error":
            return _json_reply(500, {"error": "down"})
        if failure == "auth":
            return _json_reply(401, {"error": "auth"})
        if failure == "rate_limit":
            return _json_reply(429, {"error": "slow"})
        return _json_reply(
            200,
            _rerank_ok(
                [{"index": 0, "score": 0.5}, {"index": 0, "score": 0.4}],
                usage={"total_tokens": 5},
            ),
        )

    stack = _build_offline_stack([profile], handler, max_retries=0)
    request = stack.request(
        profile, {"query": "q", "documents": ["d0", "d1", "d2"], "top_n": 2}
    )
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.rerank_with_degradation(
            request, rrf_scores=[0.3, 0.2, 0.1], rerank_required=True
        )

    _expected_error(excinfo.value, expected_code, request, retryable=(
        expected_code in (ErrorCode.PROVIDER_UNAVAILABLE, ErrorCode.RATE_LIMIT)
    ))
    actions = [a[0] for a in stack.rec.audits]
    assert "model_gateway.rerank_blocked" in actions
    assert "model_gateway.rerank_degraded" not in actions
    blocked = [a for a in stack.rec.audits if a[0] == "model_gateway.rerank_blocked"]
    assert blocked[-1][1] is False
    details = blocked[-1][3] or {}
    assert details["error"] == expected_code.value
    assert details["rerank_required"] is True
    assert details["source"] == "none"
    assert len(stack.rec.reservations) == 1
    assert len(stack.rec.releases) == 1
    assert stack.rec.settles == []


def test_tc017_pos_rerank_optional_degrades_to_existing_rrf_marked() -> None:
    """TC-017-POS：可选重排失败且 RRF 分合法时降级，来源/分数来源必须显式标记。

    outcome: degraded=True、source=rrf、response=None、candidates.score_source=rrf；
    审计 rerank_degraded 含 source/score_source/error；无任何伪造 rerank 分。
    """
    profile = _make_reranker_profile()
    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(500, {"error": "down"}), max_retries=0
    )
    request = stack.request(
        profile, {"query": "q", "documents": ["d0", "d1", "d2"], "top_n": 2}
    )
    outcome = stack.gateway.rerank_with_degradation(
        request, rrf_scores=[0.7, 0.2, 0.1], rerank_required=False
    )

    assert outcome.degraded is True
    assert outcome.source == "rrf"
    assert outcome.response is None
    assert outcome.rerank_required is False
    assert outcome.error_code == "PROVIDER_UNAVAILABLE"
    assert outcome.degradation_reason == "PROVIDER_UNAVAILABLE"
    assert [(c.index, c.score, c.score_source) for c in outcome.candidates] == [
        (0, 0.7, "rrf"),
        (1, 0.2, "rrf"),
        (2, 0.1, "rrf"),
    ]
    actions = [a[0] for a in stack.rec.audits]
    assert "model_gateway.rerank_degraded" in actions
    assert "model_gateway.rerank_blocked" not in actions
    degraded = [a for a in stack.rec.audits if a[0] == "model_gateway.rerank_degraded"]
    assert degraded[-1][1] is True
    details = degraded[-1][3] or {}
    assert details["source"] == "rrf"
    assert details["score_source"] == "rrf"
    assert details["error"] == "PROVIDER_UNAVAILABLE"
    assert details["candidate_count"] == 3
    assert details["rerank_required"] is False
    assert len(stack.rec.reservations) == 1
    assert len(stack.rec.releases) == 1 and stack.rec.settles == []


def test_tc017_pos_rerank_optional_success_sourced_from_reranker() -> None:
    """TC-017-POS：可选重排成功时来源为 reranker，候选分数来源为 reranker。

    验证成功路径不误标降级：degraded=False、source=reranker、response 非空、
    候选 index/score 与外部结果顺序一致。
    """
    profile = _make_reranker_profile()
    body = _rerank_ok(
        [{"index": 2, "score": 0.8}, {"index": 0, "score": 0.1}],
        usage={"total_tokens": 12},
    )
    stack = _build_offline_stack([profile], lambda request: _json_reply(200, body))
    request = stack.request(
        profile, {"query": "q", "documents": ["d0", "d1", "d2"], "top_n": 2}
    )
    outcome = stack.gateway.rerank_with_degradation(
        request, rrf_scores=[0.7, 0.2, 0.1], rerank_required=False
    )

    assert outcome.degraded is False
    assert outcome.source == "reranker"
    assert outcome.response is not None
    assert outcome.error_code is None
    assert [(c.index, c.score, c.score_source) for c in outcome.candidates] == [
        (2, 0.8, "reranker"),
        (0, 0.1, "reranker"),
    ]
    assert len(stack.rec.settles) == 1 and stack.rec.releases == []


@pytest.mark.parametrize(
    ("rrf_scores", "expected_code"),
    [
        pytest.param(None, ErrorCode.PROVIDER_UNAVAILABLE, id="no_rrf_scores"),
        pytest.param([0.5], ErrorCode.MODEL_SCHEMA_INVALID, id="rrf_length_mismatch"),
        pytest.param([0.5, float("nan"), 0.1], ErrorCode.MODEL_SCHEMA_INVALID,
                     id="rrf_nan"),
        pytest.param([0.5, float("inf"), 0.1], ErrorCode.MODEL_SCHEMA_INVALID,
                     id="rrf_inf"),
        pytest.param([0.5, True, 0.1], ErrorCode.MODEL_SCHEMA_INVALID, id="rrf_bool"),
        pytest.param([0.5, "0.2", 0.1], ErrorCode.MODEL_SCHEMA_INVALID, id="rrf_str"),
        pytest.param([0.5, None, 0.1], ErrorCode.MODEL_SCHEMA_INVALID, id="rrf_none"),
    ],
)
def test_tc017_neg_rrf_degradation_rejects_missing_or_invalid_scores(
    rrf_scores: list | None, expected_code: ErrorCode
) -> None:
    """TC-017-NEG：无 RRF 分或 RRF 分等长/有限/数值非法时不得降级成功。

    外部失败后：无分 → 原错误上抛；非法分 → MODEL_SCHEMA_INVALID；
    均不产生 rerank_degraded 审计与降级结果。
    """
    profile = _make_reranker_profile()
    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(500, {"error": "down"}), max_retries=0
    )
    request = stack.request(
        profile, {"query": "q", "documents": ["d0", "d1", "d2"], "top_n": 2}
    )
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.rerank_with_degradation(
            request, rrf_scores=rrf_scores, rerank_required=False
        )

    assert excinfo.value.code == expected_code, excinfo.value.message
    # 无 RRF 分时原样上抛外部失败（可重试）；RRF 分非法时为不可重试 schema 错误。
    assert excinfo.value.retryable is (
        expected_code == ErrorCode.PROVIDER_UNAVAILABLE
    )
    assert all(a[0] != "model_gateway.rerank_degraded" for a in stack.rec.audits)
    assert stack.rec.settles == []
    assert len(stack.rec.releases) == 1


@pytest.mark.parametrize(
    ("deny", "expected_code"),
    [
        pytest.param("egress", ErrorCode.EGRESS_DENIED, id="egress_denied"),
        pytest.param("budget", ErrorCode.PRICE_UNKNOWN, id="price_unknown"),
        pytest.param("budget_quota", ErrorCode.QUOTA_EXCEEDED, id="quota_exceeded"),
        pytest.param("data_level", ErrorCode.DATA_RESTRICTED, id="data_restricted"),
    ],
)
def test_tc017_neg_governance_denial_never_masked_as_rrf_degradation(
    deny: str, expected_code: ErrorCode
) -> None:
    """TC-017-NEG：治理/外发/预算/分级拒绝不得被 RRF 降级掩盖为成功。

    rerank_required=False 且提供合法 RRF 分仍必须抛出原治理错误、无降级审计、
    零 HTTP、零结算。
    """
    profile = _make_reranker_profile()

    def deny_with(code: ErrorCode):
        """构造抛出指定领域错误的治理判定函数。"""
        def checker(request: ModelRequest, current: ModelProfile) -> None:
            """按指定错误码拒绝。"""
            raise DomainError(code, "denied-by-verify", retryable=False)

        return checker

    egress_checker = deny_with(ErrorCode.EGRESS_DENIED) if deny == "egress" else None
    budget_checker = (
        deny_with(expected_code) if deny in ("budget", "budget_quota") else None
    )
    stack = _build_offline_stack(
        [profile],
        lambda request: _json_reply(500, {"error": "down"}),
        max_retries=0,
        egress_checker=egress_checker,
        budget_checker=budget_checker,
    )
    request = stack.request(
        profile,
        {"query": "q", "documents": ["d0", "d1", "d2"], "top_n": 2},
        data_level=DataLevel.D4_PROHIBITED if deny == "data_level" else DataLevel.D2_INTERNAL,
    )
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.rerank_with_degradation(
            request, rrf_scores=[0.3, 0.2, 0.1], rerank_required=False
        )

    assert excinfo.value.code == expected_code, excinfo.value.message
    assert stack.requests == []
    assert stack.rec.reservations == []
    assert stack.rec.settles == []
    assert all(a[0] != "model_gateway.rerank_degraded" for a in stack.rec.audits)


def test_tc017_neg_invalid_rerank_request_never_degrades_to_success() -> None:
    """TC-017-NEG：请求本身非法（top_n 越界）先预校验，不得落入 RRF 假成功。

    提供合法 RRF 分与 rerank_required=False 仍应抛 PROVIDER_UNAVAILABLE；
    零 HTTP、零预留、无降级审计。
    """
    profile = _make_reranker_profile()
    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(500, {"error": "down"})
    )
    request = stack.request(
        profile, {"query": "q", "documents": ["d0", "d1", "d2"], "top_n": 99}
    )
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.rerank_with_degradation(
            request, rrf_scores=[0.3, 0.2, 0.1], rerank_required=False
        )

    _expected_error(
        excinfo.value, ErrorCode.PROVIDER_UNAVAILABLE, request, retryable=False
    )
    assert stack.requests == []
    assert stack.rec.reservations == []
    assert all(a[0] != "model_gateway.rerank_degraded" for a in stack.rec.audits)
