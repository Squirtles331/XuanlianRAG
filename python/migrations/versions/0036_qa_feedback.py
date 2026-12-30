"""记录问答反馈及原始对象引用。

反馈不能修改原答案或触发自动发布。
"""

from alembic import op

revision = "0036"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """按项目和主体隔离幂等键。

    已核验的运行及回答引用可用于受控纠错流程。
    """
    op.execute("""
        CREATE TABLE qa_feedback(
            id uuid PRIMARY KEY,tenant_id uuid NOT NULL,project_id uuid NOT NULL,
            principal_id uuid NOT NULL,key_hash varchar(64) NOT NULL,
            run_id uuid NOT NULL,answer_id uuid NOT NULL,body jsonb NOT NULL,
            trace_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(tenant_id,project_id,principal_id,key_hash)
        )
    """)


def downgrade() -> None:
    """只回退反馈记录。

    不修改原问答记录。
    """
    op.drop_table("qa_feedback")
