"""M02 配额治理：限流（滑动窗口）、并发控制与分层配额策略（WP-015）。

实现 M02-R02 限流/配额/并发语义：
- 滑动窗口速率限制：按策略在时间窗内的调用数封顶，超限返回 RATE_LIMIT
  （可重试），窗口推进后自动恢复（可测试的拒绝/等待策略）。
- 并发限制：在途调用数封顶，超限返回 RATE_LIMIT，结算/释放后释放槽位。
- 分层配额：QuotaGovernor 登记各层级 QuotaPolicy，按租户解析根预算上限，
  额度层级（租户/项目/Agent/根任务/节点/模型）以策略 scope 表达。
- 时钟可注入：测试固定时钟，确定性推进窗口，不依赖运行时刻。
"""
from collections import deque
from threading import Lock
from uuid import UUID

from industrial_ai.contracts.clock import Clock, SystemClock
from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.platform.resources.contracts import Money, QuotaLevel, QuotaPolicy


def _deny(code: ErrorCode, message: str, trace_id: str | None) -> DomainError:
    """构造带关联 ID 的可诊断领域错误（M02-R02：可重试性 + 关联 ID）。

    参数: code: 冻结错误码, message: 脱敏消息, trace_id: 关联 ID（可空）。
    返回: DomainError。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    details: list[ErrorDetail] = []
    if trace_id:
        details.append(ErrorDetail(type="correlation_id", message=trace_id))
    return DomainError(code, message, details=details)


class SlidingWindowRateLimiter:
    """滑动窗口速率限制器：窗口内调用数封顶，推进后自动恢复。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, clock: Clock | None = None) -> None:
        """初始化空窗口表；缺省时钟为系统时钟（测试注入 FrozenClock）。"""
        self._clock = clock or SystemClock()
        self._windows: dict[UUID, deque[float]] = {}
        self._lock = Lock()

    def acquire(
        self, policy: QuotaPolicy, trace_id: str | None = None
    ) -> None:
        """尝试占用一个速率槽位；超限抛出 RATE_LIMIT（不静默等待）。

        参数: policy: 配额策略（窗口=60s，上限=max_calls_per_minute）。
              trace_id: 关联 ID（写入错误明细）。
        异常: DomainError(RATE_LIMIT)：窗口内调用数已达上限。
        """
        # 每秒以 epoch 时间戳记录调用；锁内先清理窗口外记录再判定，
        # 保证并发下计数不会超额（先判定后追加的原子性由锁保证）。
        with self._lock:
            now = self._clock.now().timestamp()
            window = self._windows.setdefault(policy.policy_id, deque())
            while window and now - window[0] >= 60.0:
                window.popleft()
            if len(window) >= policy.max_calls_per_minute:
                raise _deny(
                    ErrorCode.RATE_LIMIT,
                    "速率限制触发：每分钟调用数已达上限",
                    trace_id,
                )
            window.append(now)

    def reset(self) -> None:
        """清空全部窗口（测试隔离用，非生产路径）。

        返回: 无。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        with self._lock:
            self._windows.clear()


class ConcurrencyLimiter:
    """并发限制器：在途调用数封顶，释放后归还槽位。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self) -> None:
        """初始化空在途计数表。"""
        self._active: dict[UUID, int] = {}
        self._lock = Lock()

    def acquire(self, policy: QuotaPolicy, trace_id: str | None = None) -> None:
        """尝试占用一个并发槽位；超限抛出 RATE_LIMIT。

        参数: policy: 配额策略（上限=max_concurrency）。 trace_id: 关联 ID。
        异常: DomainError(RATE_LIMIT)：在途调用数已达上限。
        """
        with self._lock:
            active = self._active.get(policy.policy_id, 0)
            if active >= policy.max_concurrency:
                raise _deny(
                    ErrorCode.RATE_LIMIT,
                    "并发限制触发：在途调用数已达上限",
                    trace_id,
                )
            self._active[policy.policy_id] = active + 1

    def release(self, policy: QuotaPolicy) -> None:
        """归还一个并发槽位（结算/释放/未知后调用）。

        参数: policy: 配额策略。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        with self._lock:
            active = self._active.get(policy.policy_id, 0)
            self._active[policy.policy_id] = max(active - 1, 0)


class QuotaGovernor:
    """配额治理器：登记分层策略并统一执行根预算/限流/并发。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, clock: Clock | None = None) -> None:
        """初始化空策略表与限流/并发器。"""
        self._clock = clock or SystemClock()
        self._policies: dict[UUID, QuotaPolicy] = {}
        self._rate = SlidingWindowRateLimiter(self._clock)
        self._concurrency = ConcurrencyLimiter()

    def register(self, policy: QuotaPolicy) -> None:
        """登记一条配额策略（policy_id 覆盖则替换）。

        参数: policy: QuotaPolicy。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        self._policies[policy.policy_id] = policy

    def root_budget(
        self,
        tenant_id: UUID,
        *,
        project_id: UUID | None = None,
        agent_id: UUID | None = None,
        root_run_id: UUID | None = None,
        node_id: str | None = None,
        model_profile_id: UUID | None = None,
    ) -> Money | None:
        """解析租户根预算上限：取各适用层级 max_root_budget 的最小值（fail-closed）。

        M02-R01 分层限额：租户/项目/Agent/根任务/节点/模型各层均可登记
        max_root_budget，实际生效上限取各适用层级的最小金额（最严）。某层
        scope 维度未提供时按该层所有已登记策略纳入（取 min，fail-closed，不因
        缺 scope 放宽）；提供 scope 时仅纳入与该维度匹配的策略（精确解析）。
        租户层策略恒适用。无任何适用策略时返回 None（表示不限，向后兼容）。

        参数: tenant_id: 租户 ID；project_id/agent_id/root_run_id/node_id/
              model_profile_id: 可选各层 scope 维度（缺省 None=不按维度过滤）。
        返回: Money | None（无适用策略时为 None=不限）。
        """
        def _applicable(policy: QuotaPolicy) -> bool:
            """判定策略是否适用于当前 scope（租户层恒适用，其余层按维度匹配）。"""
            if policy.level == QuotaLevel.TENANT:
                return True
            if policy.level == QuotaLevel.PROJECT:
                return project_id is None or policy.project_id == project_id
            if policy.level == QuotaLevel.AGENT:
                return agent_id is None or policy.agent_id == agent_id
            if policy.level == QuotaLevel.ROOT_TASK:
                return root_run_id is None or policy.root_run_id == root_run_id
            if policy.level == QuotaLevel.NODE:
                return node_id is None or policy.node_id == node_id
            if policy.level == QuotaLevel.MODEL:
                return model_profile_id is None or policy.model_profile_id == model_profile_id
            return False

        applicable: list[QuotaPolicy] = [
            policy
            for policy in self._policies.values()
            if policy.tenant_id == tenant_id and _applicable(policy)
        ]
        if not applicable:
            return None
        # 最严上限：取各适用层级 max_root_budget 的最小金额（fail-closed）。
        return min(
            (policy.max_root_budget for policy in applicable), key=lambda m: m.amount
        )

    def policy_for(
        self,
        tenant_id: UUID,
        level: QuotaLevel = QuotaLevel.TENANT,
        model_profile_id: UUID | None = None,
    ) -> QuotaPolicy | None:
        """按租户与层级解析适用策略（模型层可再按 model_profile_id 细分）。

        参数: tenant_id: 租户, level: 配额层级, model_profile_id: 可选模型画像。
        返回: QuotaPolicy | None。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        candidates = [
            p for p in self._policies.values() if p.tenant_id == tenant_id
        ]
        if model_profile_id is not None:
            model_match = [
                p
                for p in candidates
                if p.level == QuotaLevel.MODEL
                and p.model_profile_id == model_profile_id
            ]
            if model_match:
                return model_match[0]
        for candidate in candidates:
            if candidate.level == level:
                return candidate
        return next((p for p in candidates if p.level == QuotaLevel.TENANT), None)

    def acquire(self, policy: QuotaPolicy | None, trace_id: str | None = None) -> None:
        """执行限流与并发检查（policy 为 None 时跳过，向后兼容无限流基线）。

        参数: policy: 配额策略（可空）。 trace_id: 关联 ID。
        异常: DomainError(RATE_LIMIT)：限流或并发超限。
        """
        if policy is None:
            return
        self._rate.acquire(policy, trace_id)
        self._concurrency.acquire(policy, trace_id)

    def release(self, policy: QuotaPolicy | None) -> None:
        """归还并发槽位（结算/释放/未知后调用）。

        参数: policy: 配额策略（可空）。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        if policy is None:
            return
        self._concurrency.release(policy)
