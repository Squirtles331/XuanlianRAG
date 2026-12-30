"""记录纠错案例候选与幂等命令。

只保存受权来源与评价、审批、资产引用，正文归各来源模块保管。
"""

from alembic import op

revision = "0031"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """在项目内限制同一反馈、同一目标被重复采纳。

    命令键按操作者和操作类型隔离。
    """
    op.execute("""
        CREATE TABLE experience_candidate(
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            feedback_id uuid NOT NULL, asset_id uuid NOT NULL, actor_id uuid NOT NULL,
            revision int NOT NULL CHECK (revision BETWEEN 1 AND 3),
            body jsonb NOT NULL, trace_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(tenant_id,project_id,id), UNIQUE(tenant_id,project_id,feedback_id,asset_id)
        )
    """)
    op.execute("""
        CREATE TABLE experience_command(
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, actor_id uuid NOT NULL,
            operation varchar(48) NOT NULL, key_digest varchar(64) NOT NULL,
            request_digest varchar(64) NOT NULL, candidate_id uuid NOT NULL,
            receipt jsonb NOT NULL, trace_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(tenant_id,project_id,actor_id,operation,key_digest),
            FOREIGN KEY(tenant_id,project_id,candidate_id)
                REFERENCES experience_candidate(tenant_id,project_id,id)
        )
    """)


def downgrade() -> None:
    """按依赖关系移除候选命令和记录。

    既有反馈、审核和资产修订保持不变。
    """
    op.drop_table("experience_command")
    op.drop_table("experience_candidate")
