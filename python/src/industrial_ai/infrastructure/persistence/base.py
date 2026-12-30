"""持久化基座：引擎构建、会话作用域与事务边界。

事务边界（specs/contracts/06_DATA_CONSISTENCY.md）：
- 短事务：长网络调用不得持锁；每并发任务独立 session；
- session_scope 统一 commit/rollback，异常时回滚并向上抛出原始异常；
- 禁止共享全局 session 与隐式单例，调用方显式获取作用域。
"""

import contextlib
from collections.abc import Iterator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from industrial_ai.bootstrap.settings import Settings


def create_engine_from_settings(settings: Settings) -> Engine:
    """根据配置构建 SQLAlchemy 引擎。

    参数:
        settings: 进程配置（database_url 必须已通过 fail-closed 校验）。
    返回:
        Engine: 已配置连接池的引擎；sqlite 测试路径禁用连接池复用。
    """
    if settings.database_url is None:
        raise RuntimeError("database_url 未配置：不得构建引擎（禁止隐式默认连接）")
    url = settings.database_url
    if url == "sqlite:///:memory:":
        # 内存库必须共享同一连接，否则建表与后续会话使用不同库（真实缺陷防护）。
        from sqlalchemy.pool import StaticPool

        return create_engine(url, poolclass=StaticPool, connect_args={"check_same_thread": False})
    if url.startswith("sqlite"):
        return create_engine(url, connect_args={"check_same_thread": False})
    # PG 生产/联调路径：池大小候选值，真实容量批准后调整。
    return create_engine(url, pool_size=5, max_overflow=10, pool_pre_ping=True)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """构建会话工厂。

    参数:
        engine: SQLAlchemy 引擎。
    返回:
        sessionmaker: 绑定引擎的会话工厂（expire_on_commit 关闭以支持提交后读取）。
    """
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


@contextlib.contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """事务作用域：进入开事务，正常退出提交，异常回滚并原样抛出。

    参数:
        factory: 会话工厂。
    返回:
        Iterator[Session]: 单事务会话。
    异常:
        原样向上传递业务异常；回滚失败时优先抛出回滚错误以暴露基础设施故障。
    """
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
