"""S02/WP-016 安全轨测试（TC-016-SECURITY-2：所有调用经 M01/M02，真实 API 轨独立）。

按 05 安全模型逐条验证：
- TEST_KEY 不落日志/异常/审计（401/403/500 全路径扫描）；
- Authorization 头只发给已批准端点，不进入 URL/载荷；
- payload 原文不进日志与错误明细；
- 载荷携带 api_key/tenant_id 等安全字段 → 构造即拒绝（不可自证身份）；
- 重定向被拒（禁跨主机跳转，与 M01 RedirectGuard 对齐）；
- 治理端口半接入（仅外发或仅预算）→ fail-closed 拒绝；
- 结构化输出违反 schema 的明细只含路径+规则（无值，无原文）。
"""

import json
import logging
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    EndpointRegistry,
    GatewayPolicyPort,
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
from industrial_ai.platform.resources import (
    BudgetService,
    PriceRegistry,
    PriceRevision,
)
from industrial_ai.platform.security import (
    AuditWriter,
    DataLevel,
    EgressGrant,
    EgressPolicy,
)

pytestmark = pytest.mark.security

TENANT = uuid4()
PRINCIPAL = uuid4()
TEST_KEY = "sk-test"
NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
# 显式路由白名单登记的测试 Agent（F4 整改后显式路由必须登记主体）。
AGENT = "agent-sec-test"


def _test_guard() -> OutboundGuard:
    """构造离线测试用出站守卫（llm.test 固定解析为公网地址）。

    返回:
        OutboundGuard: 注入 stub resolver 的守卫。
    """
    return OutboundGuard(resolver=lambda host: ["93.184.216.34"] if host == "llm.test" else [])


def _rich_stack(
    grants: list[EgressGrant],
    handler,
    *,
    TEST_KEY: str | None = TEST_KEY,
    profile: ModelProfile | None = None,
) -> tuple[ModelGateway, AuditWriter]:
    """装配富治理网关（M01/M02/审计全注入，TEST_KEY 可缺省触发 fail-closed）。

    参数:
        grants: 外发授权列表。
        handler: MockTransport 处理器。
        TEST_KEY: 密钥（None 表示密钥端口无授权）。
        profile: 画像（None 时构造默认 chat 画像）。

    返回:
        tuple: (网关, 审计器)。
    """
    profile = profile or ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider_ref="openai",
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        secret_ref="sec:openai",
        region="cn-east",
        approved_purposes=("qa",),
        data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
        data_level_ceiling=DataLevel.D2_INTERNAL,
        stream_supported=True,
        price_revision=1,
    )
    registry = EndpointRegistry(guard=_test_guard())
    catalog = ProviderCatalog(registry=registry)
    catalog.register(
        "openai",
        ProviderProfile(
            provider_id=uuid4(),
            revision=1,
            allowed_endpoint_ref="ep:openai",
            secret_ref="sec:openai",
            region="cn-east",
            approved_purposes=("qa",),
            data_classes=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL),
            enabled=True,
        ),
    )
    registry.register(
        ProviderEndpoint(ref="ep:openai", base_url="https://llm.test/v1", region="cn-east")
    )
    prices = PriceRegistry()
    prices.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile.profile_id,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=NOW,
        )
    )
    budget = BudgetService(prices)
    audit = AuditWriter()
    limiter = RateLimiter()
    builder = StandardGovernancePort(
        egress_policy=EgressPolicy(
            destination_allowlist={"llm.test": False},
            approved_data_levels={DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL},
            policy_revision=1,
        ),
        grants_loader=lambda t, s, p: [g for g in grants if g.tenant_id == t and g.subject_id == s],
        budget_service=budget,
        prices=prices,
        audit_writer=audit,
        rate_limiter=limiter,
        catalog=catalog,
        region_allowlist={"cn-east"},
        now_fn=lambda: NOW,
    )
    policy = builder.build()
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: TEST_KEY if str(ref).startswith("sec:") else None),
        transport=httpx.MockTransport(handler),
        egress_guard=_test_guard(),
    )
    gateway = ModelGateway(
        adapter,
        [profile],
        prices,
        policy,
        SecretProvider(lambda ref: TEST_KEY),
        catalog=catalog,
        now_fn=lambda: NOW,
        route_policy=RoutePolicy([profile], explicit_whitelist={AGENT: {profile.profile_id}}),
    )
    return gateway, audit


def _grant() -> EgressGrant:
    """构造有效外发授权（目的地 llm.test、用途 qa、D2 上限）。

    返回: EgressGrant: 外发授权。
    """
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


def _chat_request(profile_id: UUID, **overrides) -> ModelRequest:
    """构造安全轨 chat 请求（主体/用途齐全）。

    参数: profile_id: 画像 ID。overrides: 覆盖字段。
    """
    base = dict(
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        profile_id=profile_id,
        agent_ref=AGENT,
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "内部设备诊断数据"}]},
        data_level=DataLevel.D2_INTERNAL,
        purpose="qa",
    )
    base.update(overrides)
    return ModelRequest(**base)


def _ok_response() -> dict:
    """构造成功 chat 响应。

    返回: dict: OpenAI 兼容响应。
    """
    return {
        "model": "gpt-x",
        "choices": [{"message": {"role": "assistant", "content": "答复"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


def test_secret_absent_from_logs_on_403(caplog) -> None:
    """SECURITY：403 鉴权失败路径日志不含 TEST_KEY（全级别扫描）。

    参数: caplog。异常与事务/幂等约束见模块级说明与冻结契约。
    """
    caplog.set_level(logging.DEBUG)
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider_ref="openai",
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        secret_ref="sec:openai",
        region="cn-east",
        price_revision=1,
    )
    gateway, _ = _rich_stack(
        [_grant()],
        lambda request: httpx.Response(403, json={"error": "bad"}),
        TEST_KEY=TEST_KEY,
        profile=profile,
    )
    with pytest.raises(DomainError):
        gateway.invoke(_chat_request(profile.profile_id))
    log_text = "\n".join(str(r.getMessage()) for r in caplog.records)
    assert TEST_KEY not in log_text


def test_secret_absent_from_logs_on_500(caplog) -> None:
    """SECURITY：5xx 重试路径日志不含 TEST_KEY。

    参数: caplog。异常与事务/幂等约束见模块级说明与冻结契约。
    """
    caplog.set_level(logging.DEBUG)
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider_ref="openai",
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        secret_ref="sec:openai",
        region="cn-east",
        price_revision=1,
    )
    gateway, _ = _rich_stack(
        [_grant()],
        lambda request: httpx.Response(500, json={"error": "boom"}),
        TEST_KEY=TEST_KEY,
        profile=profile,
    )
    with pytest.raises(DomainError):
        gateway.invoke(_chat_request(profile.profile_id))
    log_text = "\n".join(str(r.getMessage()) for r in caplog.records)
    assert TEST_KEY not in log_text


def test_secret_absent_from_audit_and_only_in_auth_header() -> None:
    """SECURITY：审计事件不含 TEST_KEY；Authorization 只发给已批准端点。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider_ref="openai",
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        secret_ref="sec:openai",
        region="cn-east",
        price_revision=1,
    )
    captured = {"headers": None}

    def handler(request):
        captured["headers"] = dict(request.headers)
        return httpx.Response(200, json=_ok_response())

    gateway, audit = _rich_stack([_grant()], handler, TEST_KEY=TEST_KEY, profile=profile)
    gateway.invoke(_chat_request(profile.profile_id))
    events_json = json.dumps(
        [e.model_dump() for e in audit.events()], ensure_ascii=False, default=str
    )
    assert TEST_KEY not in events_json
    assert captured["headers"]["authorization"] == f"Bearer {TEST_KEY}"


def test_secret_not_in_url_or_payload() -> None:
    """SECURITY：TEST_KEY 不进入请求 URL/查询串/请求体（仅授权头）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider_ref="openai",
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        secret_ref="sec:openai",
        region="cn-east",
        price_revision=1,
    )
    captured = {"url": None, "body": None}

    def handler(request):
        captured["url"] = str(request.url)
        captured["body"] = request.content.decode()
        return httpx.Response(200, json=_ok_response())

    gateway, _ = _rich_stack([_grant()], handler, TEST_KEY=TEST_KEY, profile=profile)
    gateway.invoke(_chat_request(profile.profile_id))
    assert TEST_KEY not in captured["url"]
    assert TEST_KEY not in captured["body"]


def test_payload_content_absent_from_error_details() -> None:
    """SECURITY：结构化输出 schema 违规明细只含路径+规则（无原文/值）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider_ref="openai",
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        secret_ref="sec:openai",
        region="cn-east",
        price_revision=1,
    )
    schema = {
        "type": "object",
        "required": ["diagnosis"],
        "properties": {"diagnosis": {"type": "string"}},
    }

    def handler(request):
        return httpx.Response(
            200,
            json={
                "model": "gpt-x",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": '{"diagnosis": 42, "secret_note": "机密内容"}',
                        },
                    }
                ],
                "usage": {},
            },
        )

    gateway, _ = _rich_stack([_grant()], handler, TEST_KEY=TEST_KEY, profile=profile)
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id, json_schema=schema))
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    problem_text = json.dumps(exc.value.to_problem(), ensure_ascii=False)
    # AD-1：correlation_id 是随机 UUID，可能偶然含 "42"；它不是载荷值。
    # 值/原文泄露检查只针对非关联 ID 的明细，安全字段名仍在全文（含
    # correlation_id 的 problem_text）检查，安全属性不弱化。
    details_text = json.dumps(
        [d.model_dump() for d in exc.value.details if d.type != "correlation_id"],
        ensure_ascii=False,
    )
    assert "42" not in details_text and "机密内容" not in details_text
    assert "secret_note" not in problem_text


def test_request_payload_self_claimed_tenant_rejected() -> None:
    """SECURITY：载荷自证 tenant_id/roles → 构造即拒绝（禁止客户端自报身份）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(ValueError):
        ModelRequest(
            tenant_id=TENANT,
            profile_id=uuid4(),
            kind=ModelKind.CHAT,
            payload={"messages": [{"role": "user", "content": "x"}], "tenant_id": "t-evil"},
        )
    with pytest.raises(ValueError):
        ModelRequest(
            tenant_id=TENANT,
            profile_id=uuid4(),
            kind=ModelKind.CHAT,
            payload={"messages": [{"role": "user", "content": "x"}], "roles": ["admin"]},
        )


def test_redirect_refused_security_boundary() -> None:
    """SECURITY：提供商 3xx 重定向被拒（禁跨主机跳转，防外发逃逸）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider_ref="openai",
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        secret_ref="sec:openai",
        region="cn-east",
        price_revision=1,
    )
    gateway, _ = _rich_stack(
        [_grant()],
        lambda request: httpx.Response(302, headers={"Location": "https://evil.test/x"}),
        TEST_KEY=TEST_KEY,
        profile=profile,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert any(d.type == "redirect_refused" for d in exc.value.details)


def test_half_wired_governance_fail_closed() -> None:
    """SECURITY：治理端口半接入（仅外发无预算/仅预算无外发）→ fail-closed。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        price_revision=1,
    )
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: TEST_KEY),
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
        egress_guard=_test_guard(),
    )
    prices = PriceRegistry()
    prices.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile.profile_id,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=NOW,
        )
    )
    # 仅预算、无外发判定 → 外发 fail-closed（无 profile_id 走单画像兜底路由）。
    only_budget = GatewayPolicyPort(budget_checker=lambda r, p: None)
    gateway = ModelGateway(
        adapter,
        [profile],
        prices,
        only_budget,
        SecretProvider(lambda ref: TEST_KEY),
        egress_guard=_test_guard(),
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(
            ModelRequest(
                tenant_id=TENANT,
                kind=ModelKind.CHAT,
                payload={"messages": [{"role": "user", "content": "x"}]},
            )
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    # 仅外发、无预算 → 预算 fail-closed。
    only_egress = GatewayPolicyPort(egress_checker=lambda r, p: None)
    gateway2 = ModelGateway(
        adapter,
        [profile],
        prices,
        only_egress,
        SecretProvider(lambda ref: TEST_KEY),
        egress_guard=_test_guard(),
    )
    with pytest.raises(DomainError) as exc:
        gateway2.invoke(
            ModelRequest(
                tenant_id=TENANT,
                kind=ModelKind.CHAT,
                payload={"messages": [{"role": "user", "content": "x"}]},
            )
        )
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN


def test_lifecycle_hooks_missing_fail_closed_before_http() -> None:
    """SECURITY（F2 整改）：生命周期钩子缺失 → 外发前拒绝，零传输零结算。

    A18 §4-2 复现缺陷：仅 checker 无生命周期钩子时网关真实外发、假标
    settled。整改后：PRICE_UNKNOWN 拒绝、零 HTTP、无成功响应。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        price_revision=1,
    )
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: TEST_KEY),
        transport=httpx.MockTransport(handler),
        egress_guard=_test_guard(),
    )
    prices = PriceRegistry()
    prices.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile.profile_id,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=NOW,
        )
    )
    policy = GatewayPolicyPort(egress_checker=lambda r, p: None, budget_checker=lambda r, p: None)
    gateway = ModelGateway(
        adapter,
        [profile],
        prices,
        policy,
        SecretProvider(lambda ref: TEST_KEY),
        egress_guard=_test_guard(),
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(
            ModelRequest(
                tenant_id=TENANT,
                kind=ModelKind.CHAT,
                payload={"messages": [{"role": "user", "content": "x"}]},
            )
        )
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN
    assert calls["n"] == 0


def test_payload_model_override_rejected_before_http() -> None:
    """SECURITY（F1 整改）：载荷 model 覆盖（构造后篡改）→ 网关拒绝，零传输。

    A18 §4-1 复现缺陷：载荷 "model":"gpt-999-expensive" 实际外发覆盖名。
    整改后：构造期拒绝 + 网关层纵深防御拒绝，外发模型恒为画像注入值。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider_ref="openai",
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        secret_ref="sec:openai",
        region="cn-east",
        price_revision=1,
    )
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    gateway, _ = _rich_stack([_grant()], handler, profile=profile)
    tampered = _chat_request(profile.profile_id)
    # 构造后原地篡改 payload（绕过构造期校验，模拟载荷篡改）。
    tampered.payload["model"] = "gpt-999-expensive"
    with pytest.raises(DomainError) as exc:
        gateway.invoke(tampered)
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert calls["n"] == 0
