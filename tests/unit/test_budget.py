"""S02/WP-015 额度计费测试：预占/结算/释放/层级/未知计费（TC-015 POS/NEG 离线部分）。

归属: tests/unit/test_budget.py；分层契约见 specs/02 与 specs/contracts。
"""
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError
from industrial_ai.platform.resources import (
    BudgetService,
    Money,
    PriceRegistry,
    PriceRevision,
    ReservationStatus,
    UsageReceipt,
)

pytestmark = pytest.mark.unit

TENANT = uuid4()
ROOT_RUN = uuid4()
PROFILE = uuid4()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _registry():
    """注册价格版本（0.002/千输入 token，0.004/千输出）。"""
    registry = PriceRegistry()
    registry.register(
        PriceRevision(
            revision=1, model_profile_id=PROFILE, currency="CNY",
            input_per_1k=Decimal("0.002"), output_per_1k=Decimal("0.004"),
            effective_at=NOW,
        )
    )
    return registry


def _service():
    """构建预算服务。"""
    return BudgetService(_registry())


def test_reserve_and_settle_real_cost() -> None:
    """POS：按最坏输入预占，实际用量结算（账本平衡）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = _service()
    reservation = service.reserve(TENANT, ROOT_RUN, PROFILE, 10_000, 0)
    assert reservation.reserved.amount == Decimal("0.020")
    receipt = UsageReceipt(
        reservation_id=reservation.reservation_id, tenant_id=TENANT,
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
        reservation_id=reservation.reservation_id, tenant_id=TENANT,
        actual_tokens=100, actual_cost=Money(amount=Decimal("0.001"), currency="CNY"),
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
            TENANT, ROOT_RUN, PROFILE, 2_000, 0,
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
        TENANT, ROOT_RUN, PROFILE, 400, 0,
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
        reservation_id=reservation.reservation_id, tenant_id=TENANT,
        actual_tokens=10, actual_cost=Money(amount=Decimal("0.001"), currency="CNY"),
    )
    with pytest.raises(DomainError):
        service.settle(receipt)


def test_currency_mismatch_denied() -> None:
    """NEG：币种不一致加法拒绝（防隐式换汇）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(ValueError):
        Money(amount=Decimal("1"), currency="CNY").add(
            Money(amount=Decimal("1"), currency="USD")
        )
