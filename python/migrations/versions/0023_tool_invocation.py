"""M20 工具发起记录，一次性关联至 M09 的动作回执。

只保存对象指针、摘要、范围和追踪号，不另设动作状态、结果正文或重试控制。
"""

from alembic import op

revision = "0023"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """为每个受权动作分配唯一发起记录。

    事务提交后才可向连接器发起请求。崩溃后没有可靠答复时保留对账依据。
    """
    op.execute("""
        CREATE TABLE tool_invocation_ref (
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            run_id uuid NOT NULL,
            receipt_id uuid NOT NULL,
            effect_key varchar(64) NOT NULL CHECK (length(effect_key)=64),
            tool_id uuid NOT NULL,
            version integer NOT NULL,
            manifest_id uuid NOT NULL,
            connector_digest varchar(64) NOT NULL CHECK (length(connector_digest)=64),
            call_digest varchar(64) NOT NULL CHECK (length(call_digest)=64),
            trace_id uuid NOT NULL,
            dispatched_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(tenant_id,effect_key),
            UNIQUE(tenant_id,receipt_id),
            FOREIGN KEY(tenant_id,project_id,tool_id,version)
              REFERENCES tool_revision(tenant_id,project_id,tool_id,version)
        )
    """)


def downgrade() -> None:
    """撤销专用的关联表。

    仅在未接入调用的独立环境或已经停机并归档完整对账记录后适用。
    """
    op.drop_table("tool_invocation_ref")
