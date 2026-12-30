"""在上下文交付前按模型网关的计价口径核对父预留。

只读取当次容量，不申请、扣减或释放预算。读取后的并发变更仍由 M03 发起
调用时交给 M02 处理，预检成功不能作为结算回执或后续调用的授权。
"""

from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.contracts.clock import SystemClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway.contracts import ModelProfile
from industrial_ai.platform.resources.budget import PriceRegistry
from industrial_ai.platform.resources.contracts import ReservationStatus
from industrial_ai.platform.resources.ledger import BudgetLedgerRepository, to_minor
from industrial_ai.runtime.agent_runtime.contracts import RunContext


def _cost(prices: PriceRegistry, profile: ModelProfile) -> tuple[str, int]:
    """返回一次最坏预占的币种和精确微单位金额。

    按画像固定的价格修订读取，生效和到期判断沿用价格注册表的时钟。
    输入和输出可能分别结算，单价与整笔预占都必须能由账本精确表示。
    """
    try:
        profile_id, revision = profile.profile_id, profile.price_revision
        price = prices.revision(profile_id, revision)
        if price.model_profile_id != profile_id or price.revision != revision:
            raise DomainError(ErrorCode.PRICE_UNKNOWN, "模型计价版本不一致")
        for inputs, outputs in ((1, 0), (0, 1)):
            unit = prices.cost_of_revision(profile_id, revision, inputs, outputs)
            to_minor(unit.amount)
        # 即使实际选片很短，网关也按生效的输入和输出上限划拨一次调用费用。
        worst = prices.cost_of_revision(
            profile_id, revision, profile.effective_max_input(), profile.effective_max_output()
        )
        return worst.currency, to_minor(worst.amount)
    except (ArithmeticError, TypeError, ValueError):
        raise DomainError(ErrorCode.PRICE_UNKNOWN, "模型单价或预占金额无法核定") from None


def require_capacity(
    ledger: BudgetLedgerRepository,
    prices: PriceRegistry,
    run: RunContext,
    profile: ModelProfile,
    *,
    calls: int = 1,
) -> None:
    """核验运行的真实父预留是否覆盖本批模型调用。

    父预留可以用于不同的下游模型，按本次模型价格核对同币种可划拨余额。
    父预留的最坏输入输出合计是创建时的估算，不能当作模型上下文窗口。
    """
    if type(calls) is not int or calls < 1:
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "调用次数必须为正整数")
    try:
        # 直接读逐预留权威行，避免采用进程缓存或把根账本可用余额当成父预留。
        parent = ledger.load_reservation(run.budget_ref)
    except (OSError, SQLAlchemyError):
        raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "无法读取运行预算") from None
    except (ArithmeticError, TypeError, ValueError):
        raise DomainError(ErrorCode.BUDGET_PENDING, "无法核实运行预留") from None
    if (
        parent is None
        or parent.reservation_id != run.budget_ref
        or parent.tenant_id != run.principal.tenant_id
        or parent.root_run_id != run.root_run_id
    ):
        raise DomainError(ErrorCode.QUOTA_EXCEEDED, "运行缺少对应的父预留")

    now = SystemClock().now()
    if run.deadline <= now:
        raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "运行已超过授权期限")
    if (
        parent.status == ReservationStatus.PENDING
        or parent.created_at is None
        or parent.created_at.utcoffset() is None
        or parent.created_at > now
    ):
        raise DomainError(ErrorCode.BUDGET_PENDING, "运行预留时间或计费状态尚未确认")
    if parent.status != ReservationStatus.RESERVED or parent.call_count < calls:
        raise DomainError(ErrorCode.QUOTA_EXCEEDED, "运行预留不可用或调用次数不足")

    currency, single = _cost(prices, profile)
    try:
        available = to_minor(parent.reserved.amount)
    except (ArithmeticError, TypeError, ValueError):
        raise DomainError(ErrorCode.BUDGET_PENDING, "无法核实父预留余额") from None
    if parent.reserved.currency != currency or available < single * calls:
        raise DomainError(ErrorCode.QUOTA_EXCEEDED, "父预留币种不符或余额不足")
