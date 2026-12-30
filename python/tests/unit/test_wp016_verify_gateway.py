"""A16·STEP-032 独立验证：WP-016 网关 M01/M02 生命周期、路由回退与边界（TC-016-POS/NEG）。

本文件是 A16 独立编写的验证测试（不复用 A09 的断言），按冻结契约 05/07/M03 逐条
拆解「所有调用经 M01/M02，真实 API 轨独立」这一验收标准，以显式调用计数器 +
预算账本状态 + 审计事件三重证据独立判定：

Case ↔ 测试映射（本文件）：
- TC-016-POS：test_invoke_success_full_lifecycle、test_invoke_fallback_same_level、
  test_embedding_fallback_same_space_only、test_quota_release_symmetric_on_success
- TC-016-NEG：test_egress_denied_zero_transport、test_price_unknown_zero_transport、
  test_provider_failure_releases_reservation、test_cancel_effect_unknown_pending、
  test_no_fallback_on_auth_error、test_explicit_whitelist_denied、
  test_input_over_window_rejected、test_structured_schema_fail_no_value_leak、
  test_rate_limit_rejected_before_call

所有测试使用固定时钟（FrozenClock）与注入 sleep/jitter（无真实墙钟/睡眠），
期望值取自冻结规格/契约，不照抄 A09 实现。
"""

from uuid import uuid4

import httpx
import pytest
from _wp016_verify_helpers import (
    build_stack,
    make_grant,
    make_profile,
    reservation_states,
)

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import ModelKind, ModelRequest
from industrial_ai.platform.resources import BudgetService, PriceRegistry
from industrial_ai.platform.security import DataLevel

pytestmark = pytest.mark.unit

TENANT = uuid4()
PRINCIPAL = uuid4()


def _chat_request(profile_id, **overrides) -> ModelRequest:
    """构造验证用 chat 请求（主体/用途齐全，分级 D2）。

    参数: profile_id: 画像 ID。overrides: 覆盖字段。
    """
    base = dict(
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        profile_id=profile_id,
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "验证内容"}]},
        data_level=DataLevel.D2_INTERNAL,
        purpose="qa",
    )
    base.update(overrides)
    return ModelRequest(**base)


def _ok_response() -> dict:
    """构造成功 chat 响应（含 provider 请求 ID 与 usage）。

    返回: dict: OpenAI 兼容响应。
    """
    return {
        "id": "cmpl-verify",
        "model": "model-a",
        "choices": [{"message": {"role": "assistant", "content": "验证答复"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


def _ok_handler(request: httpx.Request) -> httpx.Response:
    """返回成功 chat 响应（供 build_stack 复用，缩短调用行）。

    参数: request: 传输请求。
    返回: httpx.Response: 200 成功响应。
    """
    return httpx.Response(200, json=_ok_response())


def test_invoke_success_full_lifecycle() -> None:
    """TC-016-POS：成功调用完整走 M01 外发判定 → M02 预占 → 调用 → 结算 → 审计。

    独立断言（期望值取自冻结契约）：
    1. 传输恰好一次调用（无重试、无重复计费）；
    2. 预留账本终态为 settled（实际用量结算，非伪造零）；
    3. 审计含放行外发（egress.authorize）与成功调用（model_gateway.invoke）；
    4. 响应成本非空（Decimal 币种金额，费用已结算）。
    """
    profile = make_profile()
    gateway, budget, audit, _, _, calls = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        _ok_handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    response = gateway.invoke(_chat_request(profile.profile_id))
    assert response.content == "验证答复"
    assert response.cost is not None and response.cost[1] == "CNY"
    assert len(calls) == 1
    assert reservation_states(budget) == ["settled"]
    actions = [e.action for e in audit.events()]
    assert "egress.authorize" in actions
    assert "model_gateway.invoke" in actions
    allowed = [e for e in audit.events() if e.action == "model_gateway.invoke"]
    assert allowed[-1].allowed is True


def test_egress_denied_zero_transport() -> None:
    """TC-016-NEG：无外发授权 → EGRESS_DENIED，传输零调用、零预留、审计拒绝。

    独立断言：拒绝路径不产生任何网络调用（MockTransport 计数 0），
    预算账本无任何预留，审计记录拒绝（allowed=False）。
    """
    profile = make_profile()
    gateway, budget, audit, _, _, calls = build_stack(
        [profile],
        [],
        lambda req: httpx.Response(200, json=_ok_response()),
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert len(calls) == 0
    assert budget._reservations == {}
    denies = [e for e in audit.events() if e.allowed is False]
    assert denies, "拒绝必须留下审计"


def test_price_unknown_rejected_at_m02() -> None:
    """TC-016-NEG：价格未知 → PRICE_UNKNOWN 拒绝（不自动付费调用）。

    独立断言：M02 预算端口在价格未登记时，current 与 reserve 均拒绝，
    网络调用不会发生（预算校验前置，见安全轨半接入用例的 PRICE_UNKNOWN）。
    """
    profile = make_profile()
    prices = PriceRegistry()
    budget = BudgetService(prices)
    # 价格查询与最坏预占都必须在价格未知时拒绝（fail-closed，不自动付费）。
    with pytest.raises(DomainError) as exc:
        prices.current(profile.profile_id)
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN
    with pytest.raises(DomainError) as exc:
        budget.reserve(
            tenant_id=TENANT,
            root_run_id=uuid4(),
            model_profile_id=profile.profile_id,
            worst_input_tokens=profile.effective_max_input(),
            worst_output_tokens=profile.effective_max_output(),
        )
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN


def test_provider_failure_releases_reservation() -> None:
    """TC-016-NEG：提供商 5xx 重试耗尽 → PROVIDER_UNAVAILABLE，预留释放、审计拒绝。

    独立断言：失败后预留终态 released（未用额度释放，不残留），
    审计含拒绝事件，传输重试次数 ≥1（有限指数退避已发生）。
    """
    profile = make_profile()
    gateway, budget, audit, _, _, calls = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        lambda req: httpx.Response(500, json={"error": "boom"}),
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert exc.value.retryable is True
    assert len(calls) >= 2  # 至少一次重试（指数退避）
    assert reservation_states(budget) == ["released"]
    assert any(e.allowed is False for e in audit.events())


def test_cancel_effect_unknown_pending() -> None:
    """TC-016-NEG：调用取消 → EFFECT_UNKNOWN → 预留转 PENDING 对账（不伪造零）。

    独立断言：取消探针返回 True 时中止，费用未知转 pending，
    绝不按零成本结算（账本状态为 pending，非 settled）。
    """
    profile = make_profile()
    gateway, budget, _, _, _, calls = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        _ok_handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id), should_cancel=lambda: True)
    assert exc.value.code == ErrorCode.EFFECT_UNKNOWN
    assert reservation_states(budget) == ["pending"]
    assert len(calls) == 0  # 取消发生在调用前


def test_invoke_fallback_same_level() -> None:
    """TC-016-POS：主画像限流（RATE_LIMIT 可重试）→ 回退到同授权等级画像成功。

    独立断言：回退链同能力、同分级上限（data_level_ceiling 相同）才回退，
    回退发生即审计（model_gateway.fallback），最终结算 settled。
    """
    primary = make_profile(provider="provider-a", model="model-a", priority=100)
    fallback = make_profile(provider="provider-b", model="model-b", priority=200)
    primary = primary.model_copy(update={"fallback_refs": (fallback.profile_id,)})

    # 主画像 429（可重试的限流错误），回退画像成功；以载荷 model 名区分画像。
    def handler(request: httpx.Request) -> httpx.Response:
        body = (request.content or b"").decode(errors="ignore")
        if "model-a" in body:
            return httpx.Response(429, headers={"Retry-After": "60"})
        return httpx.Response(200, json=_ok_response())

    gateway, budget, audit, _, _, _ = build_stack(
        [primary, fallback],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    response = gateway.invoke(_chat_request(primary.profile_id))
    assert response.content == "验证答复"
    assert reservation_states(budget) == ["released", "settled"]
    assert any(e.action == "model_gateway.fallback" for e in audit.events())


def test_no_fallback_on_auth_error() -> None:
    """TC-016-NEG：主画像 401（PROVIDER_AUTH 禁重试）→ 不回退，直接上抛。

    独立断言：权限/配置错误不因换画像而改变，禁止回退（徒耗预算），
    传输仅对主画像调用一次。
    """
    primary = make_profile(provider="provider-a", model="model-a", priority=100)
    fallback = make_profile(provider="provider-b", model="model-b", priority=200)
    primary = primary.model_copy(update={"fallback_refs": (fallback.profile_id,)})
    gateway, _, audit, _, _, calls = build_stack(
        [primary, fallback],
        [make_grant(TENANT, PRINCIPAL)],
        lambda req: httpx.Response(401, json={"error": "unauthorized"}),
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(primary.profile_id))
    assert exc.value.code == ErrorCode.PROVIDER_AUTH
    assert exc.value.retryable is False
    assert len(calls) == 1  # 只对主画像调用，无回退
    assert not any(e.action == "model_gateway.fallback" for e in audit.events())


def test_embedding_fallback_same_space_only() -> None:
    """TC-016-POS：Embedding 仅在「同已验证向量空间 + 同维度」内回退。

    独立断言：跨空间画像不进入回退链（防向量空间污染）；同空间同维度进入。
    """
    primary = make_profile(
        kind=ModelKind.EMBEDDING,
        provider="emb-a",
        model="emb-a",
        embedding_space="space-1",
        embedding_dimensions=1536,
        priority=100,
    )
    same = make_profile(
        kind=ModelKind.EMBEDDING,
        provider="emb-b",
        model="emb-b",
        embedding_space="space-1",
        embedding_dimensions=1536,
        priority=200,
    )
    cross = make_profile(
        kind=ModelKind.EMBEDDING,
        provider="emb-c",
        model="emb-c",
        embedding_space="space-2",
        embedding_dimensions=1536,
        priority=150,
    )
    from industrial_ai.platform.model_gateway.routing import RoutePolicy

    policy = RoutePolicy([primary, same, cross])
    chain, _ = policy.route(
        ModelRequest(
            tenant_id=TENANT,
            profile_id=primary.profile_id,
            kind=ModelKind.EMBEDDING,
            payload={"input": ["a"]},
        )
    )
    chain_ids = [p.profile_id for p in chain]
    assert same.profile_id in chain_ids  # 同空间同维度可回退
    assert cross.profile_id not in chain_ids  # 跨空间绝不隐式替换


def test_explicit_whitelist_denied() -> None:
    """TC-016-NEG：显式画像不在 Agent 白名单 → ACL_DENIED（fail-closed）。

    独立断言：显式路由仅允许 Agent 白名单内画像，越界即拒绝。
    """
    from industrial_ai.platform.model_gateway.routing import RoutePolicy

    allowed = make_profile(provider="p-a", model="m-a")
    denied = make_profile(provider="p-b", model="m-b")
    policy = RoutePolicy(
        [allowed, denied],
        explicit_whitelist={"agent-x": {allowed.profile_id}},
    )
    with pytest.raises(DomainError) as exc:
        policy.route(
            ModelRequest(
                tenant_id=TENANT,
                agent_ref="agent-x",
                profile_id=denied.profile_id,
                kind=ModelKind.CHAT,
                payload={"messages": [{"role": "user", "content": "x"}]},
            )
        )
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_input_over_window_rejected() -> None:
    """TC-016-NEG：输入超模型窗口 → DOC_LIMIT，发送前拒绝（传输零调用）。

    独立断言：超窗在调用前被拒，避免无效付费调用。
    """
    profile = make_profile(max_input=8)
    gateway, _, _, _, _, calls = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        _ok_handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(
            _chat_request(
                profile.profile_id,
                payload={
                    "messages": [
                        {"role": "user", "content": "这是一段明显超过窗口上限的长文本" * 20}
                    ]
                },
            )
        )
    assert exc.value.code == ErrorCode.DOC_LIMIT
    assert len(calls) == 0


@pytest.mark.parametrize(
    ("reason", "content"),
    [
        ("length", '{"answer":"候选"}'),
        ("length", '{"answer":"候'),
        ("length", None),
        ("stop", '{"answer":"候选"}'),
    ],
)
def test_structured_chat_completion_boundary(reason: str, content: str | None) -> None:
    """TC-016-NEG：供应商报告长度截断时，不向问答交付任何候选内容。

    即使正文恰好是合法 JSON，也须保留用量且只结算一次。正常结束仍解析原结果。
    """
    profile = make_profile()
    raw = _ok_response()
    raw["choices"] = [{"finish_reason": reason, "message": {"content": content}}]
    gateway, budget, _, _, _, calls = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        lambda req: httpx.Response(200, json=raw),
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    request = _chat_request(
        profile.profile_id, json_schema={"type": "object", "required": ["answer"]}
    )
    result = gateway.invoke(request)
    assert len(calls) == 1 and reservation_states(budget) == ["settled"]
    assert (result.input_tokens, result.output_tokens) == (10, 5)
    assert result.provider_request_id == "cmpl-verify" and result.finish_reason == reason
    if reason == "length":
        assert result.partial and result.content is None and result.structured is None
    else:
        assert not result.partial and result.structured == {"answer": "候选"}


@pytest.mark.parametrize("usage", [{}, {"prompt_tokens": 10}, {"completion_tokens": 5}])
def test_truncated_chat_missing_usage_stays_pending(usage: dict[str, int]) -> None:
    """TC-016-NEG：截断响应缺少可靠用量时保留预占，交给对账流程。

    已经返回了部分内容，不得按零结算、释放预占或再次调用。
    """
    profile = make_profile()
    raw = _ok_response()
    raw["choices"][0]["finish_reason"] = "length"
    raw["usage"] = usage
    gateway, budget, _, _, _, calls = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        lambda req: httpx.Response(200, json=raw),
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id, json_schema={"type": "object"}))
    assert exc.value.code == ErrorCode.EFFECT_UNKNOWN
    assert len(calls) == 1 and reservation_states(budget) == ["pending"]


@pytest.mark.parametrize(
    "content",
    [
        '{"answer":"旧版","answer":"新版"}',
        '{"answer":{"evidence_id":"甲","evidence_id":"乙"}}',
        '{"answer":NaN}',
        '{"answer":Infinity}',
        '{"answer":-Infinity}',
        '{"answer":1e9999}',
        '{"answer":' + "1" * 5000 + "}",
        '{"answer":' + "[" * 1500 + "]" * 1500 + "}",
    ],
    ids=["duplicate", "nested", "nan", "infinity", "negative", "overflow", "digits", "deep"],
)
def test_ambiguous_structured_reply_is_rejected(content: str) -> None:
    """重复字段和不可表示的数字不能绕过结构化输出的信任边界。

    即使发布仅规定根对象，也必须拒绝歧义并隐藏供应商返回的内容。
    """
    profile = make_profile()
    raw = _ok_response()
    raw["choices"][0]["message"]["content"] = content
    gateway, _, _, _, _, calls = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        lambda req: httpx.Response(200, json=raw),
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id, json_schema={"type": "object"}))
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert not exc.value.retryable and len(calls) == 1
    assert content not in str(exc.value)


@pytest.mark.parametrize(
    "raw",
    [
        '{"choices":[{"message":{"content":"private"},"finish_reason":"length",'
        '"finish_reason":"stop"}]}',
        '{"choices":[{"message":{"content":"private"}}],"usage":{"prompt_tokens":4,'
        '"prompt_tokens":1,"completion_tokens":1}}',
        '{"choices":[{"message":{"content":["private"]}}]}',
        '{"choices":[{"message":{"content":"private"},"finish_reason":{}}]}',
        '{"choices":[' + "9" * 5000 + "]}",
    ],
)
def test_reject_ambiguous_http_envelope_without_releasing_usage(raw):
    """TC-016-NEG：拒绝协议外层歧义字段及错误类型。

    已收到响应时不能把未知费用按未调用释放，不能重试或携带原文。
    """
    profile = make_profile()
    gateway, budget, _, _, _, calls = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        lambda req: httpx.Response(200, content=raw.encode()),
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert not exc.value.retryable and len(calls) == 1
    assert "private" not in str(exc.value)
    assert reservation_states(budget) == ["pending"]


def test_structured_schema_fail_no_value_leak() -> None:
    """TC-016-NEG：结构化输出违反 schema → MODEL_SCHEMA_INVALID，明细不含实例值。

    独立断言：错误 details 仅含路径+规则，绝不含输出原文/敏感值。
    """
    profile = make_profile()
    schema = {
        "type": "object",
        "required": ["diagnosis"],
        "properties": {"diagnosis": {"type": "string"}},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "model-a",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": '{"diagnosis": 42, "机密": "绝密原文"}',
                        }
                    }
                ],
                "usage": {},
            },
        )

    gateway, _, _, _, _, _ = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id, json_schema=schema))
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    import json

    # 排除关联 ID（UUID 可能巧合含 "42"），仅校验 schema 违规明细不泄实例值。
    violation_details = [d for d in exc.value.details if d.type != "correlation_id"]
    violations_text = json.dumps(
        [{"type": d.type, "message": d.message} for d in violation_details],
        ensure_ascii=False,
    )
    assert "42" not in violations_text
    assert "绝密原文" not in violations_text


def test_rate_limit_rejected_before_call_and_symmetric_release() -> None:
    """TC-016-NEG：速率超限 → RATE_LIMIT 发生在调用前；配额释放与占用严格对称。

    独立断言：第二次调用因速率超限被拒（传输零新增），且并发计数最终归零
    （无泄漏，释放与占用对称）。
    """
    profile = make_profile(rate_limit_per_minute=1, concurrency_limit=2)
    gateway, _, _, limiter, _, calls = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        _ok_handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    gateway.invoke(_chat_request(profile.profile_id))
    assert len(calls) == 1
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.RATE_LIMIT
    assert len(calls) == 1  # 第二次被限流，未发起网络调用
    assert limiter._inflight.get((TENANT, profile.profile_id), 0) == 0


def test_quota_release_symmetric_on_success() -> None:
    """TC-016-POS：成功后并发配额释放与占用严格对称（无在途泄漏）。

    独立断言：成功调用后 limiter 在途计数归零（释放对称）。
    """
    profile = make_profile(concurrency_limit=1)
    gateway, _, _, limiter, _, _ = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        _ok_handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    gateway.invoke(_chat_request(profile.profile_id))
    assert limiter._inflight.get((TENANT, profile.profile_id), 0) == 0


def test_region_not_approved_fail_closed() -> None:
    """TC-016-NEG：提供商区域未获批准 → EGRESS_DENIED（区域白名单 fail-closed）。

    独立断言：配置区域白名单后，未批准区域拒绝且传输零调用。
    """
    profile = make_profile()  # region="cn-east"
    gateway, _, _, _, _, calls = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        lambda req: httpx.Response(200, json=_ok_response()),
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        region_allowlist={"eu-west"},
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert len(calls) == 0
