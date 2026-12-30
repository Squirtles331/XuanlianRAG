"""Alembic 迁移环境：绑定工程配置与 ORM 元数据。

设计：
- 数据库连接统一来自 industrial_ai.bootstrap.settings（fail-closed 校验），
  不在 alembic.ini 内硬编码连接串（禁止明文凭证入库）；
- target_metadata 使用 infrastructure.persistence.models.Base，
  保证迁移与 ORM 模型同源；
- 离线模式（--sql）支持迁移 SQL 审查，供"禁止破坏性生产迁移"评审使用。
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from industrial_ai.bootstrap.settings import load_settings
from industrial_ai.infrastructure.persistence.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    """从工程配置解析迁移目标连接串。

    返回:
        str: SQLAlchemy 连接串（由环境变量/配置文件显式提供）。
    异常:
        ValidationError/RuntimeError: 配置缺失时按 fail-closed 拒绝执行迁移。
    """
    settings = load_settings()
    assert settings.database_url, "database_url 未配置（禁止隐式默认连接执行迁移）"
    return settings.database_url


def run_migrations_offline() -> None:
    """离线模式：仅生成迁移 SQL 不连接数据库（生产变更评审用）。"""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式：真实连接执行迁移（测试环境为真实 sqlite/PG 实例）。"""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = _database_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
