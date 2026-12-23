"""UTC 时钟抽象：隔离系统时间获取，支撑幂等、租约与期限计算。

约束（specs/contracts/06）：全部时间为 UTC；测试可注入确定性时钟，
禁止业务代码直接散布 datetime.now()。
"""

from abc import ABC, abstractmethod
from datetime import UTC, datetime


class Clock(ABC):
    """时钟抽象：生产实现委托系统时间，测试实现固定/推进时间。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    @abstractmethod
    def now(self) -> datetime:
        """返回当前 UTC 时间。

        返回: datetime。 异常与事务/幂等约束见模块级说明与冻结契约。
        """


class SystemClock(Clock):
    """系统时钟：生产默认实现。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def now(self) -> datetime:
        """返回真实当前 UTC 时间（带时区信息）。

        返回: datetime。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return datetime.now(UTC)


class FrozenClock(Clock):
    """冻结时钟：测试确定性时间，支持显式推进。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def __init__(self, start: datetime) -> None:
        """以固定起点初始化。"""
        self._current = start

    def now(self) -> datetime:
        """返回当前冻结时间。

        返回: datetime。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return self._current

    def advance(self, seconds: float) -> None:
        """显式推进时间（仅测试路径使用）。

        参数: seconds: float。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        from datetime import timedelta

        self._current = self._current + timedelta(seconds=seconds)
