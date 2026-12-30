"""工作单元（UoW）实现：权威事务边界与 CAS 状态流转。

依据 specs/contracts/06_DATA_CONSISTENCY.md：
- 权威事务内写业务数据、版本、必要审计与 outbox；
- run/step 状态流转必须是合法 CAS（当前状态匹配才允许更新）；
- 同事务提交业务变更与事件，保证不丢事件（outbox 语义）。
"""

import contextlib
from collections.abc import Iterator
from typing import ClassVar
from uuid import UUID

from sqlalchemy import Engine, update
from sqlalchemy.orm import Session, sessionmaker

from industrial_ai.infrastructure.persistence.models import RunStatus, TaskRun


class UnitOfWork:
    """以单一权威事务聚合业务变更、事件与 outbox 的工作单元。

    用法:
        with UnitOfWork(factory) as uow:
            uow.session.add(...)
            uow.commit()
    异常:
        上下文管理器内异常自动回滚后原样抛出（见 base.session_scope）。
    """

    def __init__(self, factory: sessionmaker[Session]) -> None:
        """保存会话工厂；不在此建立连接（短事务原则）。"""
        self._factory = factory
        self.session: Session | None = None
        self._cm: contextlib.AbstractContextManager[Session] | None = None

    def __enter__(self) -> "UnitOfWork":
        """进入事务作用域。"""
        self._cm = session_scope_of(self._factory)
        self.session = self._cm.__enter__()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        """退出事务作用域：异常路径已回滚（session_scope 保证）。"""
        assert self._cm is not None
        self._cm.__exit__(exc_type, exc, tb)  # type: ignore[arg-type]
        self.session = None

    def commit(self) -> None:
        """提交当前权威事务（session_scope 退出时亦可隐式提交）。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        if self.session is not None:
            self.session.commit()


def session_scope_of(
    factory: sessionmaker[Session],
) -> contextlib.AbstractContextManager[Session]:
    """返回会话作用域上下文管理器（组合根外统一入口）。

    参数:
        factory: 会话工厂。
    返回:
        AbstractContextManager[Session]: 提交/回滚语义见 base.session_scope。
    """
    from industrial_ai.infrastructure.persistence.base import session_scope

    return session_scope(factory)


class RunStateCAS:
    """Run 状态流转 CAS 操作集合。

    约束：仅允许冻结状态机内的转移（决策表见 tools/verify_s00_protocol_matrix.py）；
    状态不匹配时返回 False，由调用方转为 VERSION_CONFLICT/STALE_FENCE 错误。
    """

    ALLOWED: ClassVar[dict[RunStatus, set[RunStatus]]] = {
        RunStatus.CREATED: {RunStatus.QUEUED, RunStatus.CANCELLED},
        RunStatus.QUEUED: {
            RunStatus.RUNNING,
            RunStatus.CANCEL_REQUESTED,
            RunStatus.CANCELLED,
        },
        RunStatus.RUNNING: {
            RunStatus.WAITING_CHILD,
            RunStatus.WAITING_HUMAN,
            RunStatus.PAUSED,
            RunStatus.CANCEL_REQUESTED,
            RunStatus.WAITING_RECONCILIATION,
            RunStatus.SUCCEEDED,
            RunStatus.PARTIAL_SUCCEEDED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
        },
        RunStatus.WAITING_CHILD: {
            RunStatus.QUEUED,
            RunStatus.RUNNING,
            RunStatus.CANCEL_REQUESTED,
        },
        RunStatus.WAITING_HUMAN: {
            RunStatus.QUEUED,
            RunStatus.RUNNING,
            RunStatus.CANCEL_REQUESTED,
        },
        RunStatus.PAUSED: {
            RunStatus.QUEUED,
            RunStatus.RUNNING,
            RunStatus.CANCEL_REQUESTED,
        },
        RunStatus.CANCEL_REQUESTED: {RunStatus.CANCELLED, RunStatus.FAILED},
        # 对账后仅人工结论显式转终态，无自动重试路径（04 冻结）。
        RunStatus.WAITING_RECONCILIATION: {
            RunStatus.SUCCEEDED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
        },
        # 终态无出边：SUCCEEDED/PARTIAL_SUCCEEDED/FAILED/CANCELLED 不允许转出。
        RunStatus.SUCCEEDED: set(),
        RunStatus.PARTIAL_SUCCEEDED: set(),
        RunStatus.FAILED: set(),
        RunStatus.CANCELLED: set(),
    }

    @staticmethod
    def transition(
        session: Session, run_id: str | UUID, expected: RunStatus, target: RunStatus
    ) -> bool:
        """对指定 run 执行状态 CAS 转移。

        参数:
            session: 权威事务会话。
            run_id: run 主键（UUID 或其字符串形式，内部强转）。
            expected: 调用方期望的当前状态（乐观锁）。
            target: 目标状态。
        返回:
            bool: 状态机允许且行存在并成功更新时 True，否则 False。
        """
        if target not in RunStateCAS.ALLOWED.get(expected, set()):
            return False
        # 已纳入 M09 的运行必须与检查点、事件和投递在同一事务提交。
        # 底层无授权上下文的单状态 CAS 只能处理未进入该协议的旧行。
        stmt = (
            update(TaskRun)
            .where(
                TaskRun.id == UUID(str(run_id)),
                TaskRun.status == expected,
                TaskRun.trace_id.is_(None),
            )
            .values(status=target, row_version=TaskRun.row_version + 1)
        )
        result = session.execute(stmt)
        # CursorResult.rowcount：UPDATE 命中行数（0 表示乐观锁未命中）。
        rowcount = int(getattr(result, "rowcount", 0) or 0)
        return rowcount == 1


def create_uow(engine: Engine) -> UnitOfWork:
    """便捷构造：由引擎构建 UoW。

    参数:
        engine: SQLAlchemy 引擎。
    返回:
        UnitOfWork: 绑定该引擎会话工厂的工作单元。
    """
    from industrial_ai.infrastructure.persistence.base import make_session_factory

    return UnitOfWork(make_session_factory(engine))


@contextlib.contextmanager
def uow_scope(engine: Engine) -> "Iterator[UnitOfWork]":
    """以引擎为单位的 UoW 作用域（组合根外便捷入口）。

    参数:
        engine: SQLAlchemy 引擎。
    返回:
        AbstractContextManager[UnitOfWork]: 退出时提交/回滚（异常路径）。
    """
    uow = create_uow(engine)
    with uow:
        yield uow
