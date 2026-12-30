"""DS-0017｜STEP-030 WP-015 第2轮复验 BLK-M02-002 单事务故障注入独立核验（真实 PostgreSQL）。

本文件为 A16 独立复验测试（不照抄 A13 自测 tests/integration/test_wp015_ledger.py
的崩溃用例），以不同故障注入点核验 PgBudgetService.reserve/settle 的多步写入
共享同一事务，事务中途失败时 reservation INSERT / ledger 增减 / usage_receipt /
状态回写全部回滚、无部分提交；并验证正常路径成功提交、父子金额守恒、幂等回执
仍有效。确定性时钟注入 FrozenClock，不依赖真实墙钟；连接真实 PG 隔离库
s01_migration_test；测试数据独立 uuid4 自清理；不 xfail/skip，不伪造绿色。
"""

import os
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
import sqlalchemy as sa

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.platform.resources import (
    BudgetLedgerRepository,
    Money,
    PgBudgetService,
    PriceRegistry,
    PriceRevision,
    ReservationStatus,
    UsageReceipt,
)

pytestmark = pytest.mark.integration

PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:5432/s01_migration_test",
)
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _engine() -> sa.Engine:
    """连接真实 PG；不可达以 pytest.fail 记 BLOCKED（不 skip、不假称通过）。"""
    # 每例单独建引擎，连接归还时立即关闭，避免跨用例累积空闲会话。
    engine = sa.create_engine(PG_URL, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:
        pytest.fail(f"BLOCKED：真实 PostgreSQL 不可达（{type(exc).__name__}: {exc}）")
    return engine


def _registry(profile_id) -> PriceRegistry:
    """注册 CNY 价格版本（0.002/千输入，0.004/千输出，revision=1，冻结时钟）。"""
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


def test_r2_fault_reserve_root_no_partial_commit() -> None:
    """BLK-M02-002：根预占在账本扣减后注入故障，ledger 与 reservation 整体回滚。

    故障点选在根账本扣减（repository.reserve）完成后，比 A13 的 reservation INSERT
    冲突更靠前：验证账本 available/reserved 与 reservation 权威行均无部分提交。
    """
    engine = _engine()
    repo = BudgetLedgerRepository(engine)
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("1"), currency="CNY"))

    class _FailAfterLedgerReserve(BudgetLedgerRepository):
        """账本扣减成功后注入真实 PG 除零错误（单事务中途失败）。"""

        def reserve(self, tenant_id, root_run_id, amount, conn=None):
            super().reserve(tenant_id, root_run_id, amount, conn=conn)  # 真实扣减
            conn.execute(sa.text("SELECT 1/0"))  # 注入故障
            return True  # 不可达

    service = PgBudgetService(_FailAfterLedgerReserve(engine), _registry(profile), FrozenClock(NOW))
    with pytest.raises(sa.exc.DBAPIError):
        service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    # 回滚后：ledger 未扣减，逐预留未插入（无部分提交）。
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 0
    assert bal.available_minor == 1_000_000
    with engine.connect() as conn:
        n = conn.execute(
            sa.text("SELECT count(*) FROM budget_reservation WHERE tenant_id = :t"),
            {"t": tenant},
        ).scalar_one()
    assert n == 0


def test_r2_fault_reserve_child_carve_no_partial_commit() -> None:
    """BLK-M02-002：子划拨在父扣减后注入故障，父预留与子 INSERT 整体回滚。

    故障点选在父划拨（update_reservation_reserved）完成后：验证父预留剩余金额不
    被部分扣减、子 reservation 权威行不插入、根账本 reserved 不变。
    """
    engine = _engine()
    repo = BudgetLedgerRepository(engine)
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("0.020"), currency="CNY"))
    base_service = PgBudgetService(repo, _registry(profile), FrozenClock(NOW))
    parent = base_service.reserve(tenant, root, profile, 10_000, 0)  # 0.020（已提交）

    class _FailAfterParentCarve(BudgetLedgerRepository):
        """父划拨扣减成功后注入真实 PG 除零错误（子划拨单事务中途失败）。"""

        def update_reservation_reserved(self, reservation_id, reserved_minor, conn=None):
            super().update_reservation_reserved(reservation_id, reserved_minor, conn=conn)
            conn.execute(sa.text("SELECT 1/0"))  # 注入故障
            return True  # 不可达

    failing = PgBudgetService(_FailAfterParentCarve(engine), _registry(profile), FrozenClock(NOW))
    with pytest.raises(sa.exc.DBAPIError):
        failing.reserve(
            tenant,
            root,
            profile,
            4_000,
            0,
            parent_reservation_id=parent.reservation_id,
        )  # 0.008
    # 回滚后：父预留金额未变，无子预留，账本 reserved 不变。
    loaded = repo.load_reservation(parent.reservation_id)
    assert loaded is not None and loaded.reserved.amount == Decimal("0.020")
    with engine.connect() as conn:
        n = conn.execute(
            sa.text("SELECT count(*) FROM budget_reservation WHERE parent_reservation_id = :p"),
            {"p": parent.reservation_id},
        ).scalar_one()
    assert n == 0
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 20_000
    assert bal.available_minor == 0


def test_r2_fault_settle_no_partial_commit() -> None:
    """BLK-M02-002：结算在回执写入后注入故障，ledger/回执/状态回写整体回滚。

    故障点选在回执 INSERT 之后（repository.settle 返回前），比 A13 的状态回写失败
    更靠前：验证 ledger 结算、usage_receipt 写入、reservation 状态回写均无部分提交。
    """
    engine = _engine()
    repo = BudgetLedgerRepository(engine)
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("1"), currency="CNY"))
    base_service = PgBudgetService(repo, _registry(profile), FrozenClock(NOW))
    reservation = base_service.reserve(tenant, root, profile, 10_000, 0)  # 0.020（已提交）

    class _FailAfterReceipt(BudgetLedgerRepository):
        """回执写入成功后注入真实 PG 除零错误（结算单事务中途失败）。"""

        def settle(self, tenant_id, root_run_id, reserved, actual, idempotency_key, conn=None):
            outcome = super().settle(
                tenant_id, root_run_id, reserved, actual, idempotency_key, conn=conn
            )
            conn.execute(sa.text("SELECT 1/0"))  # 注入故障（ledger 已结算 + 回执已写入）
            return outcome  # 不可达

    failing = PgBudgetService(_FailAfterReceipt(engine), _registry(profile), FrozenClock(NOW))
    receipt = UsageReceipt(
        reservation_id=reservation.reservation_id,
        tenant_id=tenant,
        actual_tokens=5_000,
        actual_cost=Money(amount=Decimal("0.010"), currency="CNY"),
    )
    with pytest.raises(sa.exc.DBAPIError):
        failing.settle(receipt)
    # 回滚后：ledger 未结算、回执未写入、状态仍 reserved。
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 20_000
    assert bal.available_minor == 980_000
    assert bal.spent_minor == 0
    loaded = repo.load_reservation(reservation.reservation_id)
    assert loaded is not None and loaded.status == ReservationStatus.RESERVED
    with engine.connect() as conn:
        n = conn.execute(
            sa.text("SELECT count(*) FROM usage_receipt WHERE idempotency_key = :k"),
            {"k": str(receipt.receipt_id)},
        ).scalar_one()
    assert n == 0


def test_r2_normal_path_balance_and_idempotent_receipt() -> None:
    """BLK-M02-002：正常路径成功提交，父子金额守恒，幂等回执仍有效。

    验证单事务正常提交时父划拨/子预留/结算/释放各步金额恒等（可用+预留+已结算
    ==根预算），重复回执不重复扣款（幂等键仍有效）。
    """
    engine = _engine()
    repo = BudgetLedgerRepository(engine)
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
    )  # 0.008
    assert service.get(parent.reservation_id).reserved.amount == Decimal("0.012")
    assert child.reserved.amount == Decimal("0.008")
    receipt = UsageReceipt(
        reservation_id=child.reservation_id,
        tenant_id=tenant,
        actual_tokens=2_000,
        actual_cost=Money(amount=Decimal("0.004"), currency="CNY"),
    )
    key = f"rcpt-{uuid4()}"
    service.settle(receipt, idempotency_key=key)
    service.settle(receipt, idempotency_key=key)  # 幂等，不重复扣款
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 12_000
    assert bal.available_minor == 4_000
    assert bal.spent_minor == 4_000
    assert bal.available_minor + bal.reserved_minor + bal.spent_minor == 20_000
