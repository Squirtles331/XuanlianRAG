"""M06 会话与运行详情，以及 M09 人工决定的版本和命令摘要。

执行状态只在 task_run 上保存，详情表不复制运行状态或任何正文。
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0010"
down_revision: str = "0009"
branch_labels = None
depends_on = None


def _uuid(name: str) -> sa.Column:
    """声明非空的租户内标识。

    标识由可信服务分配，失败重放时不依赖数据库生成默认值。
    """
    return sa.Column(name, sa.Uuid(), nullable=False)


def upgrade() -> None:
    """为会话和执行记录建立同租户约束，保留旧人工待办的未知值。

    旧待办不能因新列出现而自动获得可执行的审批动作。
    """
    op.create_table(
        "agent_session",
        _uuid("session_id"),
        _uuid("tenant_id"),
        _uuid("project_id"),
        _uuid("principal_id"),
        _uuid("agent_id"),
        _uuid("trace_id"),
        sa.Column("version", sa.BigInteger(), nullable=False, server_default="1"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("session_id"),
        sa.CheckConstraint("version>0"),
        sa.UniqueConstraint("tenant_id", "agent_id", "session_id"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "agent_id"], ["agent_definition.tenant_id", "agent_definition.id"]
        ),
    )
    op.create_table(
        "agent_run_detail",
        _uuid("run_id"),
        _uuid("tenant_id"),
        _uuid("agent_id"),
        _uuid("release_id"),
        _uuid("input_ref"),
        _uuid("trace_id"),
        _uuid("budget_ref"),
        _uuid("principal_id"),
        _uuid("project_id"),
        sa.Column("input_digest", sa.String(64), nullable=False),
        sa.Column("purpose", sa.String(64), nullable=False),
        sa.Column("result_digest", sa.String(64)),
        sa.CheckConstraint("(result_ref IS NULL) = (result_digest IS NULL)"),
        sa.Column("session_id", sa.Uuid()),
        sa.Column("result_ref", sa.Uuid()),
        sa.Column("session_version", sa.BigInteger()),
        sa.PrimaryKeyConstraint("run_id"),
        sa.CheckConstraint("(session_id IS NULL) = (session_version IS NULL)"),
        sa.ForeignKeyConstraint(["tenant_id", "run_id"], ["task_run.tenant_id", "task_run.id"]),
        sa.ForeignKeyConstraint(
            ["tenant_id", "agent_id", "release_id"],
            ["agent_release.tenant_id", "agent_release.agent_id", "agent_release.id"],
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "agent_id", "session_id"],
            ["agent_session.tenant_id", "agent_session.agent_id", "agent_session.session_id"],
        ),
    )
    op.add_column("human_action_request", sa.Column("allowed_actions", JSONB()))
    op.add_column("human_action_request", sa.Column("command_hash", sa.String(64)))
    op.add_column("human_action_request", sa.Column("trace_id", sa.Uuid()))
    op.create_index("ix_human_run_state", "human_action_request", ["tenant_id", "run_id", "state"])


def downgrade() -> None:
    """只允许在新增数据为空时回退。

    运行、会话或审批有关联数据后禁止静默丢失历史。
    """
    conn = op.get_bind()
    conn.exec_driver_sql(
        "LOCK TABLE human_action_request,agent_session,agent_run_detail IN ACCESS EXCLUSIVE MODE"
    )
    if conn.exec_driver_sql(
        "SELECT 1 FROM human_action_request WHERE allowed_actions IS NOT NULL "
        "OR command_hash IS NOT NULL OR trace_id IS NOT NULL UNION ALL SELECT 1 FROM agent_session "
        "UNION ALL SELECT 1 FROM agent_run_detail LIMIT 1"
    ).first():
        raise RuntimeError("已有会话、执行或人工处理数据，不允许直接回退")
    op.drop_index("ix_human_run_state", table_name="human_action_request")
    for field in ("trace_id", "command_hash", "allowed_actions"):
        op.drop_column("human_action_request", field)
    op.drop_table("agent_run_detail")
    op.drop_table("agent_session")
