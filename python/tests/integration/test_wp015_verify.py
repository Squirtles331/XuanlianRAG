"""DS-0011｜STEP-030 WP-015 独立验证（INTEGRATION · TC-015-INTEGRATION-1，真实 PostgreSQL）。

本文件为 A16 独立集成验证：在真实 PG（隔离库 s01_migration_test）上验证
事务原子预占（行级条件更新，禁止先读后写）、真实并发超额拒绝、重复回执幂等、
子任务父划拨、超时未知费 PENDING、账本平衡与根预算不超限；并对 A13 设计决策
做独立核验，缺陷用例以 test_defect_ 前缀保留失败断言（权威表缺失/重启状态丢失/
逐预留对账语义），不 xfail/skip。环境不可达以 pytest.fail 记 BLOCKED（不假称通过）。

连接串：INDUSTRIAL_TEST_PG_URL（缺省指向 localhost:5432 隔离库，与真实漂移后
环境一致）；测试数据使用独立 uuid4，避免跨轮污染，不执行破坏性 DB 操作。
"""

import os
import threading
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
import sqlalchemy as sa

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError
from industrial_ai.platform.resources import (
    BudgetLedgerRepository,
    Money,
    PgBudgetService,
    PriceRegistry,
    PriceRevision,
    ReservationStatus,
    SettleOutcome,
    UsageReceipt,
)

pytestmark = pytest.mark.integration

# 集成轨连接串（仓库旧值 54329 未监听，已漂移为 5432）。
PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:5432/s01_migration_test",
)
_NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _engine() -> sa.Engine:
    """连接真实 PG；不可达以 pytest.fail 记 BLOCKED（不 skip、不假称通过）。

    返回: sa.Engine。异常: pytest.fail（BLOCKED：真实 PostgreSQL 不可达）。
    """
    # 每例单独建引擎，连接归还时立即关闭，避免跨用例累积空闲会话。
    engine = sa.create_engine(PG_URL, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:
        pytest.fail(f"BLOCKED：真实 PostgreSQL 不可达（{type(exc).__name__}: {exc}）")
    return engine


def _repo() -> BudgetLedgerRepository:
    """构建预算账本仓储（真实 PG）。"""
    return BudgetLedgerRepository(_engine())


def _registry(profile: str) -> PriceRegistry:
    """注册 CNY 价格版本（0.002/千输入，0.004/千输出，revision=1）。"""
    registry = PriceRegistry(FrozenClock(_NOW))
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
    return registry


def test_atomic_concurrent_reserve_exact_no_oversell() -> None:
    """TC-015-INTEGRATION-1：真实并发预占，8 路仅 5 路成功，账本精确不超卖。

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


def test_concurrent_reserve_over_by_one_minor_rejected() -> None:
    """TC-015-INTEGRATION-1：精确相等成功、超额 1 minor 拒绝，无负数/无超卖。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    repo = _repo()
    tenant, root = uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("0.020"), currency="CNY"))
    assert repo.reserve(tenant, root, Money(amount=Decimal("0.020"), currency="CNY")) is True
    # 余额归零后再预占 1 minor（0.000001）必须失败。
    assert repo.reserve(tenant, root, Money(amount=Decimal("0.000001"), currency="CNY")) is False
    bal = repo.balance(tenant, root)
    assert bal.available_minor == 0
    assert bal.reserved_minor == 20_000


def test_duplicate_receipt_idempotent_no_double_charge() -> None:
    """TC-015-INTEGRATION-1：重复回执幂等，spent 只累计一次。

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


def test_child_carve_settle_release_balance() -> None:
    """TC-015-INTEGRATION-1：子任务从父预留划拨 + 结算释放未用（账本平衡）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    repo = _repo()
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("0.020"), currency="CNY"))
    service = PgBudgetService(repo, _registry(profile), FrozenClock(_NOW))
    parent = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    child = service.reserve(
        tenant, root, profile, 4_000, 0, parent_reservation_id=parent.reservation_id
    )  # 0.008
    assert child.reserved.amount == Decimal("0.008")
    service.settle(
        UsageReceipt(
            reservation_id=child.reservation_id,
            tenant_id=tenant,
            actual_tokens=2_000,
            actual_cost=Money(amount=Decimal("0.004"), currency="CNY"),
        )
    )
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 12_000
    assert bal.available_minor == 4_000
    assert bal.spent_minor == 4_000
    assert bal.available_minor + bal.reserved_minor + bal.spent_minor == 20_000


def test_unknown_pending_retains_reserved_not_zero() -> None:
    """TC-015-INTEGRATION-1：超时未知费转 PENDING，保留 reserved（绝不伪造零）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    repo = _repo()
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("1"), currency="CNY"))
    service = PgBudgetService(repo, _registry(profile), FrozenClock(_NOW))
    reservation = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    pending = service.settle_unknown(reservation.reservation_id)
    assert pending.status == ReservationStatus.PENDING
    assert pending.reserved.amount == Decimal("0.020")
    bal = repo.balance(tenant, root)
    assert bal.reserved_minor == 20_000  # 保留，不归零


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


def test_reserve_over_budget_denied() -> None:
    """TC-015-INTEGRATION-1：超额预占被真实行锁拒绝（可诊断）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    repo = _repo()
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("0.010"), currency="CNY"))
    service = PgBudgetService(repo, _registry(profile), FrozenClock(_NOW))
    with pytest.raises(DomainError) as exc:
        service.reserve(tenant, root, profile, 10_000, 0)  # 0.020 > 0.010
    assert exc.value.code.value == "QUOTA_EXCEEDED"


# ---------------------------------------------------------------------------
# 缺陷用例（保留失败断言，不 xfail/skip）：对 A13 设计决策的独立核验
# ---------------------------------------------------------------------------


def test_defect_authoritative_tables_exist() -> None:
    """缺陷 DEF-001（保留失败断言）：06 冻结权威表 budget_reservation 等未建。

    冻结 specs/contracts/06_DATA_CONSISTENCY.md 将 resources M02 权威实体列为
    quota_policy/revision、budget_reservation、usage_receipt、price_revision、
    usage_reconciliation；迁移 0003 仅建 budget_ledger + usage_receipt，其余以
    应用层内存注册表/索引承载。断言这些表存在；当前实现缺失 → 失败（缺陷）。
    """
    engine = _engine()
    with engine.connect() as conn:
        rows = (
            conn.execute(
                sa.text(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                )
            )
            .scalars()
            .all()
        )
    existing = set(rows)
    missing = [
        t
        for t in ("budget_reservation", "quota_policy", "price_revision", "usage_reconciliation")
        if t not in existing
    ]
    assert not missing, f"冻结权威表缺失（06 resources M02）: {missing}"


def test_defect_reservation_survives_restart() -> None:
    """缺陷 DEF-002（保留失败断言）：逐预留状态未持久化，重启/跨实例后无法结算。

    冻结 06 要求 budget_reservation 为权威表（预留可恢复）；当前 PgBudgetService
    以进程内 dict 承载逐预留，预算聚合 reserved 已写入 PG，但重启后新实例无法
    定位原预留。断言重启（新服务实例）后仍可结算该预留；当前抛 DomainError（预留
    不存在）→ 失败（缺陷）。
    """
    repo = _repo()
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("0.020"), currency="CNY"))
    svc_a = PgBudgetService(repo, _registry(profile), FrozenClock(_NOW))
    reservation = svc_a.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    # 模拟重启/跨实例：同一 PG 上新建服务实例，应能恢复并结算该预留。
    svc_b = PgBudgetService(repo, _registry(profile), FrozenClock(_NOW))
    receipt = UsageReceipt(
        reservation_id=reservation.reservation_id,
        tenant_id=tenant,
        actual_tokens=5_000,
        actual_cost=Money(amount=Decimal("0.010"), currency="CNY"),
    )
    try:
        svc_b.settle(receipt)
    except DomainError as exc:
        pytest.fail(f"缺陷 DEF-002：逐预留状态未持久化，重启后无法结算（{exc.message}）")
    bal = repo.balance(tenant, root)
    assert bal.spent_minor == 10_000


def test_defect_unknown_pending_is_per_reservation() -> None:
    """缺陷 DEF-003（保留失败断言）：未知计费按整根账本置 pending，阻塞独立预留结算。

    冻结 06 要求 usage_reconciliation 承载逐预留对账；当前 mark_pending 把整根
    budget_ledger.status 置 'pending'，导致同根其他预留无法再 reserve/settle/release。
    断言一条预留未知后，同根另一条预留仍可独立结算；当前抛 DomainError（账本不匹配）
    → 失败（缺陷）。
    """
    repo = _repo()
    tenant, root, profile = uuid4(), uuid4(), uuid4()
    repo.create_root(tenant, root, Money(amount=Decimal("0.040"), currency="CNY"))
    service = PgBudgetService(repo, _registry(profile), FrozenClock(_NOW))
    r1 = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    r2 = service.reserve(tenant, root, profile, 10_000, 0)  # 0.020
    service.settle_unknown(r1.reservation_id)  # 仅 r1 未知
    receipt2 = UsageReceipt(
        reservation_id=r2.reservation_id,
        tenant_id=tenant,
        actual_tokens=5_000,
        actual_cost=Money(amount=Decimal("0.010"), currency="CNY"),
    )
    try:
        service.settle(receipt2)
    except DomainError as exc:
        pytest.fail(f"缺陷 DEF-003：未知计费整根置 pending，阻塞独立预留结算（{exc.message}）")
    bal = repo.balance(tenant, root)
    assert bal.spent_minor == 10_000
