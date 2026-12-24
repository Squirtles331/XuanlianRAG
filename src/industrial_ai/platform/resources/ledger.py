"""M02 预算账本：真实 PostgreSQL 原子预占/结算/释放/未知（WP-015 集成轨）。

实现 M02-R02 事务语义（与既有迁移 0003 表保持一致，不另造重复真源）：
- budget_ledger 为根账本权威行（tenant+root_run 唯一），available/reserved
  以 minor 整数（BigInteger）存储，行级条件更新保证并发抢占不超额
  （禁止先读后写竞态）。
- usage_receipt 以 idempotency_key 唯一索引保证重复回执不重复扣款。
- 未知计费保留 reserved（status=pending），绝不伪造零。
- 金额以 Decimal 精确换算 minor（scale=1e6），超出精度 fail-closed。
"""
import threading
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy import Engine

from industrial_ai.contracts.clock import Clock, SystemClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.resources.budget import PriceRegistry
from industrial_ai.platform.resources.contracts import (
    BudgetReservation,
    Money,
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
        self, tenant_id: UUID, root_run_id: UUID, amount: Money
    ) -> bool:
        """原子预占：available>=amount 才扣减（行级条件更新，超额返回 False）。

        参数: tenant_id: 租户, root_run_id: 根任务, amount: 预占金额。
        返回: bool（True=预占成功，False=余额不足或币种/状态不匹配）。
        """
        amount_minor = to_minor(amount.amount)
        with self._engine.begin() as conn:
            result = conn.execute(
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
    ) -> SettleOutcome:
        """按真实用量结算：释放未用余额 + 写入唯一回执（幂等）。

        事务内：先查幂等键 → 条件更新账本 → 写回执；重复键返回 IDEMPOTENT。
        参数: tenant_id: 租户, root_run_id: 根任务, reserved: 预留金额,
              actual: 实际费用, idempotency_key: 幂等键。
        返回: SettleOutcome。 异常: ValueError（金额无法精确换算 minor）。
        """
        reserved_minor = to_minor(reserved.amount)
        actual_minor = to_minor(actual.amount)
        if actual.currency != reserved.currency:
            raise DomainError(ErrorCode.QUOTA_EXCEEDED, "结算币种与预留不一致")
        if actual_minor > reserved_minor:
            return SettleOutcome.REJECTED
        with self._engine.begin() as conn:
            exists = conn.execute(
                sa.text(
                    "SELECT 1 FROM usage_receipt WHERE idempotency_key = :k"
                ),
                {"k": idempotency_key},
            ).first()
            if exists is not None:
                return SettleOutcome.IDEMPOTENT
            ledger_id = conn.execute(
                sa.text(
                    "SELECT id FROM budget_ledger WHERE tenant_id = :t"
                    " AND root_run_id = :r"
                ),
                {"t": tenant_id, "r": root_run_id},
            ).scalar_one_or_none()
            if ledger_id is None:
                return SettleOutcome.REJECTED
            updated = conn.execute(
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
            conn.execute(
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
        self, tenant_id: UUID, root_run_id: UUID, amount: Money
    ) -> bool:
        """释放未用预留：reserved 退回 available（仅 reserved 状态）。

        参数: tenant_id: 租户, root_run_id: 根任务, amount: 释放金额。
        返回: bool（True=释放成功，False=账本不匹配）。
        """
        amount_minor = to_minor(amount.amount)
        with self._engine.begin() as conn:
            result = conn.execute(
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

    def mark_pending(self, tenant_id: UUID, root_run_id: UUID) -> bool:
        """未知计费转对账：保留 reserved、status=pending（绝不伪造零）。

        参数: tenant_id: 租户, root_run_id: 根任务。 返回: bool（True=已标记）。
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE budget_ledger SET status = 'pending',"
                    " row_version = row_version + 1"
                    " WHERE tenant_id = :t AND root_run_id = :r"
                    " AND status = 'reserved'"
                ),
                {"t": tenant_id, "r": root_run_id},
            )
            return result.rowcount == 1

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
    """PG 预算服务：根账本原子性由仓储保证，预留索引在应用层（无预留表）。

    说明：迁移 0003 仅建 budget_ledger（聚合）+ usage_receipt（回执），
    未建逐预留表；本服务以进程内索引承载父划拨/结算/释放/未知的逐预留状态，
    聚合超额/幂等由 PG 行锁与唯一索引权威保证（不另造重复真源）。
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

    def reserve(
        self,
        tenant_id: UUID,
        root_run_id: UUID,
        model_profile_id: UUID,
        worst_input_tokens: int,
        worst_output_tokens: int,
        call_count: int = 1,
        parent_reservation_id: UUID | None = None,
    ) -> BudgetReservation:
        """原子预占（根账本行级条件更新）；父预留存在时从父划拨。

        参数与 BudgetService.reserve 一致。 异常: DomainError(PRICE_UNKNOWN/
        QUOTA_EXCEEDED)。
        """
        worst_cost = self._prices.cost_of(
            model_profile_id, worst_input_tokens, worst_output_tokens
        )
        with self._lock:
            parent = (
                self._reservations.get(parent_reservation_id)
                if parent_reservation_id
                else None
            )
            if parent_reservation_id and parent is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "父预留不存在")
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
                self._reservations[parent.reservation_id] = parent.model_copy(
                    update={
                        "reserved": Money(
                            amount=parent.reserved.amount - worst_cost.amount,
                            currency=parent.reserved.currency,
                        )
                    }
                )
            else:
                if not self._repo.reserve(tenant_id, root_run_id, worst_cost):
                    raise DomainError(
                        ErrorCode.QUOTA_EXCEEDED, "预占超出根预算剩余"
                    )
            reservation = BudgetReservation(
                tenant_id=tenant_id,
                root_run_id=root_run_id,
                parent_reservation_id=parent_reservation_id,
                model_profile_id=model_profile_id,
                reserved=worst_cost,
                worst_case_tokens=worst_input_tokens + worst_output_tokens,
                call_count=call_count,
                price_revision=self._prices.current(model_profile_id).revision,
                created_at=self._clock.now(),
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
            reservation = self._reservations.get(receipt.reservation_id)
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
            outcome = self._repo.settle(
                reservation.tenant_id,
                reservation.root_run_id,
                reservation.reserved,
                receipt.actual_cost,
                key,
            )
            if outcome == SettleOutcome.IDEMPOTENT:
                settled = receipt.model_copy(update={"status": ReservationStatus.SETTLED})
                self._receipts[key] = settled
                self._settled_keys.add(key)
                return settled
            if outcome == SettleOutcome.REJECTED:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "实际费用超出预留或账本不匹配")
            settled = receipt.model_copy(update={"status": ReservationStatus.SETTLED})
            self._reservations[reservation.reservation_id] = reservation.model_copy(
                update={"status": ReservationStatus.SETTLED}
            )
            self._receipts[key] = settled
            self._settled_keys.add(key)
            return settled

    def settle_unknown(self, reservation_id: UUID) -> BudgetReservation:
        """未知计费转 PENDING：保留 reserved、status=pending（不伪造零）。

        参数: reservation_id: UUID。 返回: BudgetReservation。
        异常: DomainError(QUOTA_EXCEEDED)：预留不存在。
        """
        with self._lock:
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            pending = reservation.model_copy(update={"status": ReservationStatus.PENDING})
            self._reservations[reservation_id] = pending
            self._repo.mark_pending(reservation.tenant_id, reservation.root_run_id)
            return pending

    def release(self, reservation_id: UUID) -> Money:
        """释放未用预留（退回根账本 available）。

        参数: reservation_id: UUID。 返回: Money。 异常: DomainError。
        """
        with self._lock:
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            if reservation.status != ReservationStatus.RESERVED:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留已终态")
            if not self._repo.release(
                reservation.tenant_id, reservation.root_run_id, reservation.reserved
            ):
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "账本释放失败")
            self._reservations[reservation_id] = reservation.model_copy(
                update={"status": ReservationStatus.RELEASED}
            )
            return reservation.reserved
