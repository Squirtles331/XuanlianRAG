"""DS-0031 STEP-033 WP-017 单元测试：Embedding/Reranker 外部适配与校验闭环。

覆盖 TC-017-POS / TC-017-NEG（OFFLINE 轨）核心控制分支：
- 两类外部 API 的请求/响应协议形状（MockTransport 复用真实 httpx 协议栈）；
- Embedding 单条/批量、data[].index 对齐与原始顺序恢复、维数/有限值/条数校验；
- Reranker query+documents+top_n、索引唯一/范围/数量/分数有限性校验；
- 向量空间 meta（space/dimensions/metric）回传与同空间回退、跨空间拒绝；
- usage 缺失按保守上界估算（绝不假 0），价格 revision 精确计费；
- 重排失败在允许时按既有 RRF 融合分受控降级（来源/分数来源显式标记），
  关键业务需要 rerank 时阻塞；不真实外发、不依赖真实网络。
"""
import json
import math
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from _wp016_helpers import make_test_guard

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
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

pytestmark = pytest.mark.unit

TENANT = uuid4()
NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
_KEY = "sk-wp017-unit-test"


class _Clock:
    """固定单调时钟（睡眠推进时间并记录，不依赖真实墙钟）。"""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        """返回当前固定单调秒数。"""
        return self.now

    def sleep(self, seconds: float) -> None:
        """记录并推进睡眠秒数（不发真实等待）。

        参数: seconds: float。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        self.sleeps.append(seconds)
        self.now += seconds


class _Recorder:
    """治理端口调用记录器（验证前置判定/预占/结算/释放/对账/审计顺序）。"""

    def __init__(self) -> None:
        self.egress = 0
        self.budget = 0
        self.reservations: list[object] = []
        self.settles: list[object] = []
        self.releases: list[object] = []
        self.pendings: list[object] = []
        self.attempts: list[tuple[int, str]] = []
        self.audits: list[tuple[str, bool, str, dict | None]] = []

    def reserve(self, request: ModelRequest, profile: ModelProfile) -> object:
        """登记一次最坏费用预占并返回预留对象。

        参数: request/profile: 模型请求与画像；返回: 预留对象。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        reservation = object()
        self.reservations.append(reservation)
        return reservation

    def settle(self, request, profile, reservation, response) -> None:
        """登记一次实际用量结算。

        参数: request, profile, reservation, response。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        self.settles.append(response)

    def release(self, request, profile, reservation) -> None:
        """登记一次失败释放。

        参数: request, profile, reservation。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        self.releases.append(reservation)

    def pending(self, request, profile, reservation, reason) -> None:
        """登记一次未知费用 PENDING 对账。

        参数: request, profile, reservation, reason。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        self.pendings.append((reservation, reason))

    def attempt(self, request, profile, reservation, attempt_no, outcome) -> None:
        """登记一次被放弃的中间尝试。

        参数: request/profile/reservation/attempt_no/outcome。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        self.attempts.append((attempt_no, outcome))

    def audit(self, action, allowed, reason, details, request) -> None:
        """登记一次脱敏审计事件。

        参数: action/allowed/reason/details/request。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        self.audits.append((action, allowed, reason, details))

    def policy(self, *, egress_checker=None, budget_checker=None) -> GatewayPolicyPort:
        """装配记录型治理端口（可选注入外发/预算拒绝判定）。

        参数: egress_checker/budget_checker；返回: 治理端口。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return GatewayPolicyPort(
            egress_checker=egress_checker or self._ok_egress,
            budget_checker=budget_checker or self._ok_budget,
            reserve=self.reserve,
            settle=self.settle,
            release=self.release,
            settle_pending=self.pending,
            audit=self.audit,
            record_attempt=self.attempt,
        )

    def _ok_egress(self, request, profile) -> None:
        """放行外发并计数。"""
        self.egress += 1

    def _ok_budget(self, request, profile) -> None:
        """放行预算并计数。"""
        self.budget += 1


def _profile_embedding(
    pid=None,
    *,
    space="space-a",
    dims=4,
    metric="cosine",
    max_batch=3,
    max_input=100,
    priority=10,
    model="embed-a",
    fallback_refs=(),
):
    """构造 Embedding 画像（空间/维度/度量/批量可配置）。"""
    return ModelProfile(
        profile_id=pid or uuid4(),
        kind=ModelKind.EMBEDDING,
        provider="emb",
        model=model,
        api_endpoint="https://llm.test/v1",
        embedding_space=space,
        embedding_dimensions=dims,
        embedding_metric=metric,
        max_batch_size=max_batch,
        max_input_tokens=max_input,
        price_revision=1,
        priority=priority,
        fallback_refs=fallback_refs,
    )


def _profile_rerank(
    pid=None,
    *,
    max_batch=4,
    max_input=100,
    model="rerank-a",
    priority=10,
    fallback_refs=(),
):
    """构造 Reranker 画像（批量/窗口/优先级可配置）。"""
    return ModelProfile(
        profile_id=pid or uuid4(),
        kind=ModelKind.RERANKER,
        provider="rr",
        model=model,
        api_endpoint="https://llm.test/v1",
        max_batch_size=max_batch,
        max_input_tokens=max_input,
        price_revision=1,
        priority=priority,
        fallback_refs=fallback_refs,
    )


def _prices_for(*profiles: ModelProfile, input_per_1k="0.002") -> PriceRegistry:
    """为给定画像注册有效 CNY 价格 revision（测试计费口径）。"""
    registry = PriceRegistry(FrozenClock(NOW))
    for profile in profiles:
        registry.register(
            PriceRevision(
                revision=profile.price_revision,
                model_profile_id=profile.profile_id,
                currency="CNY",
                input_per_1k=Decimal(input_per_1k),
                output_per_1k=Decimal("0"),
                effective_at=NOW,
            )
        )
    return registry


class _Case:
    """测试栈：记录型治理端口 + 真实 httpx 协议栈（MockTransport 无外网）。"""

    def __init__(
        self,
        profiles,
        handler,
        *,
        prices=None,
        policy=None,
        adapter_kwargs=None,
        gateway_kwargs=None,
        egress_checker=None,
        budget_checker=None,
    ) -> None:
        self.clock = _Clock()
        self.rec = _Recorder()
        self.requests: list[httpx.Request] = []
        self.profiles = list(profiles)
        self.prices = prices if prices is not None else _prices_for(*profiles)

        def counting(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return handler(request)

        adapter = HttpxProviderAdapter(
            SecretProvider(lambda ref: _KEY if ref else None),
            transport=httpx.MockTransport(counting),
            clock=self.clock,
            sleep_fn=self.clock.sleep,
            jitter=lambda: 0.0,
            egress_guard=make_test_guard(),
            **(adapter_kwargs or {}),
        )
        gateway_options: dict = {
            "route_policy": RoutePolicy(self.profiles),
            "clock": self.clock,
            "now_fn": lambda: NOW,
            "sleep_fn": self.clock.sleep,
            "egress_guard": make_test_guard(),
        }
        gateway_options.update(gateway_kwargs or {})
        self.gateway = ModelGateway(
            adapter,
            self.profiles,
            self.prices,
            policy
            or self.rec.policy(
                egress_checker=egress_checker, budget_checker=budget_checker
            ),
            SecretProvider(lambda ref: _KEY),
            **gateway_options,
        )

    def request(self, profile: ModelProfile, payload: dict, **overrides) -> ModelRequest:
        """构造指向指定画像的模型请求（租户固定）。

        参数: profile/payload；返回: 模型请求。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        base = dict(
            tenant_id=TENANT,
            profile_id=profile.profile_id,
            kind=profile.kind,
            payload=payload,
        )
        base.update(overrides)
        return ModelRequest(**base)


def _embed_ok(vectors, *, indices=None, usage=None, model="embed-a"):
    """构造 Embedding 成功响应 JSON（向量/索引/usage 可配置）。"""
    data = []
    for position, vector in enumerate(vectors):
        item = {"embedding": vector}
        if indices is not None:
            item["index"] = indices[position]
        data.append(item)
    body = {"model": model, "data": data}
    if usage is not None:
        body["usage"] = usage
    return body


def _json_response(body: dict) -> httpx.Response:
    """构造允许 NaN/Inf 的原始 JSON 响应（验证非有限值拒绝路径）。"""
    content = json.dumps(body, allow_nan=True, ensure_ascii=False).encode("utf-8")
    return httpx.Response(
        200, content=content, headers={"content-type": "application/json"}
    )


def _rerank_result(results, *, model="rerank-a"):
    """构造 Reranker 成功响应 JSON（仅含 results）。"""
    return {"model": model, "results": results}


def test_embedding_single_string_meta_tokens_cost_and_audit() -> None:
    """TC-017-POS：单条 Embedding 正向协议、空间 meta 回传、token/成本/审计可追。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding()
    case = _Case(
        [profile],
        lambda request: httpx.Response(
            200, json=_embed_ok([[0.1, 0.2, 0.3, 0.4]], usage={"prompt_tokens": 10})
        ),
    )
    response = case.gateway.invoke(case.request(profile, {"input": "诊断文本"}))
    assert response.vectors == [[0.1, 0.2, 0.3, 0.4]]
    assert response.embedding_space is not None
    assert response.embedding_space.space == "space-a"
    assert response.embedding_space.dimensions == 4
    assert response.embedding_space.metric == "cosine"
    assert response.embedding_space.profile_id == profile.profile_id
    assert response.input_tokens == 10 and response.output_tokens == 0
    assert response.usage_source == "provider"
    assert response.batch_size == 1
    assert response.price_revision == 1
    # 10/1000*0.002 = 0.00002 CNY
    assert response.cost is not None and response.cost[1] == "CNY"
    assert Decimal(response.cost[0]) == Decimal("0.00002")
    assert case.rec.egress == 1 and case.rec.budget == 1
    assert len(case.rec.reservations) == 1 and len(case.rec.settles) == 1
    assert case.rec.releases == [] and case.rec.pendings == []
    # 载荷形状：POST /embeddings，model 由画像注入，input 原样送达。
    assert len(case.requests) == 1
    sent = json.loads(case.requests[0].content)
    assert case.requests[0].url.path == "/v1/embeddings"
    assert sent == {"input": "诊断文本", "model": "embed-a"}
    assert "Authorization" in case.requests[0].headers
    audit = [a for a in case.rec.audits if a[0] == "model_gateway.invoke"]
    assert audit and audit[-1][1] is True
    details = audit[-1][3] or {}
    assert details["vector_space"]["space"] == "space-a"
    assert details["vector_space"]["dimensions"] == 4
    assert details["price_revision"] == 1
    assert details["usage_source"] == "provider"
    # 审计元数据不含原文与 secret。
    rendered = json.dumps(details, ensure_ascii=False, default=str)
    assert "诊断文本" not in rendered and _KEY not in rendered


def test_embedding_batch_out_of_order_restores_original_order() -> None:
    """TC-017-POS：批量 Embedding 按 data[].index 恢复原始输入顺序。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding()
    body = _embed_ok(
        [[3.0, 3.0, 3.0, 3.0], [1.0, 1.0, 1.0, 1.0], [2.0, 2.0, 2.0, 2.0]],
        indices=[2, 0, 1],
        usage={"prompt_tokens": 30, "total_tokens": 30},
    )
    case = _Case([profile], lambda request: httpx.Response(200, json=body))
    response = case.gateway.invoke(
        case.request(profile, {"input": ["文本一", "文本二", "文本三"]})
    )
    assert response.vectors == [
        [1.0, 1.0, 1.0, 1.0],
        [2.0, 2.0, 2.0, 2.0],
        [3.0, 3.0, 3.0, 3.0],
    ]
    assert response.batch_size == 3 and response.input_tokens == 30
    assert Decimal(response.cost[0]) == Decimal("0.00006")
    assert json.loads(case.requests[0].content)["input"] == ["文本一", "文本二", "文本三"]


def test_embedding_batch_missing_duplicate_or_invalid_index_rejected() -> None:
    """TC-017-NEG：批量 index 缺失/重复/越界/非整数均诊断拒绝，不假成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding()
    inputs = ["a", "b"]
    bad_bodies = [
        _embed_ok([[0.1, 0.2, 0.3, 0.4], [0.5, 0.6, 0.7, 0.8]]),
        _embed_ok([[0.1, 0.2, 0.3, 0.4], [0.5, 0.6, 0.7, 0.8]], indices=[0, 0]),
        _embed_ok([[0.1, 0.2, 0.3, 0.4], [0.5, 0.6, 0.7, 0.8]], indices=[0, 2]),
        _embed_ok([[0.1, 0.2, 0.3, 0.4], [0.5, 0.6, 0.7, 0.8]], indices=[0, -1]),
        _embed_ok([[0.1, 0.2, 0.3, 0.4], [0.5, 0.6, 0.7, 0.8]], indices=[0, "1"]),
        _embed_ok([[0.1, 0.2, 0.3, 0.4], [0.5, 0.6, 0.7, 0.8]], indices=[0, True]),
    ]
    for body in bad_bodies:
        case = _Case([profile], lambda request, body=body: httpx.Response(200, json=body))
        with pytest.raises(DomainError) as exc:
            case.gateway.invoke(case.request(profile, {"input": inputs}))
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
        assert case.rec.settles == [] and len(case.rec.releases) == 1


def test_embedding_single_missing_index_is_accepted() -> None:
    """TC-017-POS：单条请求兼容无 index 的历史响应（位置 0 即原顺序）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding()
    case = _Case(
        [profile],
        lambda request: httpx.Response(
            200, json=_embed_ok([[0.1, 0.2, 0.3, 0.4]], usage={"prompt_tokens": 2})
        ),
    )
    response = case.gateway.invoke(case.request(profile, {"input": "单条"}))
    assert response.vectors == [[0.1, 0.2, 0.3, 0.4]]


def test_embedding_empty_or_malformed_response_rejected() -> None:
    """TC-017-NEG：空/非列表/非对象 Embedding 响应明确失败，不产生假成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding()
    bad_bodies = [
        {"model": "embed-a", "data": []},
        {"model": "embed-a", "data": "x"},
        {"model": "embed-a"},
        {"model": "embed-a", "data": ["x"]},
        _embed_ok([[0.1, 0.2, 0.3, 0.4]], indices=[1]),
    ]
    for body in bad_bodies:
        case = _Case([profile], lambda request, body=body: httpx.Response(200, json=body))
        with pytest.raises(DomainError) as exc:
            case.gateway.invoke(case.request(profile, {"input": "单条"}))
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    # JSON 数组（非对象）响应：结构非法拒绝。
    array_case = _Case(
        [profile], lambda request: httpx.Response(200, json=[[0.1, 0.2]])
    )
    with pytest.raises(DomainError) as exc:
        array_case.gateway.invoke(array_case.request(profile, {"input": "单条"}))
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_embedding_count_dimension_and_value_validation() -> None:
    """TC-017-NEG：向量条数/维度/非数值/NaN/Inf/空向量均拒绝（EMBED_SPACE_MISMATCH）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding()
    cases = [
        _embed_ok([[0.1, 0.2, 0.3, 0.4], [0.1, 0.2, 0.3, 0.4]]),  # 条数多
        _embed_ok([[0.1, 0.2, 0.3], [0.1, 0.2, 0.3, 0.4]], indices=[0, 1]),  # 维度短
        _embed_ok([[0.1, 0.2, 0.3, 0.4, 0.5]]),  # 维度长
        _embed_ok([[]]),  # 空向量
        _embed_ok([[0.1, "x", 0.3, 0.4]]),  # 非数值
        _embed_ok([[0.1, True, 0.3, 0.4]]),  # bool 冒充数值
        _embed_ok([[0.1, math.nan, 0.3, 0.4]]),  # NaN
        _embed_ok([[0.1, math.inf, 0.3, 0.4]]),  # Inf
    ]
    for body in cases:
        case = _Case([profile], lambda request, body=body: _json_response(body))
        with pytest.raises(DomainError) as exc:
            case.gateway.invoke(case.request(profile, {"input": "单条"}))
        assert exc.value.code == ErrorCode.EMBED_SPACE_MISMATCH
        assert case.rec.settles == [] and len(case.rec.releases) == 1
    # 结构缺失（无 embedding 字段）属响应 schema 非法。
    missing = _Case(
        [profile],
        lambda request: httpx.Response(
            200, json={"model": "embed-a", "data": [{"index": 0}]}
        ),
    )
    with pytest.raises(DomainError) as exc_missing:
        missing.gateway.invoke(missing.request(profile, {"input": "单条"}))
    assert exc_missing.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_embedding_request_shape_and_batch_limit_rejected_pre_send() -> None:
    """TC-017-NEG：非法 input 形态/超批量/错误 dimensions 发送前拒绝（零外发）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding(max_batch=3)
    bad_payloads = [
        {},
        {"input": ""},
        {"input": "   "},
        {"input": []},
        {"input": ["ok", 3]},
        {"input": ["ok", ""]},
        {"input": 5},
        {"input": ["a", "b", "c", "d"]},  # 超批量上限 3
        {"input": ["a"], "dimensions": 3},  # 与画像维度不一致
        {"input": ["a"], "encoding_format": "base64"},
    ]
    for payload in bad_payloads:
        case = _Case(
            [profile],
            lambda request: httpx.Response(200, json=_embed_ok([[0.1, 0.2, 0.3, 0.4]])),
        )
        with pytest.raises(DomainError) as exc:
            case.gateway.invoke(case.request(profile, payload))
        assert case.requests == [] and case.rec.reservations == []
        if payload.get("input") == ["a", "b", "c", "d"]:
            assert exc.value.code == ErrorCode.DOC_LIMIT
        else:
            assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    # 合法批量上限（3 条）可发送且全部返回。
    ok = _embed_ok(
        [[0.1, 0.2, 0.3, 0.4]] * 3,
        indices=[0, 1, 2],
        usage={"prompt_tokens": 6},
    )
    case_ok = _Case([profile], lambda request: httpx.Response(200, json=ok))
    response = case_ok.gateway.invoke(
        case_ok.request(profile, {"input": ["a", "b", "c"]})
    )
    assert response.batch_size == 3 and len(case_ok.requests) == 1


def test_embedding_input_window_limit_rejected_pre_send() -> None:
    """TC-017-NEG：Embedding 输入保守上界超出画像窗口 → DOC_LIMIT 零外发。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding(max_input=100)
    case = _Case(
        [profile],
        lambda request: httpx.Response(200, json=_embed_ok([[0.1, 0.2, 0.3, 0.4]])),
    )
    with pytest.raises(DomainError) as exc:
        case.gateway.invoke(case.request(profile, {"input": "汉" * 200}))
    assert exc.value.code == ErrorCode.DOC_LIMIT
    assert case.requests == [] and case.rec.reservations == []


def test_embedding_meta_incomplete_rejected_and_non_embedding_cannot_forge() -> None:
    """TC-017-NEG：Embedding 缺已验证 space/维度拒绝；非 Embedding 不得携带元数据。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    incomplete = _profile_embedding(space=None, dims=None, metric=None)
    assert incomplete.embedding_metric == "cosine"
    case = _Case(
        [incomplete],
        lambda request: httpx.Response(200, json=_embed_ok([[0.1, 0.2, 0.3, 0.4]])),
    )
    with pytest.raises(DomainError) as exc:
        case.gateway.invoke(case.request(incomplete, {"input": "单条"}))
    assert exc.value.code == ErrorCode.EMBED_SPACE_MISMATCH
    assert case.requests == [] and case.rec.reservations == []
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ModelProfile(
            profile_id=uuid4(),
            kind=ModelKind.RERANKER,
            provider="rr",
            model="rerank-a",
            api_endpoint="https://llm.test/v1",
            price_revision=1,
            embedding_space="forged",
            embedding_dimensions=4,
            embedding_metric="cosine",
        )


def test_embedding_cross_space_dim_and_metric_candidates_not_in_fallback_chain() -> None:
    """TC-017-POS/NEG：仅同 space+dimensions+metric 画像进入 Embedding 回退链。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    primary = _profile_embedding(priority=10, model="embed-a", space="space-a")
    same = _profile_embedding(priority=20, model="embed-b", space="space-a")
    cross_space = _profile_embedding(priority=1, model="embed-c", space="space-b")
    cross_dim = _profile_embedding(priority=2, model="embed-d", space="space-a", dims=8)
    cross_metric = _profile_embedding(
        priority=3, model="embed-e", space="space-a", metric="dot"
    )
    profiles = [primary, same, cross_space, cross_dim, cross_metric]
    chain, _ = RoutePolicy(profiles).route(
        ModelRequest(
            tenant_id=TENANT,
            profile_id=primary.profile_id,
            kind=ModelKind.EMBEDDING,
            payload={"input": ["x"]},
        )
    )
    assert [p.profile_id for p in chain] == [primary.profile_id, same.profile_id]

    def handler(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        if model == "embed-a":
            return httpx.Response(500, json={"error": "down"})
        return httpx.Response(
            200,
            json={
                "model": model,
                "data": [{"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]}],
                "usage": {"prompt_tokens": 4},
            },
        )

    case = _Case(
        profiles, handler, adapter_kwargs={"max_retries": 0, "backoff_seconds": 0}
    )
    response = case.gateway.invoke(case.request(primary, {"input": ["x"]}))
    sent_models = [json.loads(r.content)["model"] for r in case.requests]
    assert sent_models == ["embed-a", "embed-b"]
    assert response.model == "embed-b"
    assert response.embedding_space is not None
    assert response.embedding_space.space == "space-a"
    fallback = [a for a in case.rec.audits if a[0] == "model_gateway.fallback"]
    assert fallback and fallback[0][3]["vector_space"]["space"] == "space-a"


def test_embedding_gateway_rejects_cross_space_chain_from_custom_route_policy() -> None:
    """TC-017-NEG：自定义路由强行把跨空间画像放回退链，网关仍拒绝（纵深防御）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    primary = _profile_embedding(model="embed-a", space="space-a")
    cross = _profile_embedding(model="embed-c", space="space-b")

    class _FixedChain:
        """返回固定回退链的自定义路由策略（模拟错配/被篡改策略）。"""

        def route(self, request: ModelRequest):
            """返回 [primary, cross] 链。

            参数: request: ModelRequest。 异常与事务/幂等约束见模块级说明与冻结契约。
            """
            return [primary, cross], "custom"

    case = _Case(
        [primary, cross],
        lambda request: httpx.Response(500, json={"error": "down"}),
        gateway_kwargs={"route_policy": _FixedChain()},
        adapter_kwargs={"max_retries": 0, "backoff_seconds": 0},
    )
    with pytest.raises(DomainError) as exc:
        case.gateway.invoke(case.request(primary, {"input": ["x"]}))
    assert exc.value.code == ErrorCode.EMBED_SPACE_MISMATCH
    # 跨空间候选从未被请求。
    assert [json.loads(r.content)["model"] for r in case.requests] == ["embed-a"]
    assert case.rec.settles == []


def test_embedding_usage_missing_or_invalid_estimated_not_zero() -> None:
    """TC-017-NEG/POS：usage 缺失/非法/0 时按保守上界估算并标记 estimated，不假 0。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding()
    for usage in (None, {}, {"prompt_tokens": 0}, {"prompt_tokens": "bad"},
                  {"prompt_tokens": True}, {"total_tokens": -5}):
        body = _embed_ok([[0.1, 0.2, 0.3, 0.4]])
        if usage is not None:
            body["usage"] = usage
        case = _Case([profile], lambda request, body=body: httpx.Response(200, json=body))
        response = case.gateway.invoke(case.request(profile, {"input": ["abcd"]}))
        assert response.input_tokens >= 1
        assert response.usage_source == "estimated"
        assert response.cost is not None and Decimal(response.cost[0]) > 0
        audit = [a for a in case.rec.audits if a[0] == "model_gateway.invoke"][-1]
        assert audit[3]["usage_source"] == "estimated"
        assert audit[3]["input_tokens"] >= 1
    # total_tokens（部分兼容实现）可作 provider 计费 token。
    body = _embed_ok([[0.1, 0.2, 0.3, 0.4]], usage={"total_tokens": 7})
    case = _Case([profile], lambda request: httpx.Response(200, json=body))
    response = case.gateway.invoke(case.request(profile, {"input": "x"}))
    assert response.input_tokens == 7 and response.usage_source == "provider"


def test_embedding_price_unknown_or_expired_zero_transport_zero_reserve() -> None:
    """TC-017-NEG：价格未知/过期/错配 → PRICE_UNKNOWN 零外发零预占。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding()
    # 未知价格：空注册表。
    case_unknown = _Case(
        [profile],
        lambda request: httpx.Response(200, json=_embed_ok([[0.1, 0.2, 0.3, 0.4]])),
        prices=PriceRegistry(FrozenClock(NOW)),
    )
    with pytest.raises(DomainError) as exc:
        case_unknown.gateway.invoke(
            case_unknown.request(profile, {"input": ["x"]})
        )
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN
    assert case_unknown.requests == [] and case_unknown.rec.reservations == []
    # 过期价格（expires_at == NOW，不满足 now < expires_at）。
    expired = PriceRegistry(FrozenClock(NOW))
    expired.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile.profile_id,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0"),
            effective_at=NOW,
            expires_at=NOW,
        )
    )
    case_expired = _Case(
        [profile],
        lambda request: httpx.Response(200, json=_embed_ok([[0.1, 0.2, 0.3, 0.4]])),
        prices=expired,
    )
    with pytest.raises(DomainError) as exc2:
        case_expired.gateway.invoke(
            case_expired.request(profile, {"input": ["x"]})
        )
    assert exc2.value.code == ErrorCode.PRICE_UNKNOWN
    assert case_expired.requests == [] and case_expired.rec.reservations == []
    # 画像声明 revision=2 而 registry 只有 revision=1 → 版本错配拒绝（不按最新替换）。
    wrong_rev = _profile_embedding()
    registry = _prices_for(wrong_rev)
    profile2 = wrong_rev.model_copy(update={"price_revision": 2})
    case_mismatch = _Case(
        [profile2],
        lambda request: httpx.Response(200, json=_embed_ok([[0.1, 0.2, 0.3, 0.4]])),
        prices=PriceRegistry(FrozenClock(NOW)),
    )
    assert registry.current(wrong_rev.profile_id).revision == 1
    with pytest.raises(DomainError) as exc3:
        case_mismatch.gateway.invoke(
            case_mismatch.request(profile2, {"input": ["x"]})
        )
    assert exc3.value.code == ErrorCode.PRICE_UNKNOWN
    assert case_mismatch.requests == []


def test_embedding_retry_attempts_recorded_and_settled_once() -> None:
    """TC-017-POS/NEG：Embedding 5xx 有限重试登记中间 attempt，最终只结算一次。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding()
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(503, json={"error": "temporary"})
        return httpx.Response(
            200,
            json=_embed_ok([[0.1, 0.2, 0.3, 0.4]], usage={"prompt_tokens": 5}),
        )

    case = _Case(
        [profile],
        handler,
        adapter_kwargs={"max_retries": 1, "backoff_seconds": 0.2},
    )
    response = case.gateway.invoke(case.request(profile, {"input": ["x"]}))
    assert attempts["n"] == 2 and len(case.requests) == 2
    assert response.input_tokens == 5
    assert len(case.rec.reservations) == 1 and len(case.rec.settles) == 1
    assert case.rec.releases == [] and case.rec.pendings == []
    assert case.rec.attempts == [(1, "server_error")]
    assert [(a.attempt_no, a.outcome) for a in case.gateway.attempt_records()] == [
        (1, "server_error")
    ]
    assert case.clock.sleeps and case.clock.sleeps[0] > 0


def test_embedding_401_no_retry_and_429_retry_bounded() -> None:
    """TC-017-NEG：Embedding 401/403 不重试并释放预留；429 按预算有限重试成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding()
    auth_case = _Case(
        [profile],
        lambda request: httpx.Response(401, json={"error": "bad key"}),
        adapter_kwargs={"max_retries": 1},
    )
    with pytest.raises(DomainError) as exc:
        auth_case.gateway.invoke(auth_case.request(profile, {"input": ["x"]}))
    assert exc.value.code == ErrorCode.PROVIDER_AUTH
    assert len(auth_case.requests) == 1
    assert len(auth_case.rec.releases) == 1 and auth_case.rec.pendings == []
    assert auth_case.rec.settles == []

    calls = {"n": 0}

    def handler_429(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                429, headers={"Retry-After": "0"}, json={"error": "rate"}
            )
        return httpx.Response(
            200, json=_embed_ok([[0.1, 0.2, 0.3, 0.4]], usage={"prompt_tokens": 3})
        )

    retry_case = _Case(
        [profile],
        handler_429,
        adapter_kwargs={"max_retries": 1, "backoff_seconds": 0.0},
    )
    response = retry_case.gateway.invoke(
        retry_case.request(profile, {"input": ["x"]})
    )
    assert calls["n"] == 2 and response.vectors is not None
    assert retry_case.rec.attempts == [(1, "rate_limit")]
    assert len(retry_case.rec.settles) == 1

    # 429 重试耗尽 → RATE_LIMIT，预留释放，不结算。
    exhausted = _Case(
        [profile],
        lambda request: httpx.Response(
            429, headers={"Retry-After": "0"}, json={"error": "rate"}
        ),
        adapter_kwargs={"max_retries": 1, "backoff_seconds": 0.0},
    )
    with pytest.raises(DomainError) as exc2:
        exhausted.gateway.invoke(exhausted.request(profile, {"input": ["x"]}))
    assert exc2.value.code == ErrorCode.RATE_LIMIT
    assert len(exhausted.requests) == 2
    assert len(exhausted.rec.releases) == 1 and exhausted.rec.settles == []


def test_embedding_5xx_exhausted_release_and_cancel_pending() -> None:
    """TC-017-NEG：5xx 耗尽释放未用预留；取消→EFFECT_UNKNOWN→PENDING 对账。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_embedding()
    fail_case = _Case(
        [profile],
        lambda request: httpx.Response(500, json={"error": "boom"}),
        adapter_kwargs={"max_retries": 1, "backoff_seconds": 0.0},
    )
    with pytest.raises(DomainError) as exc:
        fail_case.gateway.invoke(fail_case.request(profile, {"input": ["x"]}))
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert len(fail_case.requests) == 2
    assert len(fail_case.rec.releases) == 1
    assert fail_case.rec.settles == [] and fail_case.rec.pendings == []
    assert [(a.attempt_no, a.outcome) for a in fail_case.gateway.attempt_records()] == [
        (1, "server_error")
    ]

    cancel_case = _Case(
        [profile],
        lambda request: httpx.Response(200, json=_embed_ok([[0.1, 0.2, 0.3, 0.4]])),
    )
    with pytest.raises(DomainError) as exc2:
        cancel_case.gateway.invoke(
            cancel_case.request(profile, {"input": ["x"]}),
            should_cancel=lambda: True,
        )
    assert exc2.value.code == ErrorCode.EFFECT_UNKNOWN
    assert cancel_case.requests == []
    assert len(cancel_case.rec.pendings) == 1
    assert cancel_case.rec.pendings[0][1] == "EFFECT_UNKNOWN"
    assert cancel_case.rec.releases == [] and cancel_case.rec.settles == []


def test_rerank_success_validates_indices_scores_top_n_and_audit() -> None:
    """TC-017-POS：Reranker 协议正向，索引/分数/top_n 数量校验与审计可追。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_rerank()
    body = _rerank_result(
        [{"index": 3, "score": 0.9}, {"index": 1, "score": 0.2}],
        model="rerank-a",
    )
    case = _Case([profile], lambda request: httpx.Response(200, json=body))
    request = case.request(
        profile,
        {
            "query": "设备报警原因",
            "documents": ["d0", "d1", "d2", "d3"],
            "top_n": 2,
        },
    )
    response = case.gateway.invoke(request)
    assert response.rerank_indices == [3, 1]
    assert response.scores == [0.9, 0.2]
    assert response.batch_size == 4
    assert response.input_tokens >= 1 and response.usage_source == "estimated"
    assert response.cost is not None and Decimal(response.cost[0]) > 0
    sent = json.loads(case.requests[0].content)
    assert case.requests[0].url.path == "/v1/rerank"
    assert sent == {
        "model": "rerank-a",
        "query": "设备报警原因",
        "documents": ["d0", "d1", "d2", "d3"],
        "top_n": 2,
    }
    audit = [a for a in case.rec.audits if a[0] == "model_gateway.invoke"][-1]
    assert audit[1] is True and audit[3]["rerank_result_count"] == 2
    rendered = json.dumps(audit[3], ensure_ascii=False, default=str)
    assert "设备报警原因" not in rendered and "d0" not in rendered


def test_rerank_relevance_score_alias_and_provider_usage() -> None:
    """TC-017-POS：兼容 relevance_score 别名；provider usage 可计入计费 token。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_rerank()
    body = {
        "model": "rerank-a",
        "results": [{"index": 0, "relevance_score": 0.75}],
        "usage": {"total_tokens": 20},
    }
    case = _Case([profile], lambda request: httpx.Response(200, json=body))
    response = case.gateway.invoke(
        case.request(profile, {"query": "q", "documents": ["doc"]})
    )
    assert response.scores == [0.75] and response.rerank_indices == [0]
    assert response.input_tokens == 20 and response.usage_source == "provider"
    assert response.cost is not None
    assert Decimal(response.cost[0]) == Decimal("0.00004")


def test_rerank_request_shape_top_n_and_batch_rejected_pre_send() -> None:
    """TC-017-NEG：query/documents/top_n 非法发送前拒绝（零外发零预占）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_rerank(max_batch=3)
    bad_payloads = [
        {"documents": ["a"]},
        {"query": "", "documents": ["a"]},
        {"query": "q"},
        {"query": "q", "documents": []},
        {"query": "q", "documents": "a"},
        {"query": "q", "documents": ["a", 3]},
        {"query": "q", "documents": ["a", "b"], "top_n": 0},
        {"query": "q", "documents": ["a", "b"], "top_n": 3},
        {"query": "q", "documents": ["a", "b"], "top_n": -1},
        {"query": "q", "documents": ["a", "b"], "top_n": True},
        {"query": "q", "documents": ["a", "b"], "top_n": "2"},
    ]
    for payload in bad_payloads:
        case = _Case(
            [profile],
            lambda request: httpx.Response(
                200, json=_rerank_result([{"index": 0, "score": 0.5}])
            ),
        )
        with pytest.raises(DomainError) as exc:
            case.gateway.invoke(case.request(profile, payload))
        assert case.requests == [] and case.rec.reservations == []
        assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    # 输入窗口保守上界：query 200 汉字 > max_input 100 → DOC_LIMIT。
    window_profile = _profile_rerank(max_input=100)
    window_case = _Case(
        [window_profile],
        lambda request: httpx.Response(
            200, json=_rerank_result([{"index": 0, "score": 0.5}])
        ),
    )
    with pytest.raises(DomainError) as exc_window:
        window_case.gateway.invoke(
            window_case.request(window_profile, {"query": "汉" * 200, "documents": ["a"]})
        )
    assert exc_window.value.code == ErrorCode.DOC_LIMIT
    assert window_case.requests == []


def test_rerank_response_index_score_and_count_validation_matrix() -> None:
    """TC-017-NEG：重排空/缺失/重复/越界/非数值/数量不符逐项拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_rerank()
    docs = ["d0", "d1", "d2"]
    bad_bodies = [
        {"model": "rerank-a"},
        _rerank_result([]),
        {"model": "rerank-a", "results": {}},
        _rerank_result([{"index": 0, "score": 0.5}]),  # 缺 2 条
        _rerank_result([{"index": 0, "score": 0.5}] * 4),  # 多 1 条
        _rerank_result(["x"]),
        _rerank_result([{"index": 0, "score": 0.5}, {"index": 0, "score": 0.2},
                        {"index": 1, "score": 0.1}]),  # 重复
        _rerank_result([{"index": 0, "score": 0.5}, {"index": 3, "score": 0.2},
                        {"index": 1, "score": 0.1}]),  # 越界
        _rerank_result([{"index": -1, "score": 0.5}, {"index": 1, "score": 0.2},
                        {"index": 2, "score": 0.1}]),
        _rerank_result([{"index": True, "score": 0.5}, {"index": 1, "score": 0.2},
                        {"index": 2, "score": 0.1}]),
        _rerank_result([{"index": "0", "score": 0.5}, {"index": 1, "score": 0.2},
                        {"index": 2, "score": 0.1}]),
        _rerank_result([{"index": 0}, {"index": 1, "score": 0.2},
                        {"index": 2, "score": 0.1}]),
        _rerank_result([{"index": 0, "score": None}, {"index": 1, "score": 0.2},
                        {"index": 2, "score": 0.1}]),
        _rerank_result([{"index": 0, "score": "0.5"}, {"index": 1, "score": 0.2},
                        {"index": 2, "score": 0.1}]),
        _rerank_result([{"index": 0, "score": True}, {"index": 1, "score": 0.2},
                        {"index": 2, "score": 0.1}]),
        _rerank_result([{"index": 0, "score": math.nan}, {"index": 1, "score": 0.2},
                        {"index": 2, "score": 0.1}]),
        _rerank_result([{"index": 0, "score": math.inf}, {"index": 1, "score": 0.2},
                        {"index": 2, "score": 0.1}]),
    ]
    for body in bad_bodies:
        case = _Case([profile], lambda request, body=body: _json_response(body))
        with pytest.raises(DomainError) as exc:
            case.gateway.invoke(
                case.request(profile, {"query": "q", "documents": docs})
            )
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
        assert case.rec.settles == [] and len(case.rec.releases) == 1
    # top_n=2 时返回 3 条（超 top_n）必须拒绝。
    over = _Case(
        [profile],
        lambda request: httpx.Response(
            200,
            json=_rerank_result(
                [{"index": 0, "score": 0.5}, {"index": 1, "score": 0.2},
                 {"index": 2, "score": 0.1}]
            ),
        ),
    )
    with pytest.raises(DomainError) as exc_over:
        over.gateway.invoke(
            over.request(profile, {"query": "q", "documents": docs, "top_n": 2})
        )
    assert exc_over.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_reranker_failure_required_blocks_without_fake_scores() -> None:
    """TC-017-NEG：关键业务需要 rerank 时外部失败阻塞，不返回假重排分数。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_rerank()
    case = _Case(
        [profile],
        lambda request: httpx.Response(500, json={"error": "down"}),
        adapter_kwargs={"max_retries": 0, "backoff_seconds": 0.0},
    )
    request = case.request(profile, {"query": "q", "documents": ["a", "b"]})
    with pytest.raises(DomainError) as exc:
        case.gateway.rerank_with_degradation(
            request, rrf_scores=[0.4, 0.3], rerank_required=True
        )
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert len(case.rec.releases) == 1 and case.rec.settles == []
    actions = [a[0] for a in case.rec.audits]
    assert "model_gateway.rerank_blocked" in actions
    assert "model_gateway.rerank_degraded" not in actions


def test_reranker_failure_optional_rrf_degradation_marked_and_audited() -> None:
    """TC-017-POS：非关键重排失败按既有 RRF 降级，来源/分数来源显式标记并审计。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_rerank()
    case = _Case(
        [profile],
        lambda request: httpx.Response(500, json={"error": "down"}),
        adapter_kwargs={"max_retries": 0, "backoff_seconds": 0.0},
    )
    request = case.request(profile, {"query": "q", "documents": ["a", "b", "c"]})
    outcome = case.gateway.rerank_with_degradation(
        request, rrf_scores=[0.5, 0.25, 0.125], rerank_required=False
    )
    assert outcome.degraded is True and outcome.source == "rrf"
    assert outcome.response is None and outcome.rerank_required is False
    assert outcome.error_code == "PROVIDER_UNAVAILABLE"
    assert [c.index for c in outcome.candidates] == [0, 1, 2]
    assert [c.score for c in outcome.candidates] == [0.5, 0.25, 0.125]
    assert all(c.score_source == "rrf" for c in outcome.candidates)
    assert len(case.requests) == 1  # 不因降级追加外发/重试
    degraded = [a for a in case.rec.audits if a[0] == "model_gateway.rerank_degraded"]
    assert len(degraded) == 1 and degraded[0][1] is True
    assert degraded[0][3]["source"] == "rrf" and degraded[0][3]["score_source"] == "rrf"
    assert len(case.rec.releases) == 1 and case.rec.settles == []


def test_reranker_degradation_requires_valid_rrf_and_does_not_mask_governance() -> None:
    """TC-017-NEG：无 RRF/非法 RRF 拒绝降级；治理拒绝不被降级掩盖；成功不进降级。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_rerank()

    def failing(request: httpx.Request) -> httpx.Response:
        """返回 500（外部重排失败）。

        参数: request: 传输请求；返回: HTTP 500 响应。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return httpx.Response(500, json={"error": "down"})

    base = _Case(
        [profile],
        failing,
        adapter_kwargs={"max_retries": 0, "backoff_seconds": 0.0},
    )
    request = base.request(profile, {"query": "q", "documents": ["a", "b"]})
    # 无既有 RRF 结果 → 上抛原始失败（不伪造分数）。
    with pytest.raises(DomainError) as exc:
        base.gateway.rerank_with_degradation(
            request, rrf_scores=None, rerank_required=False
        )
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    # RRF 数量不符 / 非有限值 → MODEL_SCHEMA_INVALID，不产生降级结果。
    for bad_scores in ([0.1], [0.1, 0.2, 0.3], [0.1, math.nan], [0.1, True]):
        case = _Case(
            [profile],
            failing,
            adapter_kwargs={"max_retries": 0, "backoff_seconds": 0.0},
        )
        with pytest.raises(DomainError) as exc_bad:
            case.gateway.rerank_with_degradation(
                case.request(profile, {"query": "q", "documents": ["a", "b"]}),
                rrf_scores=bad_scores,
                rerank_required=False,
            )
        assert exc_bad.value.code == ErrorCode.MODEL_SCHEMA_INVALID

    # 治理拒绝（EGRESS_DENIED）不属于可降级外部失败：必须上抛，不返回 RRF 假成功。
    def denied(request, profile_) -> None:
        raise DomainError(ErrorCode.EGRESS_DENIED, "外发拒绝")

    gov_case = _Case(
        [profile],
        lambda request: httpx.Response(
            200, json=_rerank_result([{"index": 0, "score": 0.5},
                                      {"index": 1, "score": 0.4}])
        ),
        egress_checker=denied,
    )
    with pytest.raises(DomainError) as exc_gov:
        gov_case.gateway.rerank_with_degradation(
            gov_case.request(profile, {"query": "q", "documents": ["a", "b"]}),
            rrf_scores=[0.2, 0.1],
            rerank_required=False,
        )
    assert exc_gov.value.code == ErrorCode.EGRESS_DENIED
    assert "model_gateway.rerank_degraded" not in [a[0] for a in gov_case.rec.audits]

    # 成功重排：source=reranker，候选 score_source=reranker。
    ok_case = _Case(
        [profile],
        lambda request: httpx.Response(
            200,
            json=_rerank_result([{"index": 1, "score": 0.8},
                                 {"index": 0, "score": 0.1}]),
        ),
    )
    outcome = ok_case.gateway.rerank_with_degradation(
        ok_case.request(profile, {"query": "q", "documents": ["a", "b"]}),
        rrf_scores=[0.2, 0.1],
        rerank_required=True,
    )
    assert outcome.source == "reranker" and outcome.degraded is False
    assert outcome.response is not None and outcome.response.scores == [0.8, 0.1]
    assert [(c.index, c.score_source) for c in outcome.candidates] == [
        (1, "reranker"),
        (0, "reranker"),
    ]


def test_rerank_invalid_request_never_degrades_to_success() -> None:
    """TC-017-NEG：请求本身非法（缺 documents）不得被当作外部失败而降级成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile_rerank()
    case = _Case(
        [profile],
        lambda request: httpx.Response(200, json=_rerank_result([])),
    )
    with pytest.raises(DomainError) as exc:
        case.gateway.rerank_with_degradation(
            case.request(profile, {"query": "q", "documents": []}),
            rrf_scores=[],
            rerank_required=False,
        )
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert case.requests == []
    assert "model_gateway.rerank_degraded" not in [a[0] for a in case.rec.audits]
