"""WP-015 预算账本 PG 集成测试（TC-015-INTEGRATION-1，真实 PostgreSQL）。

真实边界：
- budget_ledger 行级条件更新实现原子预占/超额拒绝（真实并发）。
- usage_receipt 唯一幂等键实现重复回执不重复扣款。
- 账本平衡 available+reserved+spent 恒等根预算；未知计费保留 reserved
  （pending）绝不伪造零。
- 子任务预算从父预留划拨（聚合账本 reserved 不新增，父子合计不超根预算）。
"""

import os
import threading
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError
from industrial_ai.platform.resources import (
    BudgetLedgerRepository,
    BudgetReservation,
    Money,
    PgBudgetService,
    PriceRegistry,
    PriceRevision,
    ReservationStatus,
    SettleOutcome,
    UsageReceipt,
)

pytestmark = pytest.mark.integration

PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:54329/s01_migration_test",
)
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _engine() -> sa.Engine:
    """连接真实 PG；不可达显式 skip（BLOCKED）。"""
    # 每例单独建引擎，连接归还时立即关闭，避免跨用例累积空闲会话。
    engine = sa.create_engine(PG_URL, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"真实 PG 不可达（{type(exc).__name__}）")
    return engine


def _repo() -> BudgetLedgerRepository:
    """构建预算账本仓储。"""
    return BudgetLedgerRepository(_engine())


def _registry(profile_id: UUID) -> PriceRegistry:
    """注册 CNY 价格版本（0.002/千输入，0.004/千输出）。"""
    registry = PriceRegistry(FrozenClock(NOW))
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile_id,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=NOW,
        )
    )
    return registry


def test_atomic_concurrent_reserve_no_overrun() -> None:
    """TC-015-INTEGRATION-1：真实并发预占，仅预算允许的调用成功，账本平衡。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    repo = _repo()
    tenant, root = uuid4(), uuid4()
    assert repo.create_root(tenant, root, Money(amount=Decimal("100"), currency="CNY"))
    results: list[bool] = []
    lock = threading.Lock()

    def worker() -> None:
        """并发预占 20（预算 100 只允许 5 路成功）。"""
        ok = repo.reserve(tenant, root, Money(amount=Decimal("20"), currency="CNY"))
        with lock:
            results.append(ok)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(results) == 5  # 行级条件更新保证绝不超额
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 100_000_000
    assert bal.available_minor == 0
    assert bal.reserved_minor + bal.available_minor == 100_000_000


def test_settle_idempotent_no_double_charge() -> None:
    """TC-015-INTEGRATION-1：重复回执幂等，账本 spent 不重复累计。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    repo = _repo()
    tenant, root = uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("1"), currency="CNY"))
    repo.reserve(tenant, root, Money(amount=Decimal("0.020"), currency="CNY"))
    key = f"rcpt-{uuid4()}"
    reserved = Money(amount=Decimal("0.020"), currency="CNY")
    actual = Money(amount=Decimal("0.010"), currency="CNY")
    assert repo.settle(tenant, root, reserved, actual, key) == SettleOutcome.SETTLED
    assert repo.settle(tenant, root, reserved, actual, key) == SettleOutcome.IDEMPOTENT
    bal = repo.balance(tenant, root)
    assert bal.spent_minor == 10_000  # 仅结算一次
    assert bal.reserved_minor == 0
    assert bal.available_minor == 990_000


def test_release_returns_available() -> None:
    """TC-015-INTEGRATION-1：释放未用预留退回 available，账本平衡。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    repo = _repo()
    tenant, root = uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("1"), currency="CNY"))
    repo.reserve(tenant, root, Money(amount=Decimal("0.020"), currency="CNY"))
    assert repo.release(tenant, root, Money(amount=Decimal("0.020"), currency="CNY"))
    bal = repo.balance(tenant, root)
    assert bal.available_minor == 1_000_000
    assert bal.reserved_minor == 0


def test_pending_retains_reserved_not_zero() -> None:
    """TC-015-INTEGRATION-1：未知计费逐预留置 pending，聚合 reserved 保留（不伪造零）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    repo = _repo()
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("1"), currency="CNY"))
    service = PgBudgetService(repo, _registry(profile), FrozenClock(NOW))
    reservation = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    pending = service.settle_unknown(reservation.reservation_id)
    assert pending.status == ReservationStatus.PENDING
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 20_000  # 保留，不归零
    assert bal.available_minor == 980_000


def test_pg_service_child_carve_and_settle_balance() -> None:
    """TC-015-INTEGRATION-1：子任务从父预留划拨 + 结算释放未用（账本平衡）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    repo = _repo()
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("0.020"), currency="CNY"))
    service = PgBudgetService(repo, _registry(profile), FrozenClock(NOW))
    parent = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    child = service.reserve(
        tenant,
        root,
        profile,
        4_000,
        0,
        parent_reservation_id=parent.reservation_id,
    )
    assert child.reserved.amount == Decimal("0.008")
    # 划拨不新增聚合 reserved（父子合计不超根预算）。
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 20_000
    # 子任务按实际 0.004 结算：释放未用，reserved→0.012，spent=0.004。
    receipt = UsageReceipt(
        reservation_id=child.reservation_id,
        tenant_id=tenant,
        actual_tokens=2_000,
        actual_cost=Money(amount=Decimal("0.004"), currency="CNY"),
    )
    service.settle(receipt)
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 12_000
    assert bal.available_minor == 4_000
    assert bal.spent_minor == 4_000
    assert bal.available_minor + bal.reserved_minor + bal.spent_minor == 20_000


def test_pg_service_duplicate_receipt_no_double_charge() -> None:
    """TC-015-INTEGRATION-1：服务层重复回执幂等（不重复扣款）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    repo = _repo()
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("1"), currency="CNY"))
    service = PgBudgetService(repo, _registry(profile), FrozenClock(NOW))
    reservation = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    receipt = UsageReceipt(
        reservation_id=reservation.reservation_id,
        tenant_id=tenant,
        actual_tokens=5_000,
        actual_cost=Money(amount=Decimal("0.010"), currency="CNY"),
    )
    key = f"rcpt-{uuid4()}"
    service.settle(receipt, idempotency_key=key)
    service.settle(receipt, idempotency_key=key)
    bal = repo.balance(tenant, root)
    assert bal.spent_minor == 10_000  # 未重复累计
    assert bal.reserved_minor == 0


def test_pg_service_unknown_pending_retains_reserved() -> None:
    """TC-015-INTEGRATION-1：超时未知费转 PENDING，保留 reserved（不伪造零）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    repo = _repo()
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("1"), currency="CNY"))
    service = PgBudgetService(repo, _registry(profile), FrozenClock(NOW))
    reservation = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    pending = service.settle_unknown(reservation.reservation_id)
    assert pending.status == ReservationStatus.PENDING
    assert pending.reserved.amount == Decimal("0.020")
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 20_000  # 保留预留，不归零


def test_pg_service_reserve_over_budget_denied() -> None:
    """TC-015-INTEGRATION-1：超额预占被真实行锁拒绝（可诊断）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    repo = _repo()
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("0.010"), currency="CNY"))
    service = PgBudgetService(repo, _registry(profile), FrozenClock(NOW))
    with pytest.raises(DomainError) as exc:
        service.reserve(tenant, root, profile, 10_000, 0)  # 0.020 > 0.010
    assert exc.value.code.value == "QUOTA_EXCEEDED"


# ---------------------------------------------------------------------------
# BLK-M02-002 崩溃一致性（真实 PG 故障注入）：单事务回滚，无部分提交
# ---------------------------------------------------------------------------


def test_crash_consistency_reserve_no_partial_commit() -> None:
    """BLK-M02-002：服务层 reserve 在逐预留 INSERT 冲突时整体回滚（真实 PG 主键冲突）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = _engine()
    repo = BudgetLedgerRepository(engine)
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("1"), currency="CNY"))
    collision = uuid4()
    # 预占一个 reservation_id，作为服务 INSERT 的主键冲突源。
    with repo.transaction() as conn:
        repo.insert_reservation(
            BudgetReservation(
                reservation_id=collision,
                tenant_id=tenant,
                root_run_id=root,
                model_profile_id=profile,
                reserved=Money(amount=Decimal("0"), currency="CNY"),
                worst_case_tokens=0,
                call_count=1,
                price_revision=1,
            ),
            repo.ledger_id(tenant, root, conn=conn),
            conn=conn,
        )

    class _CollidingRepo(BudgetLedgerRepository):
        """强制 insert_reservation 使用已存在 id，触发真实 PG 主键冲突。"""

        def __init__(self, engine, collision_id) -> None:
            super().__init__(engine)
            self._collision_id = collision_id

        def insert_reservation(self, reservation, ledger_id, conn=None) -> None:
            forced = reservation.model_copy(update={"reservation_id": self._collision_id})
            return super().insert_reservation(forced, ledger_id, conn=conn)

    service = PgBudgetService(
        _CollidingRepo(engine, collision), _registry(profile), FrozenClock(NOW)
    )
    with pytest.raises(sa.exc.DBAPIError):
        service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    # 服务层单事务回滚：ledger.reserved 未发生（无部分提交）。
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 0
    assert bal.available_minor == 1_000_000


def test_crash_consistency_settle_no_partial_commit() -> None:
    """BLK-M02-002：服务层 settle 在状态回写失败时账本/回执整体回滚（真实 PG 除零故障）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = _engine()
    repo = BudgetLedgerRepository(engine)
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("1"), currency="CNY"))
    service = PgBudgetService(repo, _registry(profile), FrozenClock(NOW))
    reservation = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020

    class _FailingStatusRepo(BudgetLedgerRepository):
        """在状态回写注入真实 PG 除零错误（事务中途失败）。"""

        def update_reservation_status(self, reservation_id, status, conn=None) -> bool:
            if conn is not None:
                conn.execute(sa.text("SELECT 1/0"))
            else:
                with self._engine.begin() as c:
                    c.execute(sa.text("SELECT 1/0"))
            return True  # 不可达

    failing = PgBudgetService(_FailingStatusRepo(engine), _registry(profile), FrozenClock(NOW))
    receipt = UsageReceipt(
        reservation_id=reservation.reservation_id,
        tenant_id=tenant,
        actual_tokens=5_000,
        actual_cost=Money(amount=Decimal("0.010"), currency="CNY"),
    )
    with pytest.raises(sa.exc.DBAPIError):
        failing.settle(receipt)
    # 账本未结算：reserved 仍 0.020，spent 仍 0（回执未提交）。
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 20_000
    assert bal.spent_minor == 0
