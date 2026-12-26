"""M02 预算账本：真实 PostgreSQL 原子预占/结算/释放/未知（WP-015 集成轨）。

实现 M02-R02 事务语义（与既有迁移 0003 表保持一致，不另造重复真源）：
- budget_ledger 为根账本权威行（tenant+root_run 唯一），available/reserved
  以 minor 整数（BigInteger）存储，行级条件更新保证并发抢占不超额
  （禁止先读后写竞态）。
- usage_receipt 以 idempotency_key 唯一索引保证重复回执不重复扣款。
- 未知计费保留 reserved（status=pending），绝不伪造零。
- 被放弃尝试按（reservation_id, ordinal）在 usage_reconciliation 与 budget_attempt
  同事务落账；只记录 unknown 事实，不写费用、不改预留状态。
- 金额以 Decimal 精确换算 minor（scale=1e6），超出精度 fail-closed。
"""
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy import Connection, Engine

from industrial_ai.contracts.clock import Clock, SystemClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.resources.budget import (
    AttemptLedgerRecord,
    PriceRegistry,
    normalize_attempt,
)
from industrial_ai.platform.resources.contracts import (
    BudgetReservation,
    Money,
    QuotaLevel,
    ReservationStatus,
    UsageReceipt,
)

# minor 换算精度：1 货币单位 = 10^6 minor（微单位），保留 6 位小数。
MINOR_SCALE = Decimal("1000000")


def to_minor(amount: Decimal) -> int:
    """将 Decimal 金额精确换算为 minor 整数；超出 6 位小数 fail-closed。

    参数: amount: Decimal 金额（非负）。 返回: int（minor 单位）。
    异常: ValueError：金额为负或小数位超过 6 位（禁止浮点/舍入误差）。
    """
    if amount < 0:
        raise ValueError("金额不得为负")
    scaled = amount * MINOR_SCALE
    if scaled != scaled.to_integral_value(rounding=ROUND_DOWN):
        raise ValueError("金额小数位超过 6 位，无法精确换算 minor")
    return int(scaled)


def from_minor(minor: int) -> Decimal:
    """将 minor 整数换算回 Decimal 金额。

    参数: minor: int。 返回: Decimal。
    """
    return Decimal(minor) / MINOR_SCALE


class SettleOutcome(StrEnum):
    """结算结果：SETTLED=已结算；IDEMPOTENT=重复回执幂等返回；REJECTED=拒绝。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    SETTLED = "settled"
    IDEMPOTENT = "idempotent"
    REJECTED = "rejected"


@dataclass(frozen=True)
class LedgerBalance:
    """根账本余额快照：available/reserved/spent 满足恒等式。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    available_minor: int
    reserved_minor: int
    spent_minor: int
    currency: str


class BudgetLedgerRepository:
    """预算账本仓储：对既有 budget_ledger/usage_receipt 的原子 SQL 操作。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, engine: Engine) -> None:
        """绑定 SQLAlchemy 引擎；不在此建立连接（短事务原则）。"""
        self._engine = engine

    @contextmanager
    def _connection(self, conn: Connection | None) -> Iterator[Connection]:
        """统一事务边界：传入 conn 则复用，否则开新事务（向后兼容独立调用）。

        参数: conn: 可选传入连接。 返回: 迭代器产出 Connection。
        """
        if conn is not None:
            yield conn
        else:
            with self._engine.begin() as c:
                yield c

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        """单事务上下文：服务层包裹多步写入（消除碎裂事务，BLK-M02-002）。

        返回: 迭代器产出 Connection；提交/回滚由 with 块语义保证。
        """
        with self._engine.begin() as conn:
            yield conn

    def create_root(
        self, tenant_id: UUID, root_run_id: UUID, budget: Money
    ) -> bool:
        """创建根账本行（available=budget, reserved=0）；已存在则返回 False。

        参数: tenant_id: 租户, root_run_id: 根任务, budget: 根预算金额。
        返回: bool（True=新建，False=已存在）。
        异常: ValueError：金额无法精确换算 minor。
        """
        budget_minor = to_minor(budget.amount)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "INSERT INTO budget_ledger (id, tenant_id, root_run_id,"
                    " model_profile_id, available_minor, reserved_minor, currency,"
                    " status, row_version)"
                    " VALUES (:id, :t, :r, :p, :a, 0, :c, 'reserved', 1)"
                    " ON CONFLICT (tenant_id, root_run_id) DO NOTHING"
                ),
                {
                    "id": uuid4(),
                    "t": tenant_id,
                    "r": root_run_id,
                    "p": uuid4(),
                    "a": budget_minor,
                    "c": budget.currency,
                },
            )
            return result.rowcount == 1

    def reserve(
        self, tenant_id: UUID, root_run_id: UUID, amount: Money,
        conn: Connection | None = None,
    ) -> bool:
        """原子预占：available>=amount 才扣减（行级条件更新，超额返回 False）。

        参数: tenant_id: 租户, root_run_id: 根任务, amount: 预占金额,
              conn: 可选事务连接（服务层单事务复用）。
        返回: bool（True=预占成功，False=余额不足或币种/状态不匹配）。
        """
        amount_minor = to_minor(amount.amount)
        with self._connection(conn) as c:
            result = c.execute(
                sa.text(
                    "UPDATE budget_ledger SET available_minor = available_minor - :a,"
                    " reserved_minor = reserved_minor + :a,"
                    " row_version = row_version + 1"
                    " WHERE tenant_id = :t AND root_run_id = :r"
                    " AND currency = :c AND status = 'reserved'"
                    " AND available_minor >= :a"
                ),
                {"a": amount_minor, "t": tenant_id, "r": root_run_id, "c": amount.currency},
            )
            return result.rowcount == 1

    def settle(
        self,
        tenant_id: UUID,
        root_run_id: UUID,
        reserved: Money,
        actual: Money,
        idempotency_key: str,
        conn: Connection | None = None,
    ) -> SettleOutcome:
        """按真实用量结算：释放未用余额 + 写入唯一回执（幂等）。

        事务内：先查幂等键 → 条件更新账本 → 写回执；重复键返回 IDEMPOTENT。
        参数: tenant_id: 租户, root_run_id: 根任务, reserved: 预留金额,
              actual: 实际费用, idempotency_key: 幂等键, conn: 可选事务连接。
        返回: SettleOutcome。 异常: ValueError（金额无法精确换算 minor）。
        """
        reserved_minor = to_minor(reserved.amount)
        actual_minor = to_minor(actual.amount)
        if actual.currency != reserved.currency:
            raise DomainError(ErrorCode.QUOTA_EXCEEDED, "结算币种与预留不一致")
        if actual_minor > reserved_minor:
            return SettleOutcome.REJECTED
        with self._connection(conn) as c:
            exists = c.execute(
                sa.text(
                    "SELECT 1 FROM usage_receipt WHERE idempotency_key = :k"
                ),
                {"k": idempotency_key},
            ).first()
            if exists is not None:
                return SettleOutcome.IDEMPOTENT
            ledger_id = c.execute(
                sa.text(
                    "SELECT id FROM budget_ledger WHERE tenant_id = :t"
                    " AND root_run_id = :r"
                ),
                {"t": tenant_id, "r": root_run_id},
            ).scalar_one_or_none()
            if ledger_id is None:
                return SettleOutcome.REJECTED
            updated = c.execute(
                sa.text(
                    "UPDATE budget_ledger SET"
                    " available_minor = available_minor + (:reserved - :actual),"
                    " reserved_minor = reserved_minor - :reserved,"
                    " row_version = row_version + 1"
                    " WHERE tenant_id = :t AND root_run_id = :root"
                    " AND currency = :c AND status = 'reserved'"
                    " AND reserved_minor >= :reserved"
                ),
                {
                    "reserved": reserved_minor,
                    "actual": actual_minor,
                    "t": tenant_id,
                    "root": root_run_id,
                    "c": reserved.currency,
                },
            )
            if updated.rowcount != 1:
                return SettleOutcome.REJECTED
            c.execute(
                sa.text(
                    "INSERT INTO usage_receipt (id, tenant_id, ledger_id,"
                    " actual_minor, currency, status, idempotency_key)"
                    " VALUES (:id, :t, :l, :a, :c, 'settled', :k)"
                ),
                {
                    "id": uuid4(),
                    "t": tenant_id,
                    "l": ledger_id,
                    "a": actual_minor,
                    "c": reserved.currency,
                    "k": idempotency_key,
                },
            )
            return SettleOutcome.SETTLED

    def release(
        self, tenant_id: UUID, root_run_id: UUID, amount: Money,
        conn: Connection | None = None,
    ) -> bool:
        """释放未用预留：reserved 退回 available（仅 reserved 状态）。

        参数: tenant_id: 租户, root_run_id: 根任务, amount: 释放金额,
              conn: 可选事务连接（服务层单事务复用）。
        返回: bool（True=释放成功，False=账本不匹配）。
        """
        amount_minor = to_minor(amount.amount)
        with self._connection(conn) as c:
            result = c.execute(
                sa.text(
                    "UPDATE budget_ledger SET"
                    " available_minor = available_minor + :a,"
                    " reserved_minor = reserved_minor - :a,"
                    " row_version = row_version + 1"
                    " WHERE tenant_id = :t AND root_run_id = :r"
                    " AND currency = :c AND status = 'reserved'"
                    " AND reserved_minor >= :a"
                ),
                {"a": amount_minor, "t": tenant_id, "r": root_run_id, "c": amount.currency},
            )
            return result.rowcount == 1

    def ledger_id(
        self, tenant_id: UUID, root_run_id: UUID, conn: Connection | None = None
    ) -> UUID | None:
        """读取 (tenant, root_run) 根账本主键（用于逐预留 ledger_id 外键）。

        参数: tenant_id: 租户, root_run_id: 根任务, conn: 可选事务连接。
        返回: UUID | None。
        """
        with self._connection(conn) as c:
            return c.execute(
                sa.text(
                    "SELECT id FROM budget_ledger WHERE tenant_id = :t AND root_run_id = :r"
                ),
                {"t": tenant_id, "r": root_run_id},
            ).scalar_one_or_none()

    def insert_reservation(
        self, reservation: BudgetReservation, ledger_id: UUID,
        conn: Connection | None = None,
    ) -> None:
        """将逐预留写入 budget_reservation 权威表（重启/跨实例可恢复，DEF-002）。

        参数: reservation: 逐预留对象, ledger_id: 所属根账本主键,
              conn: 可选事务连接（服务层单事务复用）。 返回: 无。
        异常: ValueError：金额无法精确换算 minor。
        """
        reserved_minor = to_minor(reservation.reserved.amount)
        with self._connection(conn) as c:
            c.execute(
                sa.text(
                    "INSERT INTO budget_reservation (id, tenant_id, ledger_id,"
                    " root_run_id, parent_reservation_id, model_profile_id,"
                    " reserved_minor, currency, worst_case_tokens, call_count,"
                    " status, price_revision, level, trace_id, row_version)"
                    " VALUES (:id, :t, :l, :r, :p, :m, :res, :c, :wct, :cc,"
                    " :s, :pr, :lv, :tr, 1)"
                ),
                {
                    "id": reservation.reservation_id,
                    "t": reservation.tenant_id,
                    "l": ledger_id,
                    "r": reservation.root_run_id,
                    "p": reservation.parent_reservation_id,
                    "m": reservation.model_profile_id,
                    "res": reserved_minor,
                    "c": reservation.reserved.currency,
                    "wct": reservation.worst_case_tokens,
                    "cc": reservation.call_count,
                    "s": reservation.status.value,
                    "pr": reservation.price_revision,
                    "lv": reservation.level.value,
                    "tr": reservation.trace_id,
                },
            )

    def load_reservation(self, reservation_id: UUID) -> BudgetReservation | None:
        """从 budget_reservation 权威表回查逐预留（进程缓存未命中时，DEF-002）。

        参数: reservation_id: UUID。 返回: BudgetReservation | None（不存在为 None）。
        """
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT id, tenant_id, root_run_id, parent_reservation_id,"
                    " model_profile_id, reserved_minor, currency, worst_case_tokens,"
                    " call_count, status, price_revision, level, trace_id, created_at"
                    " FROM budget_reservation WHERE id = :id"
                ),
                {"id": reservation_id},
            ).one_or_none()
        if row is None:
            return None
        return BudgetReservation(
            reservation_id=row.id,
            tenant_id=row.tenant_id,
            root_run_id=row.root_run_id,
            parent_reservation_id=row.parent_reservation_id,
            model_profile_id=row.model_profile_id,
            reserved=Money(
                amount=from_minor(int(row.reserved_minor)), currency=str(row.currency)
            ),
            worst_case_tokens=int(row.worst_case_tokens),
            call_count=int(row.call_count),
            status=ReservationStatus(str(row.status)),
            price_revision=int(row.price_revision),
            created_at=row.created_at,
            level=QuotaLevel(str(row.level)),
            trace_id=str(row.trace_id) if row.trace_id is not None else None,
        )

    def update_reservation_status(
        self, reservation_id: UUID, status: str, conn: Connection | None = None
    ) -> bool:
        """更新逐预留状态（row_version CAS 自增，结算/释放/未知共用）。

        参数: reservation_id: UUID, status: 目标状态（reserved/settled/released/pending）,
              conn: 可选事务连接（服务层单事务复用）。
        返回: bool（True=已更新）。
        """
        with self._connection(conn) as c:
            result = c.execute(
                sa.text(
                    "UPDATE budget_reservation SET status = :s,"
                    " row_version = row_version + 1 WHERE id = :id"
                ),
                {"s": status, "id": reservation_id},
            )
            return result.rowcount == 1

    def update_reservation_reserved(
        self, reservation_id: UUID, reserved_minor: int,
        conn: Connection | None = None,
    ) -> bool:
        """父划拨后回写父预留剩余金额（row_version CAS 自增，父子合计恒等）。

        参数: reservation_id: UUID, reserved_minor: 缩减后的父预留 minor,
              conn: 可选事务连接（服务层单事务复用）。 返回: bool。
        """
        with self._connection(conn) as c:
            result = c.execute(
                sa.text(
                    "UPDATE budget_reservation SET reserved_minor = :r,"
                    " row_version = row_version + 1 WHERE id = :id"
                ),
                {"r": reserved_minor, "id": reservation_id},
            )
            return result.rowcount == 1

    def mark_reservation_pending(
        self,
        tenant_id: UUID,
        reservation_id: UUID,
        repair_key: str,
        source_cursor: str | None = None,
        conn: Connection | None = None,
    ) -> bool:
        """逐预留转 pending + 写对账行（不冻结整根 budget_ledger 聚合行，DEF-003）。

        参数: tenant_id: 租户, reservation_id: 预留, repair_key: 对账唯一键,
              source_cursor: 可选来源游标, conn: 可选事务连接。 返回: bool（True=已标记）。
        """
        with self._connection(conn) as c:
            updated = c.execute(
                sa.text(
                    "UPDATE budget_reservation SET status = 'pending',"
                    " row_version = row_version + 1 WHERE id = :id"
                ),
                {"id": reservation_id},
            )
            if updated.rowcount != 1:
                return False
            c.execute(
                sa.text(
                    "INSERT INTO usage_reconciliation (id, tenant_id, reservation_id,"
                    " status, repair_key, source_cursor, row_version)"
                    " VALUES (:id, :t, :r, 'pending', :k, :sc, 1)"
                ),
                {
                    "id": uuid4(),
                    "t": tenant_id,
                    "r": reservation_id,
                    "k": repair_key,
                    "sc": source_cursor,
                },
            )
            return True

    def record_attempt(
        self,
        tenant_id: UUID,
        reservation_id: UUID,
        ordinal: int,
        outcome: str,
        recorded_at: datetime,
        conn: Connection | None = None,
    ) -> bool:
        """同事务登记被放弃尝试的对账行与明细行（不写费用、不改预留状态）。

        应在 ``BudgetLedgerRepository.transaction()`` 的 conn 内调用；先校验
        budget_reservation 的权威租户，再插入 usage_reconciliation（status=
        abandoned、repair_key=attempt:<reservation_id>:<ordinal>）和 budget_attempt
        （ordinal/outcome/recorded_at，reconciliation_id 一一外键）。两行同属
        一个数据库事务，任一失败整体回滚。repair_key 与 (reservation_id, ordinal)
        唯一约束保证并发/重复调用只记一次，先登记者权威且不覆写 outcome/时间。

        参数:
            tenant_id: 权威预留租户。
            reservation_id: 预算预留 UUID。
            ordinal: 预留内从 1 起的尝试序号。
            outcome: 非空诊断分类文本（最长 64 字符）。
            recorded_at: 账本登记时间（来自服务的时钟）。
            conn: 可选事务连接；缺省时使用本仓储自己的短事务。

        返回:
            bool：True=本次新增；False=同键已登记（幂等重放）。

        异常:
            DomainError(QUOTA_EXCEEDED)：预留不存在、租户不匹配或对账键冲突。
            ValueError：ordinal/outcome 非法。
            数据库异常原样上抛，由事务上下文回滚两行写入。
        """
        ordinal, normalized = normalize_attempt(ordinal, outcome)
        repair_key = f"attempt:{reservation_id}:{ordinal}"
        with self._connection(conn) as c:
            # 以权威预留行校验租户，避免调用方仅凭猜测的 UUID 跨租户登记；
            # FOR SHARE 与结算/释放的 UPDATE 串行，仅持有到本短事务结束。
            row = c.execute(
                sa.text(
                    "SELECT tenant_id FROM budget_reservation WHERE id = :id FOR SHARE"
                ),
                {"id": reservation_id},
            ).one_or_none()
            if row is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            if row.tenant_id != tenant_id:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不属于该租户")
            inserted_reconciliation = c.execute(
                sa.text(
                    "INSERT INTO usage_reconciliation (id, tenant_id, reservation_id,"
                    " status, repair_key, source_cursor, row_version, created_at)"
                    " VALUES (:id, :t, :r, 'abandoned', :k, NULL, 1, :at)"
                    " ON CONFLICT (repair_key) DO NOTHING RETURNING id"
                ),
                {
                    "id": uuid4(),
                    "t": tenant_id,
                    "r": reservation_id,
                    "k": repair_key,
                    "at": recorded_at,
                },
            ).scalar_one_or_none()
            if inserted_reconciliation is None:
                existing = c.execute(
                    sa.text(
                        "SELECT tenant_id, reservation_id FROM usage_reconciliation"
                        " WHERE repair_key = :k"
                    ),
                    {"k": repair_key},
                ).one_or_none()
                if (
                    existing is None
                    or existing.tenant_id != tenant_id
                    or existing.reservation_id != reservation_id
                ):
                    raise DomainError(ErrorCode.QUOTA_EXCEEDED, "尝试对账键冲突")
                return False
            inserted_detail = c.execute(
                sa.text(
                    "INSERT INTO budget_attempt (id, tenant_id, reservation_id,"
                    " ordinal, outcome, recorded_at, reconciliation_id)"
                    " VALUES (:id, :t, :r, :o, :out, :at, :rec)"
                    " ON CONFLICT (reservation_id, ordinal) DO NOTHING RETURNING id"
                ),
                {
                    "id": uuid4(),
                    "t": tenant_id,
                    "r": reservation_id,
                    "o": ordinal,
                    "out": normalized,
                    "at": recorded_at,
                    "rec": inserted_reconciliation,
                },
            ).scalar_one_or_none()
            if inserted_detail is None:
                # 对账行已插入但明细冲突：显式抛错让外层事务回滚，绝不半写。
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "尝试对账明细冲突")
            return True

    def load_attempts(
        self, tenant_id: UUID, reservation_id: UUID
    ) -> tuple[AttemptLedgerRecord, ...]:
        """按权威租户与预留回查被放弃尝试明细（ordinal 升序）。

        查询同时使用 tenant_id 与 reservation_id 过滤；reservation_id 外键已
        限制归属，显式租户谓词用于跨租户读取隔离的纵深防御。

        参数:
            tenant_id: 权威预留租户。
            reservation_id: 预算预留 UUID。

        返回:
            tuple[AttemptLedgerRecord, ...]：按 ordinal 升序的只读明细。
        """
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id, tenant_id, reservation_id, ordinal, outcome,"
                    " recorded_at, reconciliation_id FROM budget_attempt"
                    " WHERE tenant_id = :t AND reservation_id = :r ORDER BY ordinal"
                ),
                {"t": tenant_id, "r": reservation_id},
            ).mappings().all()
        return tuple(
            AttemptLedgerRecord(
                id=row["id"],
                tenant_id=row["tenant_id"],
                reservation_id=row["reservation_id"],
                ordinal=int(row["ordinal"]),
                outcome=str(row["outcome"]),
                recorded_at=row["recorded_at"],
                reconciliation_id=row["reconciliation_id"],
            )
            for row in rows
        )

    def balance(self, tenant_id: UUID, root_run_id: UUID) -> LedgerBalance:
        """读取根账本余额与已结算合计（available/reserved/spent）。

        参数: tenant_id: 租户, root_run_id: 根任务。 返回: LedgerBalance。
        异常: LookupError：账本行不存在。
        """
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT available_minor, reserved_minor, currency"
                    " FROM budget_ledger WHERE tenant_id = :t AND root_run_id = :r"
                ),
                {"t": tenant_id, "r": root_run_id},
            ).one_or_none()
            if row is None:
                raise LookupError("根账本不存在")
            ledger_id = conn.execute(
                sa.text(
                    "SELECT id FROM budget_ledger WHERE tenant_id = :t"
                    " AND root_run_id = :r"
                ),
                {"t": tenant_id, "r": root_run_id},
            ).scalar_one()
            spent = conn.execute(
                sa.text(
                    "SELECT COALESCE(SUM(actual_minor), 0) FROM usage_receipt"
                    " WHERE ledger_id = :l AND status = 'settled'"
                ),
                {"l": ledger_id},
            ).scalar_one()
            return LedgerBalance(
                available_minor=int(row.available_minor),
                reserved_minor=int(row.reserved_minor),
                spent_minor=int(spent),
                currency=str(row.currency),
            )


class PgBudgetService:
    """PG 预算服务：根账本聚合 + budget_reservation 逐预留权威（DEF-002/DEF-003）。

    说明：根账本（budget_ledger）聚合超额/幂等由 PG 行锁与唯一索引权威保证；
    逐预留状态写入 budget_reservation 权威表（迁移 0004），进程内 dict 仅作缓存，
    未命中时回查权威表（重启/跨实例可恢复）。未知计费逐预留置 pending 并写
    usage_reconciliation，不再冻结整根 budget_ledger 聚合行。
    """

    def __init__(
        self,
        repository: BudgetLedgerRepository,
        price_registry: PriceRegistry,
        clock: Clock | None = None,
    ) -> None:
        """绑定仓储与价格注册表；初始化预留索引与幂等键集合。"""
        self._repo = repository
        self._prices = price_registry
        self._clock = clock or SystemClock()
        self._reservations: dict[UUID, BudgetReservation] = {}
        self._receipts: dict[str, UsageReceipt] = {}
        self._settled_keys: set[str] = set()
        self._lock = threading.Lock()

    def _resolve_reservation(self, reservation_id: UUID) -> BudgetReservation | None:
        """进程内缓存未命中时回查 budget_reservation 权威表（DEF-002 可恢复）。

        参数: reservation_id: UUID。 返回: BudgetReservation | None。
        """
        reservation = self._reservations.get(reservation_id)
        if reservation is not None:
            return reservation
        reservation = self._repo.load_reservation(reservation_id)
        if reservation is not None:
            self._reservations[reservation_id] = reservation
        return reservation

    def reserve(
        self,
        tenant_id: UUID,
        root_run_id: UUID,
        model_profile_id: UUID,
        worst_input_tokens: int,
        worst_output_tokens: int,
        call_count: int = 1,
        parent_reservation_id: UUID | None = None,
        *,
        price_revision: int | None = None,
    ) -> BudgetReservation:
        """原子预占并写入逐预留权威行；父预留存在时从父划拨（DEF-002 持久化）。

        参数与 BudgetService.reserve 一致；price_revision 给定则按画像钉住的
        版本计价并记录预留行（D-034-02，与响应/回执同口径），None 维持
        current() 语义。 异常: DomainError(PRICE_UNKNOWN/QUOTA_EXCEEDED)。
        """
        # D-034-02：预占必须与画像声明的 price_revision 同口径；治理端口传入
        # 钉住版本时不得用 current() 最新版顶替（否则预留行版本/金额与回执不一致）。
        if price_revision is None:
            price_revision = self._prices.current(model_profile_id).revision
        worst_cost = self._prices.cost_of_revision(
            model_profile_id, price_revision, worst_input_tokens, worst_output_tokens
        )
        with self._lock:
            parent = (
                self._resolve_reservation(parent_reservation_id)
                if parent_reservation_id
                else None
            )
            if parent_reservation_id and parent is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "父预留不存在")
            parent_reserved: Money | None = None
            parent_reserved_minor: int | None = None
            if parent is not None:
                # 06：关系必须同租户——父预留必须与子预留同租户，跨租户划拨禁止。
                if parent.tenant_id != tenant_id:
                    raise DomainError(
                        ErrorCode.QUOTA_EXCEEDED,
                        "跨租户父预留划拨禁止（06：关系必须同租户）",
                    )
                if parent.status != ReservationStatus.RESERVED:
                    raise DomainError(ErrorCode.QUOTA_EXCEEDED, "父预留已终态")
                if parent.reserved.currency != worst_cost.currency:
                    raise DomainError(ErrorCode.QUOTA_EXCEEDED, "子预留币种不一致")
                if parent.reserved.amount < worst_cost.amount:
                    raise DomainError(
                        ErrorCode.QUOTA_EXCEEDED, "子任务划拨超出父预留"
                    )
                parent_reserved = Money(
                    amount=parent.reserved.amount - worst_cost.amount,
                    currency=parent.reserved.currency,
                )
                parent_reserved_minor = to_minor(parent_reserved.amount)
            reservation = BudgetReservation(
                tenant_id=tenant_id,
                root_run_id=root_run_id,
                parent_reservation_id=parent_reservation_id,
                model_profile_id=model_profile_id,
                reserved=worst_cost,
                worst_case_tokens=worst_input_tokens + worst_output_tokens,
                call_count=call_count,
                price_revision=price_revision,
                created_at=self._clock.now(),
            )
            # 单事务：父划拨/根预占 + 逐预留 INSERT 同事务提交（BLK-M02-002）。
            with self._repo.transaction() as conn:
                if parent is not None:
                    assert parent_reserved_minor is not None
                    self._repo.update_reservation_reserved(
                        parent.reservation_id, parent_reserved_minor, conn=conn
                    )
                else:
                    if not self._repo.reserve(tenant_id, root_run_id, worst_cost, conn=conn):
                        raise DomainError(
                            ErrorCode.QUOTA_EXCEEDED, "预占超出根预算剩余"
                        )
                ledger_id = self._repo.ledger_id(tenant_id, root_run_id, conn=conn)
                if ledger_id is None:
                    raise DomainError(ErrorCode.QUOTA_EXCEEDED, "根账本不存在")
                self._repo.insert_reservation(reservation, ledger_id, conn=conn)
            # 事务已提交，再更新进程内缓存（避免回滚后缓存/权威不一致）。
            if parent is not None:
                assert parent_reserved is not None
                self._reservations[parent.reservation_id] = parent.model_copy(
                    update={"reserved": parent_reserved}
                )
            self._reservations[reservation.reservation_id] = reservation
            return reservation

    def settle(
        self, receipt: UsageReceipt, idempotency_key: str | None = None
    ) -> UsageReceipt:
        """按真实用量结算（仓储幂等 + 进程内幂等键双保险）。

        参数: receipt: UsageReceipt, idempotency_key: 可选幂等键。
        返回: UsageReceipt。 异常: DomainError(QUOTA_EXCEEDED)。
        """
        with self._lock:
            reservation = self._resolve_reservation(receipt.reservation_id)
            if reservation is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            key = idempotency_key or str(receipt.receipt_id)
            if key in self._settled_keys:
                return self._receipts.get(key, receipt)
            if reservation.status in (
                ReservationStatus.SETTLED,
                ReservationStatus.RELEASED,
            ):
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留已终态")
            settled = receipt.model_copy(update={"status": ReservationStatus.SETTLED})
            # 单事务：账本结算 + 回执 + 逐预留状态回写同事务（BLK-M02-002）。
            with self._repo.transaction() as conn:
                outcome = self._repo.settle(
                    reservation.tenant_id,
                    reservation.root_run_id,
                    reservation.reserved,
                    receipt.actual_cost,
                    key,
                    conn=conn,
                )
                if outcome == SettleOutcome.IDEMPOTENT:
                    self._receipts[key] = settled
                    self._settled_keys.add(key)
                    return settled
                if outcome == SettleOutcome.REJECTED:
                    raise DomainError(
                        ErrorCode.QUOTA_EXCEEDED, "实际费用超出预留或账本不匹配"
                    )
                self._repo.update_reservation_status(
                    receipt.reservation_id, "settled", conn=conn
                )
            # 事务已提交，再更新缓存（重启后仍为终态）。
            self._reservations[reservation.reservation_id] = reservation.model_copy(
                update={"status": ReservationStatus.SETTLED}
            )
            self._receipts[key] = settled
            self._settled_keys.add(key)
            return settled

    def settle_unknown(self, reservation_id: UUID) -> BudgetReservation:
        """未知计费逐预留转 PENDING + 写对账行（不冻结整根聚合行，DEF-003）。

        参数: reservation_id: UUID。 返回: BudgetReservation。
        异常: DomainError(QUOTA_EXCEEDED)：预留不存在。
        """
        with self._lock:
            reservation = self._resolve_reservation(reservation_id)
            if reservation is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            pending = reservation.model_copy(update={"status": ReservationStatus.PENDING})
            # 单事务：逐预留置 pending + 写 usage_reconciliation（不再整根 mark_pending）。
            with self._repo.transaction() as conn:
                if not self._repo.mark_reservation_pending(
                    reservation.tenant_id,
                    reservation_id,
                    f"recon:{reservation_id}",
                    conn=conn,
                ):
                    raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            self._reservations[reservation_id] = pending
            return pending

    def record_attempt(
        self,
        reservation_id: UUID,
        attempt_no: int,
        outcome: str,
        *,
        tenant_id: UUID | None = None,
    ) -> bool:
        """登记被放弃的中间尝试到 M02 账本（幂等、同事务、两表一致）。

        与 WP-016 的三位置参数钩子兼容：缺省租户取 budget_reservation 权威行，
        显式 tenant_id 时先做跨租户 fail-closed 校验。每次只在
        usage_reconciliation 与 budget_attempt 同事务追加一行；不写费用、不改
        预留状态/余额/回执。重复或并发同 (reservation_id, ordinal) 仅首次
        True，其余 False（先登记者权威，不覆写 outcome/时间）。

        参数:
            reservation_id: 预算预留 UUID。
            attempt_no: 预留内从 1 起的 ordinal。
            outcome: timeout/network/server_error/rate_limit 等分类文本。
            tenant_id: 可选调用方租户，用于跨租户拒绝。

        返回:
            bool：True=本次新增；False=同键已登记（幂等重放）。

        异常:
            DomainError(QUOTA_EXCEEDED)：预留不存在、不属于 tenant_id 或对账键冲突。
            ValueError：ordinal/outcome/tenant_id 非法。
        """
        ordinal, normalized = normalize_attempt(attempt_no, outcome)
        if tenant_id is not None and not isinstance(tenant_id, UUID):
            raise ValueError("tenant_id 必须为 UUID")
        with self._lock:
            reservation = self._resolve_reservation(reservation_id)
            if reservation is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            if tenant_id is not None and reservation.tenant_id != tenant_id:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不属于该租户")
            authoritative_tenant = reservation.tenant_id
        # 服务层包住两表写入；仓储只复用本事务 conn，提交/回滚由下面 with 决定。
        with self._repo.transaction() as conn:
            return self._repo.record_attempt(
                authoritative_tenant,
                reservation_id,
                ordinal,
                normalized,
                self._clock.now(),
                conn=conn,
            )

    def list_attempts(
        self, reservation_id: UUID, *, tenant_id: UUID | None = None
    ) -> tuple[AttemptLedgerRecord, ...]:
        """按预留读取被放弃尝试明细（ordinal 升序，跨租户 fail-closed）。

        权威数据来自 budget_attempt；审计与网关内存 AttemptRecord 不是本查询
        的来源。读取前校验预留存在及可选租户匹配，避免泄露他租户存在性。

        参数:
            reservation_id: 预算预留 UUID。
            tenant_id: 可选调用方租户；提供时须与权威预留租户一致。

        返回:
            tuple[AttemptLedgerRecord, ...]：按 ordinal 升序的只读明细。

        异常:
            DomainError(QUOTA_EXCEEDED)：预留不存在或不属于 tenant_id。
            ValueError：tenant_id 非法。
        """
        if tenant_id is not None and not isinstance(tenant_id, UUID):
            raise ValueError("tenant_id 必须为 UUID")
        with self._lock:
            reservation = self._resolve_reservation(reservation_id)
            if reservation is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            if tenant_id is not None and reservation.tenant_id != tenant_id:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不属于该租户")
            authoritative_tenant = reservation.tenant_id
        return self._repo.load_attempts(authoritative_tenant, reservation_id)

    def release(self, reservation_id: UUID) -> Money:
        """释放未用预留（退回根账本 available，并回写逐预留终态）。

        参数: reservation_id: UUID。 返回: Money。 异常: DomainError。
        """
        with self._lock:
            reservation = self._resolve_reservation(reservation_id)
            if reservation is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            if reservation.status != ReservationStatus.RESERVED:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留已终态")
            # 单事务：账本释放 + 逐预留状态回写同事务（BLK-M02-002）。
            with self._repo.transaction() as conn:
                if not self._repo.release(
                    reservation.tenant_id,
                    reservation.root_run_id,
                    reservation.reserved,
                    conn=conn,
                ):
                    raise DomainError(ErrorCode.QUOTA_EXCEEDED, "账本释放失败")
                self._repo.update_reservation_status(reservation_id, "released", conn=conn)
            self._reservations[reservation_id] = reservation.model_copy(
                update={"status": ReservationStatus.RELEASED}
            )
            return reservation.reserved

    def get(self, reservation_id: UUID) -> BudgetReservation:
        """读取预留当前状态（进程内缓存未命中时回查权威表，DEF-002）。

        参数: reservation_id: UUID。 返回: BudgetReservation。 异常: DomainError。
        """
        with self._lock:
            reservation = self._resolve_reservation(reservation_id)
            if reservation is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            return reservation
