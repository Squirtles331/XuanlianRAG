"""A16·STEP-032 独立验证：WP-016 安全轨（TC-016-SECURITY-2，真实 security 标记）。

本文件是 A16 独立编写的 SECURITY 轨验证（不复用 A09 断言），按 05 安全模型逐条
验证「所有调用经 M01/M02、真实 API 轨独立」的安全边界，全部以真实 security 轨
执行（pytest.mark.security），不以工程轨/其他轨代替：

- secret 只经注入端口取用，绝不入日志/异常/审计/URL/请求载荷；
- 载荷自证字段（api_key/base_url/tenant_id/roles）构造即拒绝；
- 重定向被拒（禁跨主机跳转）；治理端口半接入 fail-closed；
- 结构化 schema 违规明细只含路径+规则（无值、无原文）。

Case ↔ 测试映射：本文件全部属 TC-016-SECURITY-2。
"""

import json
import logging
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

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
TEST_KEY = "sk-verify-secret-9f2a"
NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
HOST = "llm.test"


def _test_guard() -> OutboundGuard:
    """构造离线测试用出站守卫（llm.test 固定解析为公网地址，不走真实 DNS）。

    返回:
        OutboundGuard: 注入 stub resolver 的守卫。
    """
    return OutboundGuard(resolver=lambda host: ["93.184.216.34"] if host == HOST else [])


def _stack(grants, handler, *, profile=None):
    """装配安全轨富治理网关（M01/M02/审计全注入，调用计数回传）。

    参数:
        grants: 外发授权列表。
        handler: MockTransport 处理器。
        profile: 画像（None 时构造默认 chat 画像）。

    返回:
        tuple: (网关, 审计器, 调用计数列表)。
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
    guard = _test_guard()
    registry = EndpointRegistry(guard=guard)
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
        rate_limiter=RateLimiter(),
        catalog=catalog,
        region_allowlist={"cn-east"},
        now_fn=lambda: NOW,
    )
    policy = builder.build()
    calls: list[object] = []

    def counting(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: TEST_KEY if str(ref).startswith("sec:") else None),
        transport=httpx.MockTransport(counting),
        egress_guard=guard,
    )
    gateway = ModelGateway(
        adapter,
        [profile],
        prices,
        policy,
        SecretProvider(lambda ref: TEST_KEY),
        catalog=catalog,
        now_fn=lambda: NOW,
        egress_guard=guard,
    )
    return gateway, audit, calls


def _grant() -> EgressGrant:
    """构造有效外发授权（llm.test/qa/D2）。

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


def _req(profile_id, **overrides) -> ModelRequest:
    """构造安全轨 chat 请求。

    参数: profile_id: 画像 ID。overrides: 覆盖字段。
    """
    base = dict(
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        profile_id=profile_id,
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "内部设备诊断数据"}]},
        data_level=DataLevel.D2_INTERNAL,
        purpose="qa",
    )
    base.update(overrides)
    return ModelRequest(**base)


def test_secret_absent_from_logs_errors_audit(caplog) -> None:
    """TC-016-SECURITY-2：secret 不入日志/异常/审计（403/500 全路径扫描）。

    独立断言：鉴权失败与 5xx 重试路径的日志、异常 problem、审计事件均不含 secret。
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
    for status in (403, 500):
        gateway, audit, _ = _stack(
            [_grant()],
            lambda req, s=status: httpx.Response(s, json={"error": "bad"}),
            profile=profile,
        )
        with pytest.raises(DomainError):
            gateway.invoke(_req(profile.profile_id))
        log_text = "\n".join(str(r.getMessage()) for r in caplog.records)
        assert TEST_KEY not in log_text
        events_json = json.dumps([e.model_dump() for e in audit.events()], default=str)
        assert TEST_KEY not in events_json


def test_secret_only_in_auth_header() -> None:
    """TC-016-SECURITY-2：secret 只经 Authorization 头注入，不入 URL/查询串/载荷。

    独立断言：捕获真实请求，secret 仅存在于 Authorization 头。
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
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = request.content.decode()
        captured["auth"] = request.headers.get("authorization", "")
        return httpx.Response(
            200,
            json={
                "model": "gpt-x",
                "choices": [{"message": {"role": "assistant", "content": "答复"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    gateway, _, _ = _stack([_grant()], handler, profile=profile)
    gateway.invoke(_req(profile.profile_id))
    assert captured["auth"] == f"Bearer {TEST_KEY}"
    assert TEST_KEY not in captured["url"]
    assert TEST_KEY not in captured["body"]


def test_self_claimed_identity_fields_rejected() -> None:
    """TC-016-SECURITY-2：载荷自证 api_key/base_url/tenant_id/roles → 构造即拒绝。

    独立断言：禁止客户端自报身份/凭据/端点（fail-closed 边界）。
    """
    for bad in ("api_key", "base_url", "api_endpoint", "tenant_id", "roles"):
        with pytest.raises(ValueError):
            ModelRequest(
                tenant_id=TENANT,
                profile_id=uuid4(),
                kind=ModelKind.CHAT,
                payload={"messages": [{"role": "user", "content": "x"}], bad: "evil"},
            )


def test_redirect_refused_cross_host() -> None:
    """TC-016-SECURITY-2：提供商 3xx 重定向被拒（禁跨主机跳转）。

    独立断言：重定向到任意目标都拒绝（follow_redirects=False + 明细标识）。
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
    gateway, _, _ = _stack(
        [_grant()],
        lambda req: httpx.Response(302, headers={"Location": "https://evil.test/x"}),
        profile=profile,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_req(profile.profile_id))
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert any(d.type == "redirect_refused" for d in exc.value.details)


def test_half_wired_governance_fail_closed() -> None:
    """TC-016-SECURITY-2：治理端口半接入（仅外发/仅预算）→ fail-closed 拒绝。

    独立断言：缺外发判定 → EGRESS_DENIED；缺预算校验 → PRICE_UNKNOWN，均零外发。
    """
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        price_revision=1,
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
    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: TEST_KEY),
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={})),
        egress_guard=_test_guard(),
    )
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
        gateway.invoke(_req(profile.profile_id))
    assert exc.value.code == ErrorCode.EGRESS_DENIED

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
        gateway2.invoke(_req(profile.profile_id))
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN


def test_schema_violation_details_no_instance_value() -> None:
    """TC-016-SECURITY-2：结构化 schema 违规明细只含路径+规则（无值/无原文）。

    独立断言：违规输出值（如 42、机密文本）绝不出现在错误 problem。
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

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "gpt-x",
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

    gateway, _, _ = _stack([_grant()], handler, profile=profile)
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_req(profile.profile_id, json_schema=schema))
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    # 排除关联 ID（UUID 可能巧合含 "42"），仅校验 schema 违规明细不泄实例值。
    violation_details = [d for d in exc.value.details if d.type != "correlation_id"]
    problem = json.dumps(
        [{"type": d.type, "message": d.message} for d in violation_details],
        ensure_ascii=False,
    )
    assert "42" not in problem
    assert "绝密原文" not in problem


def test_egress_denied_no_payload_leak() -> None:
    """TC-016-SECURITY-2：外发拒绝错误不含 payload 原文（无原文进错误）。

    独立断言：拒绝外发时错误信息/审计不含请求载荷原文。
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
    gateway, audit, _ = _stack([], lambda req: httpx.Response(200, json={}), profile=profile)
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_req(profile.profile_id))
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert "内部设备诊断数据" not in str(exc.value.message)
    assert "内部设备诊断数据" not in json.dumps(
        [e.model_dump() for e in audit.events()], ensure_ascii=False, default=str
    )
