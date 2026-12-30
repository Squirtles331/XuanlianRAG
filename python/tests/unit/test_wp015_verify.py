"""DS-0011｜STEP-030 WP-015 独立验证（OFFLINE · TC-015-POS / TC-015-NEG）。

本文件为 A16 独立验证测试，不照抄 A13 自测（tests/unit/test_budget.py）：
以冻结验收口径（根预算不超限、账本平衡、未知不伪造零）与 M02-R01/R02
逐条拆为断言，覆盖额度层级、原子预占、父子划拨、结算/释放/未知、限流/并发/
配额、价格版本 fail-closed 及可诊断错误。时间相关用例显式注入 FrozenClock，
不依赖真实墙钟；任意时刻可重复执行。

缺陷用例以 `test_defect_` 前缀标识并保留失败断言（不 xfail/skip），
对应 evidence/step-030-wp-015-verification.md 的缺陷清单；不修改 src/** 业务实现。
"""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.resources import (
    BudgetService,
    Money,
    PriceRegistry,
    PriceRevision,
    QuotaGovernor,
    QuotaLevel,
    QuotaPolicy,
    ReservationStatus,
    SlidingWindowRateLimiter,
    UsageReceipt,
)

# OFFLINE 轨：离线单测，禁公网（conftest 已阻断非回环 socket）。
pytestmark = pytest.mark.unit

_NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _registry(clock: FrozenClock | None = None) -> tuple[PriceRegistry, UUID]:
    """构建 CNY 价格注册表（input 0.002 / output 0.004 每千 token，revision=1）。

    参数: clock: 可选冻结时钟。 返回: (PriceRegistry, 模型画像 UUID)。
    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = uuid4()
    registry = PriceRegistry(clock)
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=_NOW,
        )
    )
    return registry, profile


def _governed(
    budget: Decimal,
    clock: FrozenClock | None = None,
    max_calls: int = 1000,
    max_concurrency: int = 100,
) -> tuple[BudgetService, UUID, UUID, UUID]:
    """构建绑定租户根预算/限流/并发治理器的预算服务（离线）。

    参数: budget: 根预算 Decimal；clock: 冻结时钟；max_calls/max_concurrency: 治理上限。
    返回: (BudgetService, tenant, root, profile)。异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = clock or FrozenClock(_NOW)
    tenant = uuid4()
    root = uuid4()
    registry, profile = _registry(clock)
    governor = QuotaGovernor(clock)
    governor.register(
        QuotaPolicy(
            tenant_id=tenant,
            level=QuotaLevel.TENANT,
            max_root_budget=Money(amount=budget, currency="CNY"),
            max_calls_per_minute=max_calls,
            max_concurrency=max_concurrency,
            price_revision=1,
        )
    )
    return BudgetService(registry, governor, clock), tenant, root, profile


def _assert_balanced(service: BudgetService, tenant, root, budget: Decimal) -> None:
    """断言根账本恒等式 available+committed+spent==budget 成立。

    参数: service/tenant/root: 账本定位；budget: 根预算。 返回: 无。
    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    ledger = service.ledger(tenant, root)
    assert ledger is not None, "根账本未初始化"
    total = ledger.available.amount + ledger.committed.amount + ledger.spent.amount
    assert total == budget, (
        f"账本不平衡: {ledger.available}+{ledger.committed}+{ledger.spent} != {budget}"
    )


# ---------------------------------------------------------------------------
# TC-015-POS（OFFLINE）正向：额度层级、reserve/settle/release/pending、限流、配额、价格版本
# ---------------------------------------------------------------------------


def test_root_budget_not_exceeded_exact_then_over() -> None:
    """TC-015-POS：根预算精确相等允许、超出即拒（根预算不超限）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.020"))
    first = service.reserve(tenant, root, profile, 10_000, 0)  # 精确 0.020
    assert first.reserved.amount == Decimal("0.020")
    # 余额归零后再预占 1 token（0.000002）必须被拒绝，且不产生负 available。
    with pytest.raises(DomainError) as exc:
        service.reserve(tenant, root, profile, 1, 0)
    assert exc.value.code == ErrorCode.QUOTA_EXCEEDED
    ledger = service.ledger(tenant, root)
    assert ledger is not None and ledger.available.amount == Decimal("0")
    assert ledger.committed.amount == Decimal("0.020")


def test_ledger_balance_identity_across_lifecycle() -> None:
    """TC-015-POS：reserve→settle→reserve→release 全程账本恒等式成立。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.050"))
    budget = Decimal("0.050")
    r1 = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    _assert_balanced(service, tenant, root, budget)
    service.settle(
        UsageReceipt(
            reservation_id=r1.reservation_id,
            tenant_id=tenant,
            actual_tokens=5_000,
            actual_cost=Money(amount=Decimal("0.010"), currency="CNY"),
        )
    )
    _assert_balanced(service, tenant, root, budget)
    r2 = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    _assert_balanced(service, tenant, root, budget)
    service.release(r2.reservation_id)
    _assert_balanced(service, tenant, root, budget)
    ledger = service.ledger(tenant, root)
    assert ledger is not None
    assert ledger.available.amount == Decimal("0.040")
    assert ledger.committed.amount == Decimal("0")
    assert ledger.spent.amount == Decimal("0.010")


def test_release_returns_full_available() -> None:
    """TC-015-POS：未用预留释放后 available 完全退回（账本平衡）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.050"))
    r = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    released = service.release(r.reservation_id)
    assert released.amount == Decimal("0.020")
    ledger = service.ledger(tenant, root)
    assert ledger is not None and ledger.available.amount == Decimal("0.050")
    assert ledger.committed.amount == Decimal("0")


def test_child_carve_multi_level_total_within_root() -> None:
    """TC-015-POS：父→子→孙多级划拨，父子合计不超根预算。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.020"))
    parent = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    child = service.reserve(
        tenant, root, profile, 4_000, 0, parent_reservation_id=parent.reservation_id
    )  # 0.008
    grandchild = service.reserve(
        tenant, root, profile, 2_000, 0, parent_reservation_id=child.reservation_id
    )  # 0.004
    assert grandchild.reserved.amount == Decimal("0.004")
    assert service.get(child.reservation_id).reserved.amount == Decimal("0.004")
    assert service.get(parent.reservation_id).reserved.amount == Decimal("0.012")
    # 多级划拨不新增 committed（仍为根预留 0.020）。
    ledger = service.ledger(tenant, root)
    assert ledger is not None and ledger.committed.amount == Decimal("0.020")


def test_quota_levels_resolution_wired() -> None:
    """TC-015-POS：租户/项目/Agent/根任务/节点/模型层级策略解析真正接入。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(_NOW)
    tenant, project, agent, root, profile = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    governor = QuotaGovernor(clock)

    def _policy(level: QuotaLevel, **kw) -> QuotaPolicy:
        """构造一条指定层级的配额策略（限流/并发可调）。"""
        return QuotaPolicy(
            tenant_id=tenant,
            level=level,
            max_root_budget=Money(amount=Decimal("1"), currency="CNY"),
            max_calls_per_minute=kw.get("max_calls", 1000),
            max_concurrency=kw.get("max_concurrency", 100),
            price_revision=1,
            **{k: v for k, v in kw.items() if k not in ("max_calls", "max_concurrency")},
        )

    governor.register(_policy(QuotaLevel.TENANT))
    governor.register(_policy(QuotaLevel.PROJECT, project_id=project))
    governor.register(_policy(QuotaLevel.AGENT, agent_id=agent))
    governor.register(_policy(QuotaLevel.ROOT_TASK, root_run_id=root))
    governor.register(_policy(QuotaLevel.NODE, node_id="node-1"))
    model = _policy(QuotaLevel.MODEL, model_profile_id=profile, max_calls=0)
    governor.register(model)
    # 层级解析：各层策略按 level 命中；模型层可再按 model_profile_id 细分。
    assert governor.policy_for(tenant, QuotaLevel.TENANT).level == QuotaLevel.TENANT
    assert governor.policy_for(tenant, QuotaLevel.PROJECT).level == QuotaLevel.PROJECT
    assert governor.policy_for(tenant, QuotaLevel.AGENT).level == QuotaLevel.AGENT
    assert governor.policy_for(tenant, QuotaLevel.ROOT_TASK).level == QuotaLevel.ROOT_TASK
    assert governor.policy_for(tenant, QuotaLevel.NODE).level == QuotaLevel.NODE
    assert governor.policy_for(tenant, QuotaLevel.MODEL, profile).policy_id == model.policy_id
    # 模型层限流真实生效（max_calls=0 → 首次即 RATE_LIMIT）。
    with pytest.raises(DomainError) as exc:
        governor.acquire(model)
    assert exc.value.code == ErrorCode.RATE_LIMIT


def test_concurrency_slot_released_on_failed_reserve() -> None:
    """TC-015-POS：预占失败时并发槽位被归还（异常释放，不泄漏槽位）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.001"), max_concurrency=1)
    # 两次预占均因超额失败；若槽位未归还，第二次应 RATE_LIMIT 而非 QUOTA_EXCEEDED。
    for _ in range(2):
        with pytest.raises(DomainError) as exc:
            service.reserve(tenant, root, profile, 1_000, 0)  # 0.002 > 0.001
        assert exc.value.code == ErrorCode.QUOTA_EXCEEDED


def test_price_highest_effective_revision_used() -> None:
    """TC-015-POS：按提供商与路由取最高有效价格版本，币种/Decimal 精确。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(_NOW)
    profile = uuid4()
    registry = PriceRegistry(clock)
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=_NOW,
        )
    )
    registry.register(
        PriceRevision(
            revision=2,
            model_profile_id=profile,
            currency="CNY",
            input_per_1k=Decimal("0.003"),
            output_per_1k=Decimal("0.005"),
            effective_at=_NOW,
        )
    )
    cost = registry.cost_of(profile, 1000, 1000)
    assert cost.amount == Decimal("0.008")  # 0.003 + 0.005，取 revision=2
    assert cost.currency == "CNY"


def test_money_rejects_non_finite() -> None:
    """TC-015-POS：金额 NaN/Inf 被拒绝（有限金额校验，禁 float 误差）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(ValidationError):
        Money(amount=Decimal("NaN"), currency="CNY")
    with pytest.raises(ValidationError):
        Money(amount=Decimal("Infinity"), currency="CNY")


def test_money_currency_normalized_and_add_mismatch() -> None:
    """TC-015-POS/NEG：币种规范化、空串拒绝、跨币种加法拒绝（防隐式换汇）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert Money(amount=Decimal("1"), currency=" CNY ").currency == "CNY"
    with pytest.raises(ValidationError):
        Money(amount=Decimal("1"), currency="   ")
    with pytest.raises(ValueError):
        Money(amount=Decimal("1"), currency="CNY").add(Money(amount=Decimal("1"), currency="USD"))


# ---------------------------------------------------------------------------
# TC-015-NEG（OFFLINE）反例与故障：并发超额、重复 receipt、子预算、超时未知费
# ---------------------------------------------------------------------------


def test_duplicate_receipt_idempotent_no_double_settle() -> None:
    """TC-015-NEG：同幂等键重复回执不重复扣款（返回既有结算结果）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.050"))
    r = service.reserve(tenant, root, profile, 1_000, 0)  # 0.002
    receipt = UsageReceipt(
        reservation_id=r.reservation_id,
        tenant_id=tenant,
        actual_tokens=100,
        actual_cost=Money(amount=Decimal("0.001"), currency="CNY"),
    )
    first = service.settle(receipt, idempotency_key="rcpt-1")
    second = service.settle(receipt, idempotency_key="rcpt-1")
    assert second.receipt_id == first.receipt_id
    ledger = service.ledger(tenant, root)
    assert ledger is not None and ledger.spent.amount == Decimal("0.001")


def test_settle_over_reserved_rejected() -> None:
    """TC-015-NEG：实际费用超出预留拒绝（禁止静默超额扣款）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.050"))
    r = service.reserve(tenant, root, profile, 1_000, 0)  # 0.002
    receipt = UsageReceipt(
        reservation_id=r.reservation_id,
        tenant_id=tenant,
        actual_tokens=1_000,
        actual_cost=Money(amount=Decimal("0.003"), currency="CNY"),
    )
    with pytest.raises(DomainError) as exc:
        service.settle(receipt)
    assert exc.value.code == ErrorCode.QUOTA_EXCEEDED


def test_settle_after_release_rejected() -> None:
    """TC-015-NEG：已释放预留禁止再结算（终态守卫）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.050"))
    r = service.reserve(tenant, root, profile, 1_000, 0)
    service.release(r.reservation_id)
    receipt = UsageReceipt(
        reservation_id=r.reservation_id,
        tenant_id=tenant,
        actual_tokens=10,
        actual_cost=Money(amount=Decimal("0.001"), currency="CNY"),
    )
    with pytest.raises(DomainError):
        service.settle(receipt)


def test_release_after_settle_rejected() -> None:
    """TC-015-NEG：已结算预留禁止再释放（终态守卫）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.050"))
    r = service.reserve(tenant, root, profile, 1_000, 0)
    service.settle(
        UsageReceipt(
            reservation_id=r.reservation_id,
            tenant_id=tenant,
            actual_tokens=100,
            actual_cost=Money(amount=Decimal("0.001"), currency="CNY"),
        )
    )
    with pytest.raises(DomainError):
        service.release(r.reservation_id)


def test_unknown_charge_pending_not_zero_and_release_denied() -> None:
    """TC-015-NEG：超时未知费转 PENDING 保留预留，绝不伪造零，且禁止释放。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.050"))
    r = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    pending = service.settle_unknown(r.reservation_id)
    assert pending.status == ReservationStatus.PENDING
    assert pending.reserved.amount == Decimal("0.020")
    ledger = service.ledger(tenant, root)
    assert ledger is not None and ledger.committed.amount == Decimal("0.020")
    with pytest.raises(DomainError):
        service.release(r.reservation_id)


def test_child_carve_beyond_parent_denied() -> None:
    """TC-015-NEG：子任务划拨超出父预留拒绝（父子合计不超根预算）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.020"))
    parent = service.reserve(tenant, root, profile, 1_000, 0)  # 0.002
    with pytest.raises(DomainError) as exc:
        service.reserve(
            tenant, root, profile, 2_000, 0, parent_reservation_id=parent.reservation_id
        )
    assert exc.value.code == ErrorCode.QUOTA_EXCEEDED


def test_child_carve_parent_missing_denied() -> None:
    """TC-015-NEG：父预留不存在时子划拨拒绝（可诊断失败）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.020"))
    with pytest.raises(DomainError) as exc:
        service.reserve(tenant, root, profile, 1_000, 0, parent_reservation_id=uuid4())
    assert exc.value.code == ErrorCode.QUOTA_EXCEEDED


def test_child_carve_parent_terminal_denied() -> None:
    """TC-015-NEG：父预留已终态（结算）后子划拨拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.020"))
    parent = service.reserve(tenant, root, profile, 1_000, 0)  # 0.002
    service.settle(
        UsageReceipt(
            reservation_id=parent.reservation_id,
            tenant_id=tenant,
            actual_tokens=100,
            actual_cost=Money(amount=Decimal("0.001"), currency="CNY"),
        )
    )
    with pytest.raises(DomainError):
        service.reserve(tenant, root, profile, 400, 0, parent_reservation_id=parent.reservation_id)


def test_child_carve_cross_currency_denied() -> None:
    """TC-015-NEG：子预留币种与父预留不一致拒绝（防隐式换汇）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(_NOW)
    profile = uuid4()
    usd_profile = uuid4()
    registry = PriceRegistry(clock)
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=_NOW,
        )
    )
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=usd_profile,
            currency="USD",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=_NOW,
        )
    )
    service = BudgetService(registry)
    tenant, root = uuid4(), uuid4()
    parent = service.reserve(tenant, root, profile, 1_000, 0)  # CNY 0.002
    with pytest.raises(DomainError) as exc:
        service.reserve(
            tenant, root, usd_profile, 400, 0, parent_reservation_id=parent.reservation_id
        )
    assert exc.value.code == ErrorCode.QUOTA_EXCEEDED


def test_unknown_price_refuses_paid_call() -> None:
    """TC-015-NEG：价格未知拒绝预占（不自动调用付费 API，PRICE_UNKNOWN）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = BudgetService(PriceRegistry())
    with pytest.raises(DomainError) as exc:
        service.reserve(uuid4(), uuid4(), uuid4(), 1_000, 0)
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN


def test_price_expired_fail_closed() -> None:
    """TC-015-NEG：价格版本已过期 fail-closed（禁止付费调用）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(_NOW)
    profile = uuid4()
    registry = PriceRegistry(clock)
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
            expires_at=datetime(2026, 12, 24, 0, 0, tzinfo=UTC),
        )
    )
    with pytest.raises(DomainError) as exc:
        registry.current(profile)
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN


def test_price_not_effective_fail_closed() -> None:
    """TC-015-NEG：价格版本未生效 fail-closed（禁止付费调用）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(_NOW)
    profile = uuid4()
    registry = PriceRegistry(clock)
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=datetime(2026, 12, 25, 0, 0, tzinfo=UTC),
        )
    )
    with pytest.raises(DomainError) as exc:
        registry.current(profile)
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN


def test_sliding_window_recovery_frozen_clock() -> None:
    """TC-015-NEG/POS：滑动窗口限流确定性验证，窗口推进后自动恢复。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(_NOW)
    limiter = SlidingWindowRateLimiter(clock)
    policy = QuotaPolicy(
        tenant_id=uuid4(),
        max_root_budget=Money(amount=Decimal("1"), currency="CNY"),
        max_calls_per_minute=2,
        max_concurrency=10,
        price_revision=1,
    )
    limiter.acquire(policy)
    limiter.acquire(policy)
    with pytest.raises(DomainError) as exc:
        limiter.acquire(policy)
    assert exc.value.code == ErrorCode.RATE_LIMIT
    clock.advance(61)
    limiter.acquire(policy)  # 窗口推进后恢复


def test_error_correlation_id_retryable_no_secret() -> None:
    """TC-015-NEG：错误为统一 TypedError，携带关联 ID 与可重试性，不含 secret。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _governed(Decimal("0.010"))
    with pytest.raises(DomainError) as exc:
        service.reserve(tenant, root, profile, 10_000, 0, trace_id="trace-123")
    err = exc.value
    assert err.code == ErrorCode.QUOTA_EXCEEDED
    assert err.retryable is True  # QUOTA_EXCEEDED 默认可重试
    assert any(d.type == "correlation_id" and d.message == "trace-123" for d in err.details)
    serialized = str(err.to_problem())
    assert "sk-" not in serialized
    assert "secret" not in serialized.lower()


# ---------------------------------------------------------------------------
# 缺陷用例（保留失败断言，不 xfail/skip）：对应证据文件缺陷清单
# ---------------------------------------------------------------------------


def test_defect_cross_tenant_child_carve_rejected() -> None:
    """缺陷 DEF-004（保留失败断言）：跨租户子划拨未拒绝（06 同租户关系约束）。

    specs/contracts/06 要求关系必须同租户；当前 BudgetService._reserve_locked
    仅校验父预留存在/终态/币种/金额，未校验 parent.tenant_id == 子 tenant_id。
    断言跨租户划拨应被拒绝；当前实现放行 → 失败（缺陷，交 A03/A13）。
    """
    registry, profile = _registry()
    service = BudgetService(registry)
    parent_tenant, child_tenant = uuid4(), uuid4()
    parent = service.reserve(parent_tenant, uuid4(), profile, 1_000, 0)  # 0.002
    with pytest.raises(DomainError):
        service.reserve(
            child_tenant, uuid4(), profile, 400, 0, parent_reservation_id=parent.reservation_id
        )


def test_defect_project_level_budget_not_enforced() -> None:
    """缺陷 DEF-005（保留失败断言）：项目层 max_root_budget 未接入根预算上限。

    M02-R01 要求租户/项目/Agent/根任务/节点/模型分层限额；当前 root_budget
    仅读取 TENANT 层策略，且 reserve 无 scope（项目/节点）入参，项目层更小
    预算上限不生效。断言项目层上限应拒绝超额预占；当前实现放行 → 失败（缺陷）。
    """
    clock = FrozenClock(_NOW)
    tenant, project, root, profile = uuid4(), uuid4(), uuid4(), uuid4()
    registry = PriceRegistry(clock)
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=_NOW,
        )
    )
    governor = QuotaGovernor(clock)
    governor.register(
        QuotaPolicy(
            tenant_id=tenant,
            level=QuotaLevel.TENANT,
            max_root_budget=Money(amount=Decimal("1.00"), currency="CNY"),
            max_calls_per_minute=1000,
            max_concurrency=100,
            price_revision=1,
        )
    )
    governor.register(
        QuotaPolicy(
            tenant_id=tenant,
            level=QuotaLevel.PROJECT,
            project_id=project,
            max_root_budget=Money(amount=Decimal("0.010"), currency="CNY"),
            max_calls_per_minute=1000,
            max_concurrency=100,
            price_revision=1,
        )
    )
    service = BudgetService(registry, governor, clock)
    # 0.020 在租户预算内但超出项目预算 0.010，分层限额下应被拒绝。
    with pytest.raises(DomainError):
        service.reserve(tenant, root, profile, 10_000, 0)
