"""同代际写入和核验互斥，跨网络调用时不维持主库事务。

工作租约仍由外部运行时核验。会话锁只用于同一代际的短暂串行窗口，连接
丢失时停止发送，未知副作用通过下一次精确回读恢复。
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.contracts.errors import DomainError, ErrorCode


def _key(generation: UUID) -> int:
    """将代际转换为固定的主库锁号。

    锁号碰撞最多造成额外等待，不能替代完整的租户和版本核验。
    """
    return int.from_bytes(generation.bytes[:8], "big", signed=True)


def guard(conn: Connection, generation: UUID) -> None:
    """保护既有单事务核验和发布，禁止与跨事务修复交错。

    尝试失败立即回退，不能占住文档锁等待另一工作进程回到主库。
    """
    if not conn.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), dict(key=_key(generation))):
        raise DomainError(ErrorCode.RATE_LIMIT, "代际正在维护", retryable=True)


@contextmanager
def serial(engine: Engine, generation: UUID) -> Iterator[Callable[[], None]]:
    """隔离串行会话的底层连接异常。

    任何主库故障都要求重新从持久回执核对，禁止把网络详情暴露给调用方。
    """
    try:
        with _connection(engine, generation) as check:
            yield check
    except SQLAlchemyError:
        raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "主库串行会话不可用") from None


@contextmanager
def _connection(engine: Engine, generation: UUID) -> Iterator[Callable[[], None]]:
    """持有独立的自动提交会话，按页排斥同代写者。

    会话锁必须显式释放，不能让连接池接手仍有锁的物理连接。
    不确定解锁时丢弃物理连接。每个主库事务还会独立复核墓碑和修订。
    """
    args = dict(key=_key(generation))
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        try:
            acquired = conn.scalar(text("SELECT pg_try_advisory_lock(:key)"), args)
        except Exception:
            conn.invalidate()
            raise
        if not acquired:
            raise DomainError(ErrorCode.RATE_LIMIT, "代际正在维护", retryable=True)
        try:
            pid = conn.scalar(text("SELECT pg_backend_pid()"))

            def check() -> None:
                """在投递及回写前核实仍使用持锁的同一物理会话。

                会话断开或服务端发生切换时只能回源重试。
                """
                if conn.invalidated or conn.scalar(text("SELECT pg_backend_pid()")) != pid:
                    raise DomainError(ErrorCode.STALE_FENCE, "索引串行会话已失效")

            yield check
        finally:
            try:
                if conn.invalidated or not conn.scalar(
                    text("SELECT pg_advisory_unlock(:key)"), args
                ):
                    raise DomainError(ErrorCode.STALE_FENCE, "代际串行权已失效")
            except Exception:
                conn.invalidate()
                raise
