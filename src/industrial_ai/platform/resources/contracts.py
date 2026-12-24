"""M02 资源配额与费用契约（specs/modules/M02 冻结对象）。

契约对象：BudgetReservation、UsageReceipt、QuotaPolicy。
金额一律 Decimal + 币种（06：金额 Decimal numeric、币种字段）。
未知收费保留 pending，不伪造零（M02-R01/R02）。
"""
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


class ReservationStatus(StrEnum):
    """预留状态：RESERVED→SETTLED/RELEASED；UNKNOWN→PENDING 对账。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    RESERVED = "reserved"
    SETTLED = "settled"
    RELEASED = "released"
    PENDING = "pending"


class Money(BaseModel):
    """带币种金额（Decimal，禁 float）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    amount: Decimal
    currency: str

    def add(self, other: "Money") -> "Money":
        """同币种加法；币种不一致拒绝（防隐式换汇）。

        参数: other: 'Money'。 返回: 'Money'。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        if self.currency != other.currency:
            raise ValueError(f"币种不一致: {self.currency}/{other.currency}")
        return Money(amount=self.amount + other.amount, currency=self.currency)


class QuotaPolicy(BaseModel):
    """配额策略：分层限额（租户/项目/Agent/根任务/节点/模型）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    policy_id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    max_root_budget: Money
    max_calls_per_minute: int
    max_concurrency: int
    price_revision: int = Field(ge=1)


class BudgetReservation(BaseModel):
    """预算预留：原子预占最坏输入输出费用与调用数。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    reservation_id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    root_run_id: UUID
    parent_reservation_id: UUID | None = None
    model_profile_id: UUID
    reserved: Money
    worst_case_tokens: int
    call_count: int
    status: ReservationStatus = ReservationStatus.RESERVED
    price_revision: int = Field(ge=1)
    created_at: datetime | None = None


class UsageReceipt(BaseModel):
    """使用回执：真实用量结算依据（唯一，防重复结算）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    receipt_id: UUID = Field(default_factory=uuid4)
    reservation_id: UUID
    tenant_id: UUID
    actual_tokens: int
    actual_cost: Money
    status: ReservationStatus = ReservationStatus.RESERVED
    provider_receipt_ref: str | None = None
    created_at: datetime | None = None


class PriceRevision(BaseModel):
    """价格版本：按提供商与路由记录单价（未知价格禁止付费调用）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    revision: int = Field(ge=1)
    model_profile_id: UUID
    currency: str
    input_per_1k: Decimal
    output_per_1k: Decimal
    effective_at: datetime
