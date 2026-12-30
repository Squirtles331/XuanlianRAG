"""M02 资源配额与费用契约（specs/modules/M02 冻结对象）。

契约对象：BudgetReservation、UsageReceipt、QuotaPolicy。
金额一律 Decimal + 币种（06：金额 Decimal numeric、币种字段）。
未知收费保留 pending，不伪造零（M02-R01/R02）。
价格版本按提供商与路由记录币种/Decimal，含生效/失效期限（fail-closed）。
"""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ReservationStatus(StrEnum):
    """预留状态：RESERVED→SETTLED/RELEASED；UNKNOWN→PENDING 对账。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    RESERVED = "reserved"
    SETTLED = "settled"
    RELEASED = "released"
    PENDING = "pending"


class QuotaLevel(StrEnum):
    """配额层级：租户/项目/Agent/根任务/节点/模型（M02-R01 分层限额）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    TENANT = "tenant"
    PROJECT = "project"
    AGENT = "agent"
    ROOT_TASK = "root_task"
    NODE = "node"
    MODEL = "model"


class Money(BaseModel):
    """带币种金额（Decimal，禁 float）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    amount: Decimal
    currency: str

    @field_validator("amount")
    @classmethod
    def _finite_amount(cls, value: Decimal) -> Decimal:
        """拒绝非有限金额（NaN/Inf），保证账本金额可精确比较与累计。

        参数: value: 金额。 返回: 原值（有限时）。 异常: ValueError（非有限）。
        """
        if not value.is_finite():
            raise ValueError("金额必须为有限 Decimal（禁止 NaN/Inf）")
        return value

    @field_validator("currency")
    @classmethod
    def _normalize_currency(cls, value: str) -> str:
        """规范化币种：去除首尾空白并拒绝空串（币种一致性校验前置）。

        参数: value: 币种代码。 返回: 规范化后的币种。 异常: ValueError（空串）。
        """
        normalized = value.strip()
        if not normalized:
            raise ValueError("币种不得为空")
        return normalized

    def add(self, other: "Money") -> "Money":
        """同币种加法；币种不一致拒绝（防隐式换汇）。

        参数: other: 'Money'。 返回: 'Money'。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        if self.currency != other.currency:
            raise ValueError(f"币种不一致: {self.currency}/{other.currency}")
        return Money(amount=self.amount + other.amount, currency=self.currency)


class QuotaPolicy(BaseModel):
    """配额策略：分层限额（租户/项目/Agent/根任务/节点/模型）+ 限流/并发。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    policy_id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    level: QuotaLevel = QuotaLevel.TENANT
    project_id: UUID | None = None
    agent_id: UUID | None = None
    root_run_id: UUID | None = None
    node_id: str | None = None
    model_profile_id: UUID | None = None
    max_root_budget: Money
    max_calls_per_minute: int = Field(ge=0)
    max_concurrency: int = Field(ge=0)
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
    level: QuotaLevel = QuotaLevel.MODEL
    trace_id: str | None = None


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
    trace_id: str | None = None


class PriceRevision(BaseModel):
    """价格版本：按提供商与路由记录单价（未知/过期价格禁止付费调用）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    revision: int = Field(ge=1)
    model_profile_id: UUID
    currency: str
    input_per_1k: Decimal
    output_per_1k: Decimal
    effective_at: datetime
    expires_at: datetime | None = None
    provider: str | None = None
