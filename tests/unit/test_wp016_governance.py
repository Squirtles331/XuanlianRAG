"""S02/WP-016 治理门禁测试（TC-016-POS/NEG/SECURITY-2 核心断言：所有调用经 M01/M02）。

富治理装配（M01 EgressPolicy/AuditWriter + M02 BudgetService 真实对象）：
- 外发授权缺失/分级超授权/用途不匹配/区域未批准 → 拒绝且传输零调用；
- 用途未获提供商批准/提供商停用/主体缺失 → fail-closed；
- 价格未知 → PRICE_UNKNOWN 拒绝（不自动付费调用）；
- 子任务划拨超父预留 → QUOTA_EXCEEDED 拒绝；
- 成功结算实际用量（幂等回执，重复结算不重复扣款）；
- 失败释放预留、取消费用未知转 PENDING；
- 速率/并发配额扣减一致（限流拒绝发生在调用前）；
- 回退/拒绝审计 append-only 可追溯。
"""

import threading
from uuid import uuid4

import httpx
import pytest
from _wp016_helpers import (
    TEST_AGENT,
    FakeClock,
    build_rich_stack,
    make_chat_profile,
    make_grant,
    reservation_states,
)

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import ModelKind, ModelRequest, RateLimiter
from industrial_ai.platform.resources import ReservationStatus
from industrial_ai.platform.security import DataLevel

pytestmark = pytest.mark.unit

TENANT = uuid4()
PRINCIPAL = uuid4()


def _chat_request(profile_id, **overrides):
    """构造富治理用 chat 请求（主体/用途齐全）。

    参数: profile_id: 画像 ID。overrides: 覆盖字段。
    """
    base = dict(
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        profile_id=profile_id,
        agent_ref=TEST_AGENT,
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "诊断帮助"}]},
        data_level=DataLevel.D2_INTERNAL,
        purpose="qa",
    )
    base.update(overrides)
    return ModelRequest(**base)


def _ok_response():
    """构造成功 chat 响应（含 provider 请求 ID 与 usage）。

    返回: dict: OpenAI 兼容响应。
    """
    return {
        "id": "cmpl-123",
        "model": "gpt-x",
        "choices": [{"message": {"role": "assistant", "content": "答复"}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 50},
    }


def test_egress_denied_no_http_call() -> None:
    """NEG：无外发授权 → EGRESS_DENIED（fail-closed），传输零调用，审计拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    gateway, _, audit, _, _ = build_rich_stack(
        [profile], [], handler, tenant_id=TENANT, principal_id=PRINCIPAL
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert calls["n"] == 0
    assert any(e.action == "model_gateway.invoke" and not e.allowed for e in audit.events())


def test_data_level_above_profile_ceiling_denied() -> None:
    """NEG：数据分级超出画像外发上限 → DATA_RESTRICTED（网关前置，零调用）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile(data_level_ceiling=DataLevel.D1_PUBLIC)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    gateway, _, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.DATA_RESTRICTED
    assert calls["n"] == 0


def test_purpose_not_approved_by_provider_denied() -> None:
    """NEG：用途未获提供商批准 → EGRESS_DENIED（画像批准清单 fail-closed）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    # 清除通配用途：provider 批准清单仅 ("other",)，qa 用途被拒。
    profile = profile.model_copy(update={"approved_purposes": ("other",)})
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    gateway, _, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert calls["n"] == 0


def test_region_not_approved_denied() -> None:
    """NEG：提供商区域不在批准清单 → EGRESS_DENIED（区域批准 fail-closed）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    gateway, _, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        region_allowlist={"cn-north"},
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert calls["n"] == 0


def test_missing_principal_denied() -> None:
    """NEG：调用主体缺失 → EGRESS_DENIED（不可自证身份，零调用）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    gateway, _, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id, principal_id=None))
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert calls["n"] == 0


def test_disabled_provider_denied() -> None:
    """NEG：提供商停用 → PROVIDER_UNAVAILABLE（目录 resolve fail-closed）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    gateway, _, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    # 直接停用目录中的提供商画像（构造路径一致）。
    gateway._catalog._providers["openai"] = gateway._catalog._providers["openai"].model_copy(
        update={"enabled": False}
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert calls["n"] == 0


def test_price_unknown_fail_closed() -> None:
    """NEG：价格版本缺失 → PRICE_UNKNOWN（M02 前置拒绝，不自动付费调用）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    gateway, _, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    # 移除价格注册：预算前置校验必须失败（价格未知禁止付费调用）。
    gateway._prices._prices.clear()
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN
    assert calls["n"] == 0


def test_child_exceeds_parent_reservation_denied() -> None:
    """NEG：子任务划拨超出父预留 → QUOTA_EXCEEDED（M02 原子判定，零调用）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    # 极小父预留（不足最坏费用），子调用划拨必须被拒绝。
    parent = budget.reserve(
        tenant_id=TENANT,
        root_run_id=uuid4(),
        model_profile_id=profile.profile_id,
        worst_input_tokens=1,
        worst_output_tokens=1,
        call_count=1,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id, reservation_id=parent.reservation_id))
    assert exc.value.code == ErrorCode.QUOTA_EXCEEDED
    assert calls["n"] == 0


def test_success_settles_actual_usage_idempotent() -> None:
    """POS：成功后按实际用量结算；同一回执幂等键重复结算不重复扣款。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()

    def handler(request):
        return httpx.Response(200, json=_ok_response())

    gateway, budget, audit, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    response = gateway.invoke(_chat_request(profile.profile_id))
    assert response.input_tokens == 100 and response.output_tokens == 50
    assert reservation_states(budget) == [ReservationStatus.SETTLED.value]
    # 幂等键：provider 请求 ID + 请求 ID；重复结算同一键返回既有回执。
    receipt = next(iter(budget._receipts.values()))
    key = f"cmpl-123:{response.request_id}"
    again = budget.settle(receipt, idempotency_key=key)
    assert again.receipt_id == receipt.receipt_id
    assert len(budget._receipts) == 1
    assert any(e.action == "model_gateway.invoke" and e.allowed for e in audit.events())


def test_failure_releases_reservation() -> None:
    """NEG：5xx 耗尽重试 → PROVIDER_UNAVAILABLE，预留释放（账本 RELEASED）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()

    def handler(request):
        return httpx.Response(500, json={"error": "boom"})

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert reservation_states(budget) == [ReservationStatus.RELEASED.value]


def test_cancel_unknown_cost_pending() -> None:
    """NEG：取消（费用未知）→ EFFECT_UNKNOWN + 预留转 PENDING 对账。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id), should_cancel=lambda: True)
    assert exc.value.code == ErrorCode.EFFECT_UNKNOWN
    assert calls["n"] == 0
    assert reservation_states(budget) == [ReservationStatus.PENDING.value]


def test_rate_limit_rejects_before_call() -> None:
    """NEG：速率配额（每分钟 1 次）超限 → RATE_LIMIT，第二次调用零传输。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile(rate_limit_per_minute=1, concurrency_limit=2)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    gateway, _, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    first = gateway.invoke(_chat_request(profile.profile_id))
    assert first.content == "答复"
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.RATE_LIMIT
    assert calls["n"] == 1


def test_concurrency_limit_enforced_and_symmetric() -> None:
    """NEG：并发配额超限拒绝，释放后恢复（扣减一致）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    limiter = RateLimiter(clock=FakeClock())
    profile = make_chat_profile(concurrency_limit=1, rate_limit_per_minute=100)
    limiter.configure(TENANT, profile)
    limiter.acquire(TENANT, profile)
    with pytest.raises(DomainError) as exc:
        limiter.acquire(TENANT, profile)
    assert exc.value.code == ErrorCode.QUOTA_EXCEEDED
    limiter.release(TENANT, profile)
    limiter.acquire(TENANT, profile)  # 释放后可再次占用（扣减一致）
    limiter.release(TENANT, profile)


def test_secret_missing_rich_stack_fail_closed() -> None:
    """NEG：密钥端口无密钥 → PROVIDER_AUTH（fail-closed，零传输）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json=_ok_response())

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        secret=None,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.PROVIDER_AUTH
    assert calls["n"] == 0
    assert reservation_states(budget) == [ReservationStatus.RELEASED.value]


def test_concurrency_limit_no_oversell_under_threads() -> None:
    """NEG（F5 整改）：并发=1 时多线程竞争只允许 1 个占用（无超卖）。

    锁保护下「先查后写」原子化：20 线程同时 acquire，恰好 1 个成功、
    19 个 QUOTA_EXCEEDED；速率窗口与在途计数均不超卖。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    limiter = RateLimiter(clock=FakeClock())
    profile = make_chat_profile(concurrency_limit=1, rate_limit_per_minute=1000)
    limiter.configure(TENANT, profile)
    results: list[str] = []
    barrier = threading.Barrier(20)

    def worker() -> None:
        """竞争线程：栅栏对齐后同时申请占用。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        barrier.wait()
        try:
            limiter.acquire(TENANT, profile)
            results.append("ok")
        except DomainError as exc:
            results.append(exc.code.value)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count("ok") == 1
    assert results.count(ErrorCode.QUOTA_EXCEEDED.value) == 19


def test_region_allowlist_default_denies_egress() -> None:
    """NEG（F3 整改）：区域白名单缺省（None）→ 外发拒绝（不再跳过校验）。

    直接以 region_allowlist=None 装配治理端口：区域校验在 M01 判定前，
    缺省即拒绝（dummy M01/M02 不会被触达）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from _wp016_helpers import make_test_guard

    from industrial_ai.platform.model_gateway import (
        EndpointRegistry,
        ProviderCatalog,
        ProviderEndpoint,
        ProviderProfile,
        StandardGovernancePort,
    )

    profile = make_chat_profile()
    guard = make_test_guard()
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
    builder = StandardGovernancePort(
        egress_policy=object(),  # 区域校验先于 M01 判定，不会触达
        grants_loader=lambda t, s, p: [],
        budget_service=object(),
        prices=object(),
        audit_writer=object(),
        rate_limiter=object(),
        catalog=catalog,
        region_allowlist=None,
    )
    port = builder.build()
    with pytest.raises(DomainError) as exc:
        port.check_egress(_chat_request(profile.profile_id), profile)
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_inline_endpoint_denied_by_production_governance() -> None:
    """NEG（F9 整改）：内联端点（无提供商画像批准）经生产治理端口外发被拒。

    生产必须注入已发布 ProviderProfile；缺省内联目录/通配用途不得经
    StandardGovernancePort 静默绕过审批（生产硬闸落在治理端口）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from _wp016_helpers import make_test_guard

    from industrial_ai.platform.model_gateway import (
        EndpointRegistry,
        ProviderCatalog,
        StandardGovernancePort,
    )

    profile = make_chat_profile()
    guard = make_test_guard()
    registry = EndpointRegistry(guard=guard)
    # 目录未登记任何提供商且显式启用内联回退：resolve 走内联路径
    # （provider=None）——治理端口必须拒绝。
    catalog = ProviderCatalog(registry=registry, allow_inline=True)
    builder = StandardGovernancePort(
        egress_policy=object(),  # 内联拒绝先于 M01 判定，不会触达
        grants_loader=lambda t, s, p: [],
        budget_service=object(),
        prices=object(),
        audit_writer=object(),
        rate_limiter=object(),
        catalog=catalog,
        region_allowlist={"cn-east"},
    )
    port = builder.build()
    with pytest.raises(DomainError) as exc:
        port.check_egress(_chat_request(profile.profile_id), profile)
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_intermediate_retry_attempts_audited() -> None:
    """POS（F6 整改）：同预留内 5xx 中间尝试登记审计（未知费用可追溯）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json=_ok_response())

    gateway, _, audit, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    gateway.invoke(_chat_request(profile.profile_id))
    attempts = [e for e in audit.events() if e.action == "model_gateway.attempt"]
    assert len(attempts) == 2
    assert all(e.details and e.details.get("attempt_no") in (1, 2) for e in attempts)
    assert any(e.details.get("reason") == "server_error" for e in attempts)
