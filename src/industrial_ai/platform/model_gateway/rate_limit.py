"""M03 限流器：滑动窗口速率 + 并发计数（WP-016，M02 配额口径对齐）。

与 M02 对齐（05 契约「速率限制滑窗/令牌桶可用Redis，权威配额PG」）：
- 本实现为内存滑动窗口 + 并发计数基线（离线轨确定性验证）；
- 生产可替换为 Redis 滑窗实现；Redis 故障时 fail-closed（拒绝新调用），
  绝不解除限制（M03-R02 并发配额扣减一致）；
- 时钟可注入（monotonic 秒），测试固定时钟推进，不依赖真实墙钟；
- 配额按 (tenant_id, profile_id) 键控：速率（窗口内调用数）与并发
  （在途调用数）双维，超限分别抛 RATE_LIMIT / QUOTA_EXCEEDED。
"""
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway.contracts import ModelProfile


class RateLimiter:
    """滑动窗口限流器：速率窗口 + 在途并发计数（注入时钟，锁保护并发一致性）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        """初始化限流器（窗口固定 60 秒，与 QuotaPolicy 分钟口径一致）。

        参数:
            clock: 单调时钟（None 时用 time.monotonic）。
        """
        self._clock = clock or time.monotonic
        self._window_seconds = 60.0
        # 关键区互斥锁（F5 整改）：速率窗口清理+计数与在途计数必须原子，
        # 否则并发下「先查后写」竞态可超卖速率/并发配额（对齐已验收
        # WP-015 quota.py 带锁组件口径）。
        self._lock = threading.Lock()
        # (tenant, profile) → 窗口内调用时间戳队列。
        self._windows: dict[tuple[UUID, UUID], deque[float]] = defaultdict(deque)
        # (tenant, profile) → 在途调用数。
        self._inflight: dict[tuple[UUID, UUID], int] = defaultdict(int)
        # (tenant, profile) → (每分钟速率上限, 并发上限)。
        self._limits: dict[tuple[UUID, UUID], tuple[int, int]] = {}

    def configure(self, tenant_id: UUID, profile: ModelProfile) -> None:
        """按画像注册配额上限（速率/并发双维，缺省则拒绝调用）。

        参数:
            tenant_id: 租户。
            profile: 模型画像（rate_limit_per_minute/concurrency_limit）。
        """
        with self._lock:
            self._limits[(tenant_id, profile.profile_id)] = (
                profile.rate_limit_per_minute,
                profile.concurrency_limit,
            )

    def acquire(self, tenant_id: UUID, profile: ModelProfile) -> None:
        """获取一次调用许可（速率 + 并发双维校验，超限 fail-closed，原子判定）。

        参数:
            tenant_id: 租户。
            profile: 模型画像。

        异常:
            DomainError: QUOTA_EXCEEDED（配额未配置/并发超限）、
                RATE_LIMIT（窗口速率超限）。
        """
        key = (tenant_id, profile.profile_id)
        with self._lock:
            limit = self._limits.get(key)
            if limit is None:
                # 配额未配置 → 拒绝调用（不解除限制）。
                raise DomainError(
                    ErrorCode.QUOTA_EXCEEDED, "模型配额未配置，拒绝调用", retryable=True
                )
            rate, concurrency = limit
            # 先清理窗口外过期时间戳，再比较窗口内计数。
            now = self._clock()
            window = self._windows[key]
            while window and now - window[0] >= self._window_seconds:
                window.popleft()
            if len(window) >= rate:
                raise DomainError(
                    ErrorCode.RATE_LIMIT, "模型调用速率超限", retryable=True
                )
            if self._inflight[key] >= concurrency:
                raise DomainError(
                    ErrorCode.QUOTA_EXCEEDED, "模型并发配额超限", retryable=True
                )
            # 记录占用：窗口时间戳与在途计数同时递增（扣减一致）。
            window.append(now)
            self._inflight[key] += 1

    def release(self, tenant_id: UUID, profile: ModelProfile) -> None:
        """释放一次在途占用（与 acquire 严格对称，异常路径必须调用）。

        参数:
            tenant_id: 租户。
            profile: 模型画像。
        """
        key = (tenant_id, profile.profile_id)
        with self._lock:
            if self._inflight.get(key, 0) > 0:
                self._inflight[key] -= 1
