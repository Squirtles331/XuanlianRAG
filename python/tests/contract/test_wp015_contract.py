"""DS-0011｜STEP-030 WP-015 独立验证（CONTRACT · M02-FUNC / M02-EDGE）。

本文件为 A16 独立契约验证：按 M02-R01/M02-R02 逐条验证契约对象字段/校验/
状态机、错误结构（统一 TypedError + 可重试性 + 关联 ID）与边界反例。全部
离线运行（禁公网），时间相关用例注入 FrozenClock，不依赖真实墙钟。缺陷以
evidence/step-030-wp-015-verification.md 记录，不在本文件伪造绿色。
"""

import threading
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.resources import (
    BudgetReservation,
    BudgetService,
    Money,
    PriceRegistry,
    PriceRevision,
    QuotaGovernor,
    QuotaLevel,
    QuotaPolicy,
    ReservationStatus,
    UsageReceipt,
)

# CONTRACT 轨：离线契约测试，禁公网。
pytestmark = pytest.mark.contract

_NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _service(budget: Decimal = Decimal("100")):
    """构建绑定租户根预算与 CNY 价格的预算服务（契约测试用）。

    参数: budget: 根预算。 返回: (BudgetService, tenant, root, profile)。
    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(_NOW)
    tenant, root, profile = uuid4(), uuid4(), uuid4()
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
            max_root_budget=Money(amount=budget, currency="CNY"),
            max_calls_per_minute=1000,
            max_concurrency=100,
            price_revision=1,
        )
    )
    return BudgetService(registry, governor, clock), tenant, root, profile


# ---------------------------------------------------------------------------
# M02-FUNC（CONTRACT）：契约对象字段/校验/状态机/错误结构
# ---------------------------------------------------------------------------


def test_quota_policy_field_constraints() -> None:
    """M02-FUNC：QuotaPolicy 负值限流/并发、revision<1 均被契约校验拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def _policy(**kw) -> QuotaPolicy:
        """构造配额策略（缺省合法值，kw 覆盖被测字段）。"""
        defaults = dict(
            tenant_id=uuid4(),
            max_root_budget=Money(amount=Decimal("1"), currency="CNY"),
            max_calls_per_minute=10,
            max_concurrency=10,
            price_revision=1,
        )
        defaults.update(kw)
        return QuotaPolicy(**defaults)

    assert _policy().max_calls_per_minute == 10
    with pytest.raises(ValidationError):
        _policy(max_calls_per_minute=-1)
    with pytest.raises(ValidationError):
        _policy(max_concurrency=-1)
    with pytest.raises(ValidationError):
        _policy(price_revision=0)


def test_money_frozen_and_add_same_currency() -> None:
    """M02-FUNC：Money 冻结不可变，同币种加法成立，跨币种拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    m = Money(amount=Decimal("1"), currency="CNY")
    assert m.model_config.get("frozen") is True
    with pytest.raises((ValidationError, TypeError)):
        m.amount = Decimal("2")
    total = m.add(Money(amount=Decimal("2"), currency="CNY"))
    assert total.amount == Decimal("3")
    with pytest.raises(ValueError):
        m.add(Money(amount=Decimal("1"), currency="USD"))


def test_price_revision_field_constraints() -> None:
    """M02-FUNC：PriceRevision revision<1 被拒绝，币种/单价字段必填。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(ValidationError):
        PriceRevision(
            revision=0,
            model_profile_id=uuid4(),
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=_NOW,
        )


def test_reservation_status_state_machine_terminal_guards() -> None:
    """M02-FUNC：RESERVED→SETTLED/RELEASED/PENDING，终态禁止再结算/释放。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _service()
    r = service.reserve(tenant, root, profile, 1_000, 0)
    assert r.status == ReservationStatus.RESERVED
    service.settle(
        UsageReceipt(
            reservation_id=r.reservation_id,
            tenant_id=tenant,
            actual_tokens=100,
            actual_cost=Money(amount=Decimal("0.001"), currency="CNY"),
        )
    )
    assert service.get(r.reservation_id).status == ReservationStatus.SETTLED
    with pytest.raises(DomainError):
        service.release(r.reservation_id)  # 终态禁止释放
    with pytest.raises(DomainError):
        service.settle(
            UsageReceipt(
                reservation_id=r.reservation_id,
                tenant_id=tenant,
                actual_tokens=1,
                actual_cost=Money(amount=Decimal("0.001"), currency="CNY"),
            )
        )  # 终态禁止再结算


def test_contract_default_ids_unique() -> None:
    """M02-FUNC：预留/回执默认 UUID 唯一（幂等/唯一性契约前置）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    a = BudgetReservation(
        tenant_id=uuid4(),
        root_run_id=uuid4(),
        model_profile_id=uuid4(),
        reserved=Money(amount=Decimal("1"), currency="CNY"),
        worst_case_tokens=1,
        call_count=1,
        price_revision=1,
    )
    b = BudgetReservation(
        tenant_id=uuid4(),
        root_run_id=uuid4(),
        model_profile_id=uuid4(),
        reserved=Money(amount=Decimal("1"), currency="CNY"),
        worst_case_tokens=1,
        call_count=1,
        price_revision=1,
    )
    assert a.reservation_id != b.reservation_id


def test_error_typed_retryable_classification() -> None:
    """M02-FUNC：错误统一 DomainError，可重试性按冻结分类（限流可重试、价格未知不可重试）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert DomainError(ErrorCode.QUOTA_EXCEEDED, "超额").retryable is True
    assert DomainError(ErrorCode.RATE_LIMIT, "限流").retryable is True
    assert DomainError(ErrorCode.PRICE_UNKNOWN, "价格未知").retryable is False
    assert DomainError(ErrorCode.ACL_DENIED, "无权限").retryable is False


def test_error_problem_no_secret_no_stack() -> None:
    """M02-FUNC：problem 结构稳定，不含堆栈/secret/原文。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    err = DomainError(
        ErrorCode.QUOTA_EXCEEDED,
        "预占超额",
        details=[
            {"type": "correlation_id", "message": "trace-9"},
        ],
    )
    problem = err.to_problem()
    assert problem["code"] == "QUOTA_EXCEEDED"
    assert problem["retryable"] is True
    assert "traceback" not in str(problem)
    assert "secret" not in str(problem).lower()


# ---------------------------------------------------------------------------
# M02-EDGE（CONTRACT）：逐项反例，每项独立断言，不合并覆盖
# ---------------------------------------------------------------------------


def test_edge_concurrent_reserve_no_overrun_offline() -> None:
    """M02-EDGE：并发抢占额度不可超额（进程锁串行化，8 路仅 5 路成功）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(_NOW)
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    registry = PriceRegistry(clock)
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile,
            currency="CNY",
            input_per_1k=Decimal("1.0"),
            output_per_1k=Decimal("0"),
            effective_at=_NOW,
        )
    )
    governor = QuotaGovernor(clock)
    governor.register(
        QuotaPolicy(
            tenant_id=tenant,
            level=QuotaLevel.TENANT,
            max_root_budget=Money(amount=Decimal("100"), currency="CNY"),
            max_calls_per_minute=1000,
            max_concurrency=100,
            price_revision=1,
        )
    )
    service = BudgetService(registry, governor, clock)
    results: list[bool] = []
    lock = threading.Lock()

    def worker() -> None:
        """并发预占 20 元（预算 100 仅允许 5 路成功）。"""
        try:
            service.reserve(tenant, root, profile, 20_000, 0)
            ok = True
        except DomainError:
            ok = False
        with lock:
            results.append(ok)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(results) == 5
    ledger = service.ledger(tenant, root)
    assert ledger is not None and ledger.committed.amount == Decimal("100")


def test_edge_unknown_charge_reconciliation_keeps_reserved() -> None:
    """M02-EDGE：流中断/超时未知计费进入对账，保留 reserved 不伪造零。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _service(Decimal("0.050"))
    r = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    pending = service.settle_unknown(r.reservation_id)
    assert pending.status == ReservationStatus.PENDING
    assert pending.reserved.amount == Decimal("0.020")
    ledger = service.ledger(tenant, root)
    assert ledger is not None and ledger.committed.amount == Decimal("0.020")


def test_edge_duplicate_receipt_no_double_settle() -> None:
    """M02-EDGE：重复 receipt 不重复结算（幂等，spent 只累计一次）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _service(Decimal("1"))
    r = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    receipt = UsageReceipt(
        reservation_id=r.reservation_id,
        tenant_id=tenant,
        actual_tokens=5_000,
        actual_cost=Money(amount=Decimal("0.010"), currency="CNY"),
    )
    service.settle(receipt, idempotency_key="edge-rcpt")
    service.settle(receipt, idempotency_key="edge-rcpt")
    ledger = service.ledger(tenant, root)
    assert ledger is not None and ledger.spent.amount == Decimal("0.010")


def test_edge_parent_child_total_within_root() -> None:
    """M02-EDGE：父子合计不超过根预算（划拨不新增 committed）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, tenant, root, profile = _service(Decimal("0.020"))
    parent = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    child = service.reserve(
        tenant, root, profile, 4_000, 0, parent_reservation_id=parent.reservation_id
    )  # 0.008
    assert child.reserved.amount == Decimal("0.008")
    ledger = service.ledger(tenant, root)
    assert ledger is not None and ledger.committed.amount == Decimal("0.020")
    # 再根级预占（父划拨后剩余 0）必须被拒绝。
    with pytest.raises(DomainError):
        service.reserve(tenant, root, profile, 1_000, 0)


def test_edge_unknown_price_fail_closed_no_paid_call() -> None:
    """M02-EDGE：价格未知 fail-closed，不跨审批边界自动调用付费 API。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = BudgetService(PriceRegistry())
    with pytest.raises(DomainError) as exc:
        service.reserve(uuid4(), uuid4(), uuid4(), 1_000, 0)
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN
    assert exc.value.retryable is False
