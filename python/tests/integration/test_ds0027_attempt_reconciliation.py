"""DS-0027 第 1 轮整改：真实 PostgreSQL 的 M02 被放弃尝试对账明细（integration）。

测试理由：F6-DS0026-01 要求 attempt 不是审计/网关内存记录，而是 M02 权威账本
事实。本文件使用 DS-0027 独占隔离库，直接断言：
- 每次被放弃尝试在 usage_reconciliation（status=abandoned）与 budget_attempt
  同事务各一行，ordinal/outcome/recorded_at/tenant/reservation 可回查；
- 重复调用先登记者权威、不重复记账、不覆写；并发同 ordinal 也只落一行；
- 明细插入失败时 usage_reconciliation 同事务回滚，不留半写；
- 未预留、跨租户与非法入参 fail-closed，且不改预留状态/余额。
"""

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.resources import (
    BudgetLedgerRepository,
    Money,
    PgBudgetService,
    PriceRegistry,
    PriceRevision,
)

pytestmark = pytest.mark.integration

PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:5432/s01_migration_test_ds0027",
)
NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)


@dataclass
class _Stack:
    """DS-0027 测试栈：真实 PG 已预占的预留与对应预算服务。"""

    engine: sa.Engine
    repo: BudgetLedgerRepository
    service: PgBudgetService
    clock: FrozenClock
    tenant: UUID
    root_run: UUID
    profile: UUID
    reservation_id: UUID


def _engine() -> sa.Engine:
    """连接 DS-0027 独占隔离库；不可达显式失败，不静默跳过。"""
    # 每例单独建引擎，连接归还时立即关闭，避免跨用例累积空闲会话。
    engine = sa.create_engine(PG_URL, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:
        pytest.fail(f"BLOCKED：真实 PostgreSQL 不可达（{type(exc).__name__}）")
    return engine


def _registry(profile: UUID, clock: FrozenClock) -> PriceRegistry:
    """为指定画像注册有效 CNY 价格版本（1000 输入 worst=0.002 CNY）。"""
    prices = PriceRegistry(clock)
    prices.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=NOW,
        )
    )
    return prices


def _setup() -> _Stack:
    """新建租户/根任务/预留并绑定真实 PgBudgetService 与冻结时钟。"""
    engine = _engine()
    repo = BudgetLedgerRepository(engine)
    clock = FrozenClock(NOW)
    tenant, root_run, profile = uuid4(), uuid4(), uuid4()
    assert repo.create_root(tenant, root_run, Money(amount=Decimal("1.00"), currency="CNY"))
    service = PgBudgetService(repo, _registry(profile, clock), clock)
    reservation = service.reserve(tenant, root_run, profile, 1000, 0)
    return _Stack(
        engine=engine,
        repo=repo,
        service=service,
        clock=clock,
        tenant=tenant,
        root_run=root_run,
        profile=profile,
        reservation_id=reservation.reservation_id,
    )


def _utc(value: datetime) -> datetime:
    """把数据库返回的带时区时间归一到 UTC，便于固定时钟精确比较。"""
    return value.astimezone(UTC)


def test_pg_record_attempt_persists_ordinal_outcome_time_and_is_idempotent() -> None:
    """POS/幂等：真实 PG 两表一行一明细，重复同 ordinal 不覆写、不改余额。

    测试理由：F6 保留断言只检查 usage_reconciliation 行数；本用例进一步证明
    每行的 ordinal/outcome/时间确有权威明细可查，且重复/跨租户读都按契约处理。
    """
    stack = _setup()
    rid = stack.reservation_id
    before = stack.repo.balance(stack.tenant, stack.root_run)

    assert stack.service.record_attempt(rid, 1, "server_error") is True
    # 同 ordinal 重放（换了 outcome、时钟推进）必须幂等且不改首条事实。
    stack.clock.advance(5)
    assert stack.service.record_attempt(rid, 1, "timeout", tenant_id=stack.tenant) is False
    stack.clock.advance(7)
    assert stack.service.record_attempt(rid, 2, "timeout") is True

    with stack.engine.connect() as conn:
        details = (
            conn.execute(
                sa.text(
                    "SELECT id, tenant_id, reservation_id, ordinal, outcome, recorded_at,"
                    " reconciliation_id FROM budget_attempt WHERE reservation_id = :r"
                    " ORDER BY ordinal"
                ),
                {"r": rid},
            )
            .mappings()
            .all()
        )
        linked = (
            conn.execute(
                sa.text(
                    "SELECT r.status, r.repair_key, r.tenant_id AS recon_tenant,"
                    " r.reservation_id AS recon_reservation, a.ordinal, a.outcome,"
                    " a.recorded_at, a.tenant_id AS detail_tenant"
                    " FROM usage_reconciliation r JOIN budget_attempt a"
                    " ON a.reconciliation_id = r.id WHERE r.reservation_id = :r"
                    " ORDER BY a.ordinal"
                ),
                {"r": rid},
            )
            .mappings()
            .all()
        )
        reservation_status = conn.execute(
            sa.text("SELECT status FROM budget_reservation WHERE id = :r"),
            {"r": rid},
        ).scalar_one()

    assert len(details) == 2
    assert len(linked) == 2
    assert [row["ordinal"] for row in details] == [1, 2]
    assert [row["outcome"] for row in details] == ["server_error", "timeout"]
    assert [_utc(row["recorded_at"]) for row in details] == [
        NOW,
        NOW + timedelta(seconds=12),
    ]
    assert all(row["tenant_id"] == stack.tenant for row in details)
    assert all(row["reservation_id"] == rid for row in details)
    for row in linked:
        assert row["status"] == "abandoned"
        assert row["repair_key"] == f"attempt:{rid}:{row['ordinal']}"
        assert row["recon_tenant"] == stack.tenant
        assert row["detail_tenant"] == stack.tenant
        assert row["recon_reservation"] == rid
    assert reservation_status == "reserved"
    assert stack.repo.balance(stack.tenant, stack.root_run) == before

    records = stack.service.list_attempts(rid, tenant_id=stack.tenant)
    assert [record.ordinal for record in records] == [1, 2]
    assert [record.outcome for record in records] == ["server_error", "timeout"]
    assert [record.reconciliation_id for record in records] == [
        row["reconciliation_id"] for row in details
    ]
    with pytest.raises(DomainError) as foreign_read:
        stack.service.list_attempts(rid, tenant_id=uuid4())
    assert foreign_read.value.code is ErrorCode.QUOTA_EXCEEDED


def test_pg_record_attempt_fails_closed_for_missing_cross_tenant_and_bad_input() -> None:
    """NEG：非法入参、未知预留、跨租户均拒绝且两表零新增、余额不变。

    测试理由：钩子不得因为非法输入/cross-tenant 请求留下部分对账行；拒绝后
    同租户的合法登记仍应成功，证明隔离校验不是吞掉正常路径。
    """
    stack = _setup()
    rid = stack.reservation_id
    other_tenant, other_root = uuid4(), uuid4()
    assert stack.repo.create_root(
        other_tenant, other_root, Money(amount=Decimal("1.00"), currency="CNY")
    )
    foreign = stack.service.reserve(other_tenant, other_root, stack.profile, 1000, 0)

    for ordinal, outcome in (
        (0, "timeout"),
        (-1, "timeout"),
        (True, "timeout"),
        (1, ""),
        (1, "   "),
        (1, "x" * 65),
    ):
        with pytest.raises(ValueError):
            stack.service.record_attempt(rid, ordinal, outcome)
    with pytest.raises(ValueError):
        stack.service.record_attempt(rid, 1, "timeout", tenant_id="bad")  # type: ignore[arg-type]

    with pytest.raises(DomainError) as missing:
        stack.service.record_attempt(uuid4(), 1, "network")
    assert missing.value.code is ErrorCode.QUOTA_EXCEEDED
    with pytest.raises(DomainError) as cross_from_owner:
        stack.service.record_attempt(foreign.reservation_id, 1, "timeout", tenant_id=stack.tenant)
    assert cross_from_owner.value.code is ErrorCode.QUOTA_EXCEEDED
    with pytest.raises(DomainError) as cross_to_foreign:
        stack.service.record_attempt(rid, 1, "timeout", tenant_id=other_tenant)
    assert cross_to_foreign.value.code is ErrorCode.QUOTA_EXCEEDED

    with stack.engine.connect() as conn:
        attempt_rows = conn.execute(
            sa.text("SELECT COUNT(*) FROM budget_attempt WHERE reservation_id = ANY(:ids)"),
            {"ids": [rid, foreign.reservation_id]},
        ).scalar_one()
        reconciliation_rows = conn.execute(
            sa.text("SELECT COUNT(*) FROM usage_reconciliation WHERE reservation_id = ANY(:ids)"),
            {"ids": [rid, foreign.reservation_id]},
        ).scalar_one()
    assert attempt_rows == 0
    assert reconciliation_rows == 0

    assert stack.service.record_attempt(rid, 1, "network", tenant_id=stack.tenant) is True
    records = stack.service.list_attempts(rid, tenant_id=stack.tenant)
    assert len(records) == 1
    assert (records[0].ordinal, records[0].outcome) == (1, "network")
    assert stack.service.list_attempts(foreign.reservation_id) == ()


def test_pg_record_attempt_rolls_back_reconciliation_when_detail_conflicts() -> None:
    """事务一致性：预置明细冲突使第二插入失败时，第一条对账行必须回滚。

    测试理由：在允许的隔离库内预置同 (reservation, ordinal) 的冲突明细，使
    usage_reconciliation 插入成功后 budget_attempt 触发唯一冲突；随后断言
    本应插入的 attempt 对账键完全不存在，用真实 PG 证明不会留下半写行。
    """
    stack = _setup()
    rid = stack.reservation_id
    pre_reconciliation_id = uuid4()
    with stack.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_reconciliation (id, tenant_id, reservation_id,"
                " status, repair_key, source_cursor, row_version)"
                " VALUES (:id, :t, :r, 'abandoned', :k, NULL, 1)"
            ),
            {
                "id": pre_reconciliation_id,
                "t": stack.tenant,
                "r": rid,
                "k": f"conflict:{rid}",
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO budget_attempt (id, tenant_id, reservation_id, ordinal,"
                " outcome, recorded_at, reconciliation_id)"
                " VALUES (:id, :t, :r, 1, 'preexisting', :at, :rec)"
            ),
            {
                "id": uuid4(),
                "t": stack.tenant,
                "r": rid,
                "at": NOW,
                "rec": pre_reconciliation_id,
            },
        )
    rolled_back_key = f"attempt:{rid}:1"
    with pytest.raises(DomainError) as conflicted:
        stack.service.record_attempt(rid, 1, "server_error")
    assert conflicted.value.code is ErrorCode.QUOTA_EXCEEDED

    with stack.engine.connect() as conn:
        orphan = conn.execute(
            sa.text("SELECT COUNT(*) FROM usage_reconciliation WHERE repair_key = :k"),
            {"k": rolled_back_key},
        ).scalar_one()
        details = (
            conn.execute(
                sa.text(
                    "SELECT outcome FROM budget_attempt WHERE reservation_id = :r ORDER BY ordinal"
                ),
                {"r": rid},
            )
            .scalars()
            .all()
        )
    assert orphan == 0
    assert list(details) == ["preexisting"]


def test_pg_record_attempt_concurrent_same_ordinal_creates_single_row() -> None:
    """并发/幂等：两个独立服务实例同时登记同 ordinal，仅一真一假且只落一行。

    测试理由：仅靠进程内锁不能覆盖多实例；真实 PG 的 repair_key 与
    (reservation_id, ordinal) 唯一约束必须在竞态下保持单一对账行/明细行。
    """
    stack = _setup()
    rid = stack.reservation_id
    barrier = threading.Barrier(2)
    before = stack.repo.balance(stack.tenant, stack.root_run)

    def worker() -> bool:
        """独立服务实例等待同一 barrier 后并发登记同 ordinal。"""
        service = PgBudgetService(stack.repo, _registry(stack.profile, stack.clock), stack.clock)
        barrier.wait(timeout=10)
        return service.record_attempt(rid, 1, "server_error")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [
            future.result(timeout=30) for future in (pool.submit(worker), pool.submit(worker))
        ]
    assert sorted(results) == [False, True]

    with stack.engine.connect() as conn:
        detail_count = conn.execute(
            sa.text("SELECT COUNT(*) FROM budget_attempt WHERE reservation_id = :r"),
            {"r": rid},
        ).scalar_one()
        recon_count = conn.execute(
            sa.text("SELECT COUNT(*) FROM usage_reconciliation WHERE repair_key = :k"),
            {"k": f"attempt:{rid}:1"},
        ).scalar_one()
    assert detail_count == 1
    assert recon_count == 1
    assert stack.repo.balance(stack.tenant, stack.root_run) == before
    assert [record.ordinal for record in stack.service.list_attempts(rid)] == [1]
