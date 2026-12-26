"""M02 预算服务：原子预占/结算/释放、层级划拨、未知计费对账（WP-015）。

实现 M02-R01/R02：
- 分层限额：根预算上限、子任务从父预留划拨（父子合计不超根预算）。
- 原子预占：事务内以乐观并发（row 级余额条件更新）抢占，超额拒绝。
- 结算幂等：同一 receipt 重复结算不重复扣款（receipt 唯一约束）。
- 未知收费：流中断/超时后费用未知 → reservation 转 PENDING 进入对账，
  绝不伪造零成本或按最坏值静默扣款。
- 被放弃尝试：每次重试前的中间失败按（reservation_id, ordinal）追加对账明细，
  只记录 outcome/时间，不写费用、不改预留状态，重复登记幂等。
- 价格未知/过期：price_revision 缺失或失效时拒绝预占（不自动调用付费 API）。
- 限流/并发/根预算：经 QuotaGovernor 注入执行（None 时向后兼容无限流基线）。

账本不变式（根预算不超限/账本平衡）：对每个 (tenant, root_run) 维护
available + committed + spent == root_budget 恒成立；committed 恒等于在途
（RESERVED/PENDING）预留金额之和；unknown 保留 committed（pending）绝不归零。
"""
import threading
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from industrial_ai.contracts.clock import Clock, SystemClock
from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.platform.resources.contracts import (
    BudgetReservation,
    Money,
    PriceRevision,
    QuotaLevel,
    ReservationStatus,
    UsageReceipt,
)
from industrial_ai.platform.resources.quota import QuotaGovernor


def _raise(
    code: ErrorCode,
    message: str,
    trace_id: str | None,
    retryable: bool | None = None,
) -> DomainError:
    """构造带关联 ID 的可诊断领域错误（统一 TypedError 语义）。

    参数: code: 冻结错误码, message: 脱敏消息, trace_id: 关联 ID（可空）,
          retryable: 显式覆盖默认可重试分类。
    返回: DomainError。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    details: list[ErrorDetail] = []
    if trace_id:
        details.append(ErrorDetail(type="correlation_id", message=trace_id))
    return DomainError(code, message, details=details, retryable=retryable)


class PriceRegistry:
    """价格版本注册表：按 model_profile 提供当前有效价格（fail-closed）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, clock: Clock | None = None) -> None:
        """初始化空注册表；时钟可注入（测试固定时间，缺省系统时钟）。"""
        self._clock = clock or SystemClock()
        self._prices: dict[UUID, list[PriceRevision]] = {}

    def register(self, price: PriceRevision) -> None:
        """登记价格版本（同 profile 按 revision 升序保存）。

        参数: price: PriceRevision。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        self._prices.setdefault(price.model_profile_id, []).append(price)

    def _effective(self, model_profile_id: UUID) -> list[PriceRevision]:
        """筛选当前时刻有效（已生效且未过期）的价格版本，按 revision 升序。

        参数: model_profile_id: 模型画像 ID。 返回: list[PriceRevision]。
        """
        now = self._clock.now()
        revisions = self._prices.get(model_profile_id, [])
        return sorted(
            (
                p
                for p in revisions
                if p.effective_at <= now
                and (p.expires_at is None or now < p.expires_at)
            ),
            key=lambda p: p.revision,
        )

    def current(self, model_profile_id: UUID) -> PriceRevision:
        """读取当前最高有效版本价格。

        异常:
            DomainError: PRICE_UNKNOWN——价格未知/未生效/已过期，禁止付费调用。
        """
        revisions = self._effective(model_profile_id)
        if not revisions:
            raise DomainError(
                ErrorCode.PRICE_UNKNOWN, "价格版本未知或已过期，禁止付费调用"
            )
        return revisions[-1]

    def revision(self, model_profile_id: UUID, revision: int) -> PriceRevision:
        """按指定版本号校验该价格存在且当前有效（用于结算对账 fail-closed）。

        参数: model_profile_id: 模型画像, revision: 版本号。
        返回: PriceRevision。 异常: DomainError(PRICE_UNKNOWN)：版本未知或失效。
        """
        for price in self._effective(model_profile_id):
            if price.revision == revision:
                return price
        raise DomainError(
            ErrorCode.PRICE_UNKNOWN, "指定价格版本未知或已过期，禁止结算"
        )

    def cost_of(
        self, model_profile_id: UUID, input_tokens: int, output_tokens: int
    ) -> Money:
        """按当前有效价格计算费用（Decimal，禁 float；含币种）。

        参数: model_profile_id: UUID, input_tokens: int, output_tokens: int。
        返回: Money。异常与事务/幂等约束见模块级说明与冻结契约。
        """
        price = self.current(model_profile_id)
        return self.cost_of_revision(
            model_profile_id, price.revision, input_tokens, output_tokens
        )

    def cost_of_revision(
        self,
        model_profile_id: UUID,
        revision: int,
        input_tokens: int,
        output_tokens: int,
    ) -> Money:
        """按指定价格版本计算费用（预占与画像钉住的 price_revision 同口径）。

        D-034-02：预占必须使用画像声明的 price_revision 计价，不得用 current()
        最新版顶替；指定版本未知/未生效/已过期时由 revision() 抛 PRICE_UNKNOWN，
        保持 fail-closed 且不产生零成本预占。

        参数:
            model_profile_id: 模型画像 ID。
            revision: 画像声明的价格版本号。
            input_tokens: 输入 token 数。
            output_tokens: 输出 token 数。

        返回:
            Money: 按该版本单价计算的金额与币种。

        异常:
            DomainError: PRICE_UNKNOWN——指定价格版本未知/未生效/已过期。
        """
        price = self.revision(model_profile_id, revision)
        cost = (
            Decimal(input_tokens) / Decimal(1000) * price.input_per_1k
            + Decimal(output_tokens) / Decimal(1000) * price.output_per_1k
        )
        return Money(amount=cost, currency=price.currency)


@dataclass(frozen=True)
class _RootLedger:
    """内部根账本快照：available/committed/spent 满足恒等式。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    budget: Money
    available: Money
    committed: Money
    spent: Money


def _zero(currency: str) -> Money:
    """构造指定币种的零金额。

    参数: currency: 币种代码。 返回: Money（零金额）。
    """
    return Money(amount=Decimal("0"), currency=currency)


_ATTEMPT_OUTCOME_MAX_LENGTH = 64


@dataclass(frozen=True)
class AttemptLedgerRecord:
    """被放弃尝试的账本明细只读视图（内存与 PostgreSQL 同口径）。

    每次重试前的中间失败对应一条 usage_reconciliation 与一条本明细；
    outcome 是可诊断分类，recorded_at 是账本登记时间，二者均不代表费用已知。
    """

    id: UUID
    tenant_id: UUID
    reservation_id: UUID
    ordinal: int
    outcome: str
    recorded_at: datetime
    reconciliation_id: UUID


def normalize_attempt(attempt_no: int, outcome: str) -> tuple[int, str]:
    """校验并规范化被放弃尝试序号与结果文本（内存/PG 共用，fail-closed）。

    参数: attempt_no: 从 1 起的整数序号；outcome: 非空诊断文本。
    返回: tuple[int, str]（原序号与去除首尾空白后的 outcome）。
    异常: ValueError：序号非正整数/布尔值，或 outcome 类型、长度、空白非法。
    """
    if isinstance(attempt_no, bool) or not isinstance(attempt_no, int) or attempt_no < 1:
        raise ValueError("attempt_no 必须为从 1 起的整数")
    if not isinstance(outcome, str):
        raise ValueError("outcome 必须为字符串")
    normalized = outcome.strip()
    if not normalized:
        raise ValueError("outcome 不得为空")
    if len(normalized) > _ATTEMPT_OUTCOME_MAX_LENGTH:
        raise ValueError("outcome 长度不得超过 64")
    return attempt_no, normalized


class BudgetService:
    """预算服务：预留账本（内存基线 + PG 事务实现于 ledger 模块）。

    并发约束（M02-R02）：本内存实现以进程锁串行化状态变更，规避先读后写竞态；
    跨进程真实并发超额由 ledger.BudgetLedgerRepository 的 PG 行级条件更新保证。
    """

    def __init__(
        self,
        price_registry: PriceRegistry,
        quotas: QuotaGovernor | None = None,
        clock: Clock | None = None,
    ) -> None:
        """绑定价格注册表并初始化账本；quota/clock 可空（向后兼容基线）。

        预留按 UUID 索引；结算按字符串幂等键索引，支持调用方指定键。
        """
        self._prices = price_registry
        self._quotas = quotas
        self._clock = clock or SystemClock()
        self._reservations: dict[UUID, BudgetReservation] = {}
        self._receipts: dict[str, UsageReceipt] = {}
        self._settled_receipt_keys: set[str] = set()
        self._ledgers: dict[tuple[UUID, UUID], _RootLedger] = {}
        # 键为 (reservation_id, ordinal)：ordinal 是预留内唯一序号，值不可变。
        self._attempts: dict[tuple[UUID, int], AttemptLedgerRecord] = {}
        self._lock = threading.Lock()

    # ---- 根账本（根预算不超限 / 账本平衡） ----
    def _root_budget(
        self,
        tenant_id: UUID,
        *,
        project_id: UUID | None = None,
        agent_id: UUID | None = None,
        root_run_id: UUID | None = None,
        node_id: str | None = None,
        model_profile_id: UUID | None = None,
    ) -> Money | None:
        """读取租户根预算上限（分层限额取最严；无治理器/未配置返回 None=不限）。

        参数: tenant_id: 租户；project_id/agent_id/root_run_id/node_id/
              model_profile_id: 可选各层 scope 维度（用于精确层级解析）。
        返回: Money | None。异常与事务/幂等约束见模块级说明与冻结契约。
        """
        if self._quotas is None:
            return None
        return self._quotas.root_budget(
            tenant_id,
            project_id=project_id,
            agent_id=agent_id,
            root_run_id=root_run_id,
            node_id=node_id,
            model_profile_id=model_profile_id,
        )

    def _ledger_for(
        self, tenant_id: UUID, root_run_id: UUID, budget: Money
    ) -> _RootLedger:
        """获取或初始化 (tenant, root_run) 根账本（以已解析根预算初始化）。

        参数: tenant_id: 租户, root_run_id: 根任务, budget: 已解析的根预算上限。
        返回: _RootLedger。异常与事务/幂等约束见模块级说明与冻结契约。
        """
        key = (tenant_id, root_run_id)
        ledger = self._ledgers.get(key)
        if ledger is not None:
            return ledger
        ledger = _RootLedger(
            budget=budget,
            available=budget,
            committed=_zero(budget.currency),
            spent=_zero(budget.currency),
        )
        self._ledgers[key] = ledger
        return ledger

    def _rewrite_ledger(
        self,
        tenant_id: UUID,
        root_run_id: UUID,
        **updates: Money,
    ) -> None:
        """按字段回写根账本（字段替换，维持不可变账本语义）。

        参数: tenant_id: 租户, root_run_id: 根任务, updates: 待替换字段。
        返回: 无。
        """
        key = (tenant_id, root_run_id)
        ledger = self._ledgers[key]
        fields = {
            "budget": ledger.budget,
            "available": ledger.available,
            "committed": ledger.committed,
            "spent": ledger.spent,
        }
        fields.update(updates)
        self._ledgers[key] = _RootLedger(**fields)

    def _release_concurrency(self, reservation: BudgetReservation) -> None:
        """按预留解析策略并归还并发槽位（治理器缺失时为空操作）。

        参数: reservation: 预留记录。 返回: 无。
        """
        if self._quotas is None:
            return
        policy = self._quotas.policy_for(
            reservation.tenant_id, reservation.level, reservation.model_profile_id
        )
        self._quotas.release(policy)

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
        level: QuotaLevel = QuotaLevel.MODEL,
        project_id: UUID | None = None,
        agent_id: UUID | None = None,
        node_id: str | None = None,
        trace_id: str | None = None,
        price_revision: int | None = None,
    ) -> BudgetReservation:
        """原子预占最坏费用；父预留存在时从父划拨（合计不超根预算）。

        分层限额（M02-R01）：根预算上限按各适用层级（租户/项目/Agent/根任务/
        节点/模型）取最严；scope（project_id/agent_id/node_id）缺省时仍按该
        租户各层 min 解析（fail-closed）。root_run_id/model_profile_id 亦作为
        ROOT_TASK/MODEL 层 scope 参与精确解析。

        参数 price_revision: 画像声明的价格版本；给定则预占金额与预留行按该
            版本计价/记录（D-034-02，与响应/回执同口径）；None 维持 current()。

        异常:
            DomainError: PRICE_UNKNOWN（价格未知/过期）或 QUOTA_EXCEEDED（超额）。
        """
        # 1. 价格 fail-closed（未知/过期禁止自动付费调用）。D-034-02：治理端口
        #    传入画像钉住的 price_revision 时按该版本预占并记录（与响应/回执
        #    同口径），不得用 current() 最新版顶替；未传入时维持既有语义。
        if price_revision is None:
            price_revision = self._prices.current(model_profile_id).revision
        worst_cost = self._prices.cost_of_revision(
            model_profile_id, price_revision, worst_input_tokens, worst_output_tokens
        )
        # 2. 限流 + 并发检查（治理器缺失则跳过，向后兼容）。
        policy = None
        if self._quotas is not None:
            policy = self._quotas.policy_for(tenant_id, level, model_profile_id)
            self._quotas.acquire(policy, trace_id)
        try:
            with self._lock:
                return self._reserve_locked(
                    tenant_id,
                    root_run_id,
                    model_profile_id,
                    worst_cost,
                    worst_input_tokens,
                    worst_output_tokens,
                    call_count,
                    parent_reservation_id,
                    level,
                    trace_id,
                    project_id=project_id,
                    agent_id=agent_id,
                    node_id=node_id,
                    price_revision=price_revision,
                )
        except Exception:
            if self._quotas is not None:
                self._quotas.release(policy)
            raise

    def _reserve_locked(
        self,
        tenant_id: UUID,
        root_run_id: UUID,
        model_profile_id: UUID,
        worst_cost: Money,
        worst_input_tokens: int,
        worst_output_tokens: int,
        call_count: int,
        parent_reservation_id: UUID | None,
        level: QuotaLevel,
        trace_id: str | None,
        *,
        project_id: UUID | None = None,
        agent_id: UUID | None = None,
        node_id: str | None = None,
        price_revision: int,
    ) -> BudgetReservation:
        """持锁执行预留核心：父划拨或根账本预占后创建预留。

        参数与 reserve 一致；异常: DomainError(QUOTA_EXCEEDED)。
        """
        parent = (
            self._reservations.get(parent_reservation_id)
            if parent_reservation_id
            else None
        )
        if parent_reservation_id and parent is None:
            raise _raise(ErrorCode.QUOTA_EXCEEDED, "父预留不存在", trace_id)
        if parent is not None:
            # 06：关系必须同租户——父预留必须与子预留同租户，跨租户划拨禁止。
            if parent.tenant_id != tenant_id:
                raise _raise(
                    ErrorCode.QUOTA_EXCEEDED,
                    "跨租户父预留划拨禁止（06：关系必须同租户）",
                    trace_id,
                )
            if parent.status != ReservationStatus.RESERVED:
                raise _raise(ErrorCode.QUOTA_EXCEEDED, "父预留已结算/释放", trace_id)
            if parent.reserved.currency != worst_cost.currency:
                raise _raise(ErrorCode.QUOTA_EXCEEDED, "子预留币种不一致", trace_id)
            if parent.reserved.amount < worst_cost.amount:
                raise _raise(
                    ErrorCode.QUOTA_EXCEEDED,
                    "子任务划拨超出父预留（合计不得超根预算）",
                    trace_id,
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
        else:
            # 根级预留：根账本原子预占（分层限额取最严，根预算不超限）。
            budget = self._root_budget(
                tenant_id,
                project_id=project_id,
                agent_id=agent_id,
                root_run_id=root_run_id,
                node_id=node_id,
                model_profile_id=model_profile_id,
            )
            if budget is not None:
                if budget.currency != worst_cost.currency:
                    raise _raise(
                        ErrorCode.QUOTA_EXCEEDED, "预留币种与根预算不一致", trace_id
                    )
                # 分层限额：最坏费用不得超过最严 max_root_budget（fail-closed）。
                if worst_cost.amount > budget.amount:
                    raise _raise(
                        ErrorCode.QUOTA_EXCEEDED,
                        "预占超出分层限额（最严 max_root_budget）",
                        trace_id,
                    )
                ledger = self._ledger_for(tenant_id, root_run_id, budget)
                if ledger.available.amount < worst_cost.amount:
                    raise _raise(
                        ErrorCode.QUOTA_EXCEEDED,
                        "预占超出根预算剩余（根预算不超限）",
                        trace_id,
                    )
                self._rewrite_ledger(
                    tenant_id,
                    root_run_id,
                    available=Money(
                        amount=ledger.available.amount - worst_cost.amount,
                        currency=ledger.available.currency,
                    ),
                    committed=Money(
                        amount=ledger.committed.amount + worst_cost.amount,
                        currency=ledger.committed.currency,
                    ),
                )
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
            level=level,
            trace_id=trace_id,
        )
        self._reservations[reservation.reservation_id] = reservation
        return reservation

    def _settle_ledger(
        self, reservation: BudgetReservation, actual: Money
    ) -> None:
        """结算时回写根账本：释放未用余额、记录真实费用（账本平衡）。

        参数: reservation: 被结算预留, actual: 实际费用。
        异常: DomainError(QUOTA_EXCEEDED)：实际费用超出预留（超额拒绝）。
        """
        if actual.currency != reservation.reserved.currency:
            raise DomainError(ErrorCode.QUOTA_EXCEEDED, "结算币种与预留不一致")
        if actual.amount > reservation.reserved.amount:
            raise DomainError(ErrorCode.QUOTA_EXCEEDED, "实际费用超出预留金额")
        ledger = self._ledgers.get((reservation.tenant_id, reservation.root_run_id))
        if ledger is None:
            # 无根预算基线：不维护账本（向后兼容无限额路径）。
            return
        self._rewrite_ledger(
            reservation.tenant_id,
            reservation.root_run_id,
            committed=Money(
                amount=ledger.committed.amount - reservation.reserved.amount,
                currency=ledger.committed.currency,
            ),
            spent=Money(
                amount=ledger.spent.amount + actual.amount,
                currency=ledger.spent.currency,
            ),
            available=Money(
                amount=ledger.available.amount
                + (reservation.reserved.amount - actual.amount),
                currency=ledger.available.currency,
            ),
        )

    def _release_ledger(self, reservation: BudgetReservation) -> None:
        """释放时回写根账本：未用预留退回 available。

        参数: reservation: 被释放预留。 返回: 无。
        """
        ledger = self._ledgers.get((reservation.tenant_id, reservation.root_run_id))
        if ledger is None:
            return
        self._rewrite_ledger(
            reservation.tenant_id,
            reservation.root_run_id,
            committed=Money(
                amount=ledger.committed.amount - reservation.reserved.amount,
                currency=ledger.committed.currency,
            ),
            available=Money(
                amount=ledger.available.amount + reservation.reserved.amount,
                currency=ledger.available.currency,
            ),
        )

    def settle(
        self,
        receipt: UsageReceipt,
        idempotency_key: str | None = None,
    ) -> UsageReceipt:
        """按真实用量结算：幂等（同 receipt/幂等键不重复扣款）+ 释放未用余额。

        异常:
            DomainError: QUOTA_EXCEEDED（预留不存在或已终态或超额）。
        """
        with self._lock:
            reservation = self._reservations.get(receipt.reservation_id)
            if reservation is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            key = idempotency_key or str(receipt.receipt_id)
            if key in self._settled_receipt_keys:
                # 幂等：重复回执直接返回既有结算结果，不重复扣款。
                return self._receipts.get(key, receipt)
            if reservation.status in (
                ReservationStatus.SETTLED,
                ReservationStatus.RELEASED,
            ):
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留已终态，禁止再结算")
            settled = receipt.model_copy(update={"status": ReservationStatus.SETTLED})
            self._settle_ledger(reservation, receipt.actual_cost)
            self._reservations[reservation.reservation_id] = reservation.model_copy(
                update={"status": ReservationStatus.SETTLED}
            )
            self._receipts[key] = settled
            self._settled_receipt_keys.add(key)
            self._release_concurrency(reservation)
            return settled

    def settle_unknown(
        self, reservation_id: UUID, trace_id: str | None = None
    ) -> BudgetReservation:
        """流中断/超时：费用未知 → 转 PENDING 进入对账（不伪造零）。

        参数: reservation_id: UUID, trace_id: 关联 ID。 返回: BudgetReservation。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        with self._lock:
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                raise _raise(ErrorCode.QUOTA_EXCEEDED, "预留不存在", trace_id)
            pending = reservation.model_copy(update={"status": ReservationStatus.PENDING})
            self._reservations[reservation_id] = pending
            self._release_concurrency(reservation)
            return pending

    def record_attempt(
        self,
        reservation_id: UUID,
        attempt_no: int,
        outcome: str,
        *,
        tenant_id: UUID | None = None,
    ) -> bool:
        """登记一次被放弃的中间尝试（内存账本，幂等且不改预留/余额）。

        仅追加“被放弃尝试”事实：outcome 为 timeout/network/server_error/rate_limit
        等诊断分类；未知费用绝不折算为 0，预留状态、账本金额与回执均不变。
        同一 (reservation_id, ordinal) 首次登记返回 True，重复调用返回 False 且
        保留首次 outcome/时间。tenant_id 可由可信调用方显式提供用于隔离校验；
        WP-016 既有三位置参数调用保持兼容，缺省时取权威预留所属租户。

        参数:
            reservation_id: 预留 UUID。
            attempt_no: 预留内从 1 起的 ordinal。
            outcome: 非空诊断分类文本（最长 64 字符）。
            tenant_id: 可选调用方租户，用于跨租户拒绝。

        返回:
            bool：True=本次新增；False=同 ordinal 已登记（幂等重放）。

        异常:
            DomainError(QUOTA_EXCEEDED)：预留不存在或不属于 tenant_id。
            ValueError：ordinal/outcome/tenant_id 类型或取值非法。
        """
        ordinal, normalized = normalize_attempt(attempt_no, outcome)
        if tenant_id is not None and not isinstance(tenant_id, UUID):
            raise ValueError("tenant_id 必须为 UUID")
        with self._lock:
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            if tenant_id is not None and reservation.tenant_id != tenant_id:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不属于该租户")
            key = (reservation_id, ordinal)
            if key in self._attempts:
                # 先登记者权威：重放（包括 outcome 不同的迟到调用）不覆写事实。
                return False
            self._attempts[key] = AttemptLedgerRecord(
                id=uuid4(),
                tenant_id=reservation.tenant_id,
                reservation_id=reservation_id,
                ordinal=ordinal,
                outcome=normalized,
                recorded_at=self._clock.now(),
                reconciliation_id=uuid4(),
            )
            return True

    def list_attempts(
        self, reservation_id: UUID, *, tenant_id: UUID | None = None
    ) -> tuple[AttemptLedgerRecord, ...]:
        """按预留读取被放弃尝试明细（ordinal 升序，跨租户 fail-closed）。

        只读本账本内的 AttemptLedgerRecord，不把网关内存或审计事件当作账本；
        返回不可变 tuple，调用方无法借视图修改内部记录。

        参数:
            reservation_id: 预留 UUID。
            tenant_id: 可选调用方租户；提供时须与权威预留租户一致。

        返回:
            tuple[AttemptLedgerRecord, ...]：ordinal 升序的只读明细。

        异常:
            DomainError(QUOTA_EXCEEDED)：预留不存在或不属于 tenant_id。
            ValueError：tenant_id 类型非法。
        """
        if tenant_id is not None and not isinstance(tenant_id, UUID):
            raise ValueError("tenant_id 必须为 UUID")
        with self._lock:
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            if tenant_id is not None and reservation.tenant_id != tenant_id:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不属于该租户")
            records = [
                record
                for (record_reservation_id, _), record in self._attempts.items()
                if record_reservation_id == reservation_id
            ]
            return tuple(sorted(records, key=lambda record: record.ordinal))

    def release(self, reservation_id: UUID) -> Money:
        """释放未用预留（仅 RESERVED 可释放），退回根账本 available。

        参数: reservation_id: UUID。 返回: Money。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        with self._lock:
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留不存在")
            if reservation.status != ReservationStatus.RESERVED:
                raise DomainError(ErrorCode.QUOTA_EXCEEDED, "预留已终态，禁止释放")
            self._reservations[reservation_id] = reservation.model_copy(
                update={"status": ReservationStatus.RELEASED}
            )
            self._release_ledger(reservation)
            self._release_concurrency(reservation)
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

    def ledger(self, tenant_id: UUID, root_run_id: UUID) -> _RootLedger | None:
        """读取根账本快照（测试断言 available/committed/spent 平衡）。

        参数: tenant_id: 租户, root_run_id: 根任务。 返回: _RootLedger | None。
        """
        return self._ledgers.get((tenant_id, root_run_id))
