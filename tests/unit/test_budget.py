"""S02/WP-015 额度计费测试：预占/结算/释放/层级/未知计费（TC-015 POS/NEG 离线部分）。

归属: tests/unit/test_budget.py；分层契约见 specs/02 与 specs/contracts。
"""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError
from industrial_ai.platform.resources import (
    BudgetService,
    ConcurrencyLimiter,
    Money,
    PriceRegistry,
    PriceRevision,
    QuotaLevel,
    QuotaPolicy,
    ReservationStatus,
    SlidingWindowRateLimiter,
    UsageReceipt,
)
from industrial_ai.platform.resources.quota import QuotaGovernor

pytestmark = pytest.mark.unit

TENANT = uuid4()
ROOT_RUN = uuid4()
PROFILE = uuid4()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _registry(clock: FrozenClock | None = None):
    """注册价格版本（0.002/千输入 token，0.004/千输出）。"""
    registry = PriceRegistry(clock)
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=PROFILE,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=NOW,
        )
    )
    return registry


def _service():
    """构建预算服务。"""
    return BudgetService(_registry())


def _governor(
    budget: Decimal,
    max_calls: int = 1000,
    max_concurrency: int = 100,
    clock: FrozenClock | None = None,
) -> QuotaGovernor:
    """构建带租户根预算策略的配额治理器（限流/并发可调）。"""
    governor = QuotaGovernor(clock)
    governor.register(
        QuotaPolicy(
            tenant_id=TENANT,
            level=QuotaLevel.TENANT,
            max_root_budget=Money(amount=budget, currency="CNY"),
            max_calls_per_minute=max_calls,
            max_concurrency=max_concurrency,
            price_revision=1,
        )
    )
    return governor


def _governed_service(
    budget: Decimal,
    max_calls: int = 1000,
    max_concurrency: int = 100,
    clock: FrozenClock | None = None,
) -> BudgetService:
    """构建绑定配额治理器与可选冻结时钟的预算服务。"""
    return BudgetService(
        _registry(clock),
        _governor(budget, max_calls, max_concurrency, clock),
        clock,
    )


def test_reserve_and_settle_real_cost() -> None:
    """POS：按最坏输入预占，实际用量结算（账本平衡）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _service()
    reservation = service.reserve(TENANT, ROOT_RUN, PROFILE, 10_000, 0)
    assert reservation.reserved.amount == Decimal("0.020")
    receipt = UsageReceipt(
        reservation_id=reservation.reservation_id,
        tenant_id=TENANT,
        actual_tokens=5_000,
        actual_cost=Money(amount=Decimal("0.010"), currency="CNY"),
    )
    settled = service.settle(receipt)
    assert settled.status == ReservationStatus.SETTLED
    assert service.get(reservation.reservation_id).status == ReservationStatus.SETTLED


def test_duplicate_receipt_no_double_charge() -> None:
    """NEG：同一幂等键重复回执不重复结算（返回既有结果）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _service()
    reservation = service.reserve(TENANT, ROOT_RUN, PROFILE, 1_000, 0)
    receipt = UsageReceipt(
        reservation_id=reservation.reservation_id,
        tenant_id=TENANT,
        actual_tokens=100,
        actual_cost=Money(amount=Decimal("0.001"), currency="CNY"),
    )
    first = service.settle(receipt, idempotency_key="rcpt-1")
    second = service.settle(receipt, idempotency_key="rcpt-1")
    assert second.receipt_id == first.receipt_id


def test_release_unused_reservation() -> None:
    """POS：未用预留释放返回余额。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _service()
    reservation = service.reserve(TENANT, ROOT_RUN, PROFILE, 1_000, 0)
    released = service.release(reservation.reservation_id)
    assert released.amount == Decimal("0.002")


def test_child_carve_beyond_parent_denied() -> None:
    """NEG：子任务划拨超出父预留拒绝（父子合计不超根预算）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _service()
    parent = service.reserve(TENANT, ROOT_RUN, PROFILE, 1_000, 0)
    with pytest.raises(DomainError) as exc:
        service.reserve(
            TENANT,
            ROOT_RUN,
            PROFILE,
            2_000,
            0,
            parent_reservation_id=parent.reservation_id,
        )
    assert exc.value.code.value == "QUOTA_EXCEEDED"


def test_child_carve_within_parent_allowed() -> None:
    """POS：父预留划拨子任务（合计恒等）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _service()
    parent = service.reserve(TENANT, ROOT_RUN, PROFILE, 1_000, 0)
    child = service.reserve(
        TENANT,
        ROOT_RUN,
        PROFILE,
        400,
        0,
        parent_reservation_id=parent.reservation_id,
    )
    assert child.reserved.amount == Decimal("0.0008")
    assert service.get(parent.reservation_id).reserved.amount == Decimal("0.0012")


def test_unknown_price_refuses_paid_call() -> None:
    """NEG：价格未知拒绝预占（不自动调用付费 API）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    empty = BudgetService(PriceRegistry())
    with pytest.raises(DomainError) as exc:
        empty.reserve(TENANT, ROOT_RUN, uuid4(), 1_000, 0)
    assert exc.value.code.value == "PRICE_UNKNOWN"


def test_unknown_charge_goes_pending_not_zero() -> None:
    """NEG：流中断未知费用转 PENDING 对账，不伪造零成本。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _service()
    reservation = service.reserve(TENANT, ROOT_RUN, PROFILE, 1_000, 0)
    pending = service.settle_unknown(reservation.reservation_id)
    assert pending.status == ReservationStatus.PENDING
    assert pending.reserved.amount == Decimal("0.002")
    with pytest.raises(DomainError):
        service.release(reservation.reservation_id)


def test_settle_after_release_denied() -> None:
    """NEG：已终态预留禁止再结算。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _service()
    reservation = service.reserve(TENANT, ROOT_RUN, PROFILE, 1_000, 0)
    service.release(reservation.reservation_id)
    receipt = UsageReceipt(
        reservation_id=reservation.reservation_id,
        tenant_id=TENANT,
        actual_tokens=10,
        actual_cost=Money(amount=Decimal("0.001"), currency="CNY"),
    )
    with pytest.raises(DomainError):
        service.settle(receipt)


def test_currency_mismatch_denied() -> None:
    """NEG：币种不一致加法拒绝（防隐式换汇）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(ValueError):
        Money(amount=Decimal("1"), currency="CNY").add(Money(amount=Decimal("1"), currency="USD"))


def test_root_budget_not_exceeded() -> None:
    """POS/NEG：根预算不超限（剩余不足时超额预占拒绝）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _governed_service(Decimal("0.050"))
    service.reserve(TENANT, ROOT_RUN, PROFILE, 10_000, 0)  # 0.020 占 0.030 剩余
    with pytest.raises(DomainError) as exc:
        service.reserve(TENANT, ROOT_RUN, PROFILE, 20_000, 0)  # 0.040 > 0.030
    assert exc.value.code.value == "QUOTA_EXCEEDED"


def test_ledger_balance_after_settle() -> None:
    """POS：结算释放未用余额，available+committed+spent 恒等根预算（账本平衡）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _governed_service(Decimal("0.050"))
    reservation = service.reserve(TENANT, ROOT_RUN, PROFILE, 10_000, 0)  # 0.020
    receipt = UsageReceipt(
        reservation_id=reservation.reservation_id,
        tenant_id=TENANT,
        actual_tokens=5_000,
        actual_cost=Money(amount=Decimal("0.010"), currency="CNY"),
    )
    service.settle(receipt)
    ledger = service.ledger(TENANT, ROOT_RUN)
    assert ledger is not None
    assert ledger.available.amount == Decimal("0.040")
    assert ledger.committed.amount == Decimal("0")
    assert ledger.spent.amount == Decimal("0.010")
    assert ledger.available.amount + ledger.committed.amount + ledger.spent.amount == Decimal(
        "0.050"
    )


def test_ledger_balance_after_release() -> None:
    """POS：释放未用预留退回 available（账本平衡）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _governed_service(Decimal("0.050"))
    reservation = service.reserve(TENANT, ROOT_RUN, PROFILE, 10_000, 0)  # 0.020
    service.release(reservation.reservation_id)
    ledger = service.ledger(TENANT, ROOT_RUN)
    assert ledger is not None
    assert ledger.available.amount == Decimal("0.050")
    assert ledger.committed.amount == Decimal("0")


def test_unknown_pending_keeps_reserved_not_zero() -> None:
    """NEG：未知计费转 PENDING 保留预留金额（账本 committed 不归零）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _governed_service(Decimal("0.050"))
    reservation = service.reserve(TENANT, ROOT_RUN, PROFILE, 10_000, 0)  # 0.020
    pending = service.settle_unknown(reservation.reservation_id)
    assert pending.status == ReservationStatus.PENDING
    assert pending.reserved.amount == Decimal("0.020")
    ledger = service.ledger(TENANT, ROOT_RUN)
    assert ledger is not None and ledger.committed.amount == Decimal("0.020")


def test_child_carve_does_not_add_to_root_budget() -> None:
    """POS/NEG：子任务划拨不新增 committed（父子合计不超根预算）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _governed_service(Decimal("0.020"))
    parent = service.reserve(TENANT, ROOT_RUN, PROFILE, 10_000, 0)  # 0.020
    child = service.reserve(
        TENANT,
        ROOT_RUN,
        PROFILE,
        4_000,
        0,
        parent_reservation_id=parent.reservation_id,
    )
    assert child.reserved.amount == Decimal("0.008")
    ledger = service.ledger(TENANT, ROOT_RUN)
    assert ledger is not None and ledger.committed.amount == Decimal("0.020")
    assert ledger.available.amount == Decimal("0")
    with pytest.raises(DomainError) as exc:
        service.reserve(TENANT, ROOT_RUN, PROFILE, 1_000, 0)
    assert exc.value.code.value == "QUOTA_EXCEEDED"


def test_settle_over_reserved_denied() -> None:
    """NEG：实际费用超出预留拒绝（禁止静默超额扣款）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _governed_service(Decimal("0.050"))
    reservation = service.reserve(TENANT, ROOT_RUN, PROFILE, 1_000, 0)  # 0.002
    receipt = UsageReceipt(
        reservation_id=reservation.reservation_id,
        tenant_id=TENANT,
        actual_tokens=1_000,
        actual_cost=Money(amount=Decimal("0.003"), currency="CNY"),
    )
    with pytest.raises(DomainError) as exc:
        service.settle(receipt)
    assert exc.value.code.value == "QUOTA_EXCEEDED"


def test_price_expired_fail_closed() -> None:
    """NEG：价格版本已过期禁止付费调用（PRICE_UNKNOWN）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    registry = PriceRegistry(FrozenClock(NOW))
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=PROFILE,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
            expires_at=datetime(2026, 12, 24, 0, 0, tzinfo=UTC),
        )
    )
    with pytest.raises(DomainError) as exc:
        registry.current(PROFILE)
    assert exc.value.code.value == "PRICE_UNKNOWN"


def test_price_not_yet_effective_fail_closed() -> None:
    """NEG：价格版本未生效禁止付费调用（PRICE_UNKNOWN）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    registry = PriceRegistry(FrozenClock(NOW))
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=PROFILE,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=datetime(2026, 12, 25, 0, 0, tzinfo=UTC),
        )
    )
    with pytest.raises(DomainError) as exc:
        registry.current(PROFILE)
    assert exc.value.code.value == "PRICE_UNKNOWN"


def test_price_revision_validation() -> None:
    """POS/NEG：按版本号校验价格存在且有效（未知版本拒绝）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    registry = _registry(FrozenClock(NOW))
    assert registry.revision(PROFILE, 1).revision == 1
    with pytest.raises(DomainError) as exc:
        registry.revision(PROFILE, 99)
    assert exc.value.code.value == "PRICE_UNKNOWN"


def test_sliding_window_rate_limit() -> None:
    """POS/NEG：滑动窗口限流（窗口推进后自动恢复）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(NOW)
    limiter = SlidingWindowRateLimiter(clock)
    policy = QuotaPolicy(
        tenant_id=TENANT,
        max_root_budget=Money(amount=Decimal("1"), currency="CNY"),
        max_calls_per_minute=2,
        max_concurrency=10,
        price_revision=1,
    )
    limiter.acquire(policy)
    limiter.acquire(policy)
    with pytest.raises(DomainError) as exc:
        limiter.acquire(policy)
    assert exc.value.code.value == "RATE_LIMIT"
    clock.advance(61)
    limiter.acquire(policy)  # 窗口推进后恢复


def test_concurrency_limit() -> None:
    """POS/NEG：并发限制（在途超限拒绝，释放后归还）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    limiter = ConcurrencyLimiter()
    policy = QuotaPolicy(
        tenant_id=TENANT,
        max_root_budget=Money(amount=Decimal("1"), currency="CNY"),
        max_calls_per_minute=100,
        max_concurrency=1,
        price_revision=1,
    )
    limiter.acquire(policy)
    with pytest.raises(DomainError) as exc:
        limiter.acquire(policy)
    assert exc.value.code.value == "RATE_LIMIT"
    limiter.release(policy)
    limiter.acquire(policy)  # 归还后可再获取


def test_reserve_rate_limited_via_service() -> None:
    """NEG：预算服务内限流（rate=1/分钟，第二次预占被 RATE_LIMIT 拒绝）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(NOW)
    service = _governed_service(Decimal("1"), max_calls=1, max_concurrency=10, clock=clock)
    service.reserve(TENANT, ROOT_RUN, PROFILE, 1_000, 0)
    with pytest.raises(DomainError) as exc:
        service.reserve(TENANT, ROOT_RUN, PROFILE, 1_000, 0)
    assert exc.value.code.value == "RATE_LIMIT"


def test_correlation_id_in_error_details() -> None:
    """NEG：超额拒绝错误携带关联 ID（可诊断，M02-R02 关联 ID）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _governed_service(Decimal("0.010"))
    with pytest.raises(DomainError) as exc:
        service.reserve(TENANT, ROOT_RUN, PROFILE, 10_000, 0, trace_id="trace-123")
    assert exc.value.code.value == "QUOTA_EXCEEDED"
    assert any(d.type == "correlation_id" and d.message == "trace-123" for d in exc.value.details)


def test_currency_mismatch_root_budget_denied() -> None:
    """NEG：预留币种与根预算不一致拒绝（防隐式换汇）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    usd_profile = uuid4()
    registry = PriceRegistry()
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=usd_profile,
            currency="USD",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=NOW,
        )
    )
    service = BudgetService(registry, _governor(Decimal("0.050")))
    with pytest.raises(DomainError) as exc:
        service.reserve(TENANT, ROOT_RUN, usd_profile, 1_000, 0)
    assert exc.value.code.value == "QUOTA_EXCEEDED"


def test_error_message_contains_no_secret() -> None:
    """NEG：错误结构不泄漏 secret/原文（无密钥前缀）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = BudgetService(PriceRegistry())
    with pytest.raises(DomainError) as exc:
        service.reserve(TENANT, ROOT_RUN, uuid4(), 1_000, 0)
    serialized = str(exc.value.to_problem())
    assert "sk-" not in serialized
    assert "secret" not in serialized.lower()
