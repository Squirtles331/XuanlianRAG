"""M09 任务范围、运行版本、重试来源、检查点和命令回执。

0008 继承 0007。保留既有任务与运行记录，缺失的历史范围不从当前用户推断。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _uuid(name: str) -> sa.Column:
    """为新增表构造非空标识列。

    标识由任务服务传入，重放命令时沿用既有记录。
    """
    return sa.Column(name, sa.Uuid(), nullable=False)


def _created_at() -> sa.Column:
    """使用数据库当前事务时间记录写入时刻。

    检查点依赖显式版本排序，时间戳仅用于审计。
    """
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade() -> None:
    """扩展任务与运行表，创建不可变检查点及命令回执。

    旧行保留空范围和跟踪标识。所有新关联都通过租户复合外键校验。
    """
    # 旧任务没有可证明的项目、智能体和用途。保持未知，避免迁移时把历史任务
    # 错归到某个项目。身份与权限由 M09 按请求重新核验。
    op.add_column("task", sa.Column("project_id", sa.Uuid(), nullable=True))
    op.add_column("task", sa.Column("agent_id", sa.Uuid(), nullable=True))
    op.add_column("task", sa.Column("purpose", sa.String(64), nullable=True))
    op.create_foreign_key(
        "fk_task_agent_definition",
        "task",
        "agent_definition",
        ["tenant_id", "agent_id"],
        ["tenant_id", "id"],
    )
    op.create_index("ix_task_project_owner", "task", ["tenant_id", "project_id", "owner", "id"])

    op.add_column(
        "task_run", sa.Column("row_version", sa.BigInteger(), nullable=False, server_default="1")
    )
    op.add_column("task_run", sa.Column("retry_of", sa.Uuid(), nullable=True))
    op.add_column("task_run", sa.Column("trace_id", sa.Uuid(), nullable=True))
    op.create_check_constraint("ck_task_run_version", "task_run", "row_version >= 1")
    op.create_check_constraint("ck_task_run_retry_source", "task_run", "retry_of <> id")
    # 重试产生全新 Run，旧运行保留原有终态。跨表引用时同时核验租户和运行标识，
    # 防止已知其他租户的 UUID 后把检查点、重试链或命令回执挂到错误的运行。
    op.create_index("uq_task_run_tenant_id", "task_run", ["tenant_id", "id"], unique=True)
    op.create_foreign_key(
        "fk_task_run_retry",
        "task_run",
        "task_run",
        ["tenant_id", "retry_of"],
        ["tenant_id", "id"],
    )
    op.create_index("ix_task_run_task", "task_run", ["tenant_id", "task_id", "created_at"])

    op.create_table(
        "task_checkpoint",
        _uuid("id"),
        _uuid("tenant_id"),
        _uuid("run_id"),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("body", JSONB(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        _uuid("trace_id"),
        _created_at(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "run_id", "version", name="uq_task_checkpoint_version"),
        sa.CheckConstraint("version >= 1", name="ck_task_checkpoint_version"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["task_run.tenant_id", "task_run.id"],
            name="fk_task_checkpoint_run",
        ),
    )
    # 已经用于恢复的输入输出引用和 IR 版本必须稳定。纠正只能追加新版本，
    # 避免修改旧正文或摘要使历史恢复结果不可重现。
    op.execute("""
        CREATE FUNCTION reject_task_checkpoint_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'task_checkpoint is immutable'
                USING ERRCODE = '23514', CONSTRAINT = 'ck_task_checkpoint_immutable';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER task_checkpoint_immutable
        BEFORE UPDATE OR DELETE ON task_checkpoint
        FOR EACH ROW EXECUTE FUNCTION reject_task_checkpoint_change()
    """)
    op.create_table(
        "task_command",
        _uuid("tenant_id"),
        _uuid("project_id"),
        _uuid("actor_id"),
        sa.Column("operation", sa.String(64), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        _uuid("run_id"),
        sa.Column("response", JSONB(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("tenant_id", "project_id", "actor_id", "operation", "key_hash"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["task_run.tenant_id", "task_run.id"],
            name="fk_task_command_run",
        ),
    )


def downgrade() -> None:
    """回退 0008 的新增结构，保留旧任务和运行的原列。

    检查点、回执、范围及运行关联会丢失，仅在隔离测试库演练。
    """
    op.drop_table("task_command")
    op.drop_table("task_checkpoint")
    op.execute("DROP FUNCTION reject_task_checkpoint_change()")
    op.drop_index("ix_task_run_task", table_name="task_run")
    op.drop_constraint("fk_task_run_retry", "task_run", type_="foreignkey")
    op.drop_index("uq_task_run_tenant_id", table_name="task_run")
    op.drop_constraint("ck_task_run_retry_source", "task_run", type_="check")
    op.drop_constraint("ck_task_run_version", "task_run", type_="check")
    op.drop_column("task_run", "trace_id")
    op.drop_column("task_run", "retry_of")
    op.drop_column("task_run", "row_version")
    op.drop_index("ix_task_project_owner", table_name="task")
    op.drop_constraint("fk_task_agent_definition", "task", type_="foreignkey")
    op.drop_column("task", "purpose")
    op.drop_column("task", "agent_id")
    op.drop_column("task", "project_id")
