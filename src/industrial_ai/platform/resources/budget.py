"""M02 预算服务：原子预占/结算/释放、层级划拨、未知计费对账（WP-015）。

实现 M02-R01/R02：
- 分层限额：根预算上限、子任务从父预留划拨（父子合计不超根预算）。
- 原子预占：事务内以乐观并发（row 级余额条件更新）抢占，超额拒绝。
- 结算幂等：同一 receipt 重复结算不重复扣款（receipt 唯一约束）。
- 未知收费：流中断/超时后费用未知 → reservation 转 PENDING 进入对账，
  绝不伪造零成本或按最坏值静默扣款。
- 价格未知：price_revision 缺失时拒绝预占（不自动调用付费 API）。
"""
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.resources.contracts import (
    BudgetReservation,
    Money,
    PriceRevision,
    ReservationStatus,
    UsageReceipt,
)


class PriceRegistry:
    """价格版本注册表：按 model_profile 提供当前有效价格。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self) -> None:
        """初始化空注册表（测试注入 price_revision）。"""
        self._prices: dict[UUID, list[PriceRevision]] = {}

    def register(self, price: PriceRevision) -> None:
        """登记价格版本（同 profile 按 revision 升序保存）。

        参数: price: PriceRevision。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        self._prices.setdefault(price.model_profile_id, []).append(price)

    def current(self, model_profile_id: UUID) -> PriceRevision:
        """读取当前最高版本价格。

        异常:
            DomainError: PRICE_UNKNOWN——价格未知，禁止自动付费调用。
        """
        revisions = sorted(
            self._prices.get(model_profile_id, []), key=lambda p: p.revision
        )
        if not revisions:
            raise DomainError(
                ErrorCode.PRICE_UNKNOWN, "价格版本未知，禁止付费调用"
            )
        return revisions[-1]

    def cost_of(
        self, model_profile_id: UUID, input_tokens: int, output_tokens: int
    ) -> Money:
        """按价格版本计算费用（最坏/实际通用）。

        参数: model_profile_id: UUID, input_tokens: int, output_tokens: int。
        返回: Money。异常与事务/幂等约束见模块级说明与冻结契约。
        """
        price = self.current(model_profile_id)
        cost = (
            Decimal(input_tokens) / Decimal(1000) * price.input_per_1k
            + Decimal(output_tokens) / Decimal(1000) * price.output_per_1k
        )
        return Money(amount=cost, currency=price.currency)


class BudgetService:
    """预算服务：预留账本（内存字典基线 + PG 事务实现于仓储层）。

    并发约束（M02-R02）：reserve 以"余额条件扣减"语义实现，调用方在
    事务内执行（INTEGRATION 轨以真实 PG 行级锁验证并发超额拒绝）。
    """

    def __init__(self, price_registry: PriceRegistry) -> None:
        """绑定价格注册表并初始化账本。

        预留按 UUID 索引；结算按字符串幂等键索引，支持调用方指定键。
        """
        self._prices = price_registry
        self._reservations: dict[UUID, BudgetReservation] = {}
        self._receipts: dict[str, UsageReceipt] = {}
        self._settled_receipt_keys: set[str] = set()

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
        """原子预占最坏费用；父预留存在时从父划拨（合计不超根预算）。

        异常:
            DomainError: PRICE_UNKNOWN（价格未知）或 QUOTA_EXCEEDED（超额）。
        """
        worst_cost = self._prices.cost_of(
            model_profile_id, worst_input_tokens, worst_output_tokens
        )
        parent = (
            self._reservations.get(parent_reservation_id)
            if parent_reservation_id
            else None
        )
        if parent_reservation_id and parent is None:
            raise DomainError(ErrorCode.QUOTA_EXCEEDED, "父预留不存在")
        if parent is not None:
            if parent.status != ReservationStatus.RESERVED:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "父预留已结算/释放")
            if parent.reserved.currency != worst_cost.currency:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "子预留币种不一致")
            if parent.reserved.amount < worst_cost.amount:
                raise DomainError(
                    ErrorCode.QUOTA_EXCEEDED,
                    "子任务划拨超出父预留（合计不得超根预算）",
                )
            # 划拨：父预留按子需求缩减（父子合计恒等根预算内）。
            self._reservations[parent.reservation_id] = parent.model_copy(
                update={
                    "reserved": Money(
                        amount=parent.reserved.amount - worst_cost.amount,
                        currency=parent.reserved.currency,
                    )
                }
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
            created_at=datetime.now(UTC),
        )
        self._reservations[reservation.reservation_id] = reservation
        return reservation

    def settle(
        self,
        receipt: UsageReceipt,
        idempotency_key: str | None = None,
    ) -> UsageReceipt:
        """按真实用量结算：幂等（同 receipt/幂等键不重复扣款）。

        异常:
            DomainError: QUOTA_EXCEEDED（预留不存在或已终态）。
        """
        reservation = self._reservations.get(receipt.reservation_id)
        if reservation is None:
            raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
        key = idempotency_key or str(receipt.receipt_id)
        if key in self._settled_receipt_keys:
            # 幂等：重复回执直接返回既有结算结果，不重复扣款。
            # 保留原有缺省行为：若索引中没有回执，返回本次传入的回执。
            return self._receipts.get(key, receipt)
        if reservation.status in (
            ReservationStatus.SETTLED,
            ReservationStatus.RELEASED,
        ):
            raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留已终态，禁止再结算")
        settled = receipt.model_copy(update={"status": ReservationStatus.SETTLED})
        self._reservations[reservation.reservation_id] = reservation.model_copy(
            update={"status": ReservationStatus.SETTLED}
        )
        self._receipts[key] = settled
        self._settled_receipt_keys.add(key)
        return settled

    def settle_unknown(self, reservation_id: UUID) -> BudgetReservation:
        """流中断/超时：费用未知 → 转 PENDING 进入对账（不伪造零）。

        参数: reservation_id: UUID。返回: BudgetReservation。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        reservation = self._reservations.get(reservation_id)
        if reservation is None:
            raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
        pending = reservation.model_copy(update={"status": ReservationStatus.PENDING})
        self._reservations[reservation_id] = pending
        return pending

    def release(self, reservation_id: UUID) -> Money:
        """释放未用预留（仅 RESERVED 可释放）。

        参数: reservation_id: UUID。 返回: Money。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        reservation = self._reservations.get(reservation_id)
        if reservation is None:
            raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
        if reservation.status != ReservationStatus.RESERVED:
            raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留已终态，禁止释放")
        self._reservations[reservation_id] = reservation.model_copy(
            update={"status": ReservationStatus.RELEASED}
        )
        return reservation.reserved

    def get(self, reservation_id: UUID) -> BudgetReservation:
        """读取预留当前状态。

        参数: reservation_id: UUID。返回: BudgetReservation。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        reservation = self._reservations.get(reservation_id)
        if reservation is None:
            raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
        return reservation
