"""保存工作流编译件和与 M04 已发布清单的不可变关联。

活跃指针仍由 M04 保管，运行检查点由 M09 管理。
"""

from alembic import op

revision = "0030"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """用唯一约束固定项目、修订和编译内容。

    相同源图可因受权版本更新产生不同编译件，但不能覆盖旧清单。
    """
    op.execute("""
        CREATE TABLE workflow_ir(
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, workflow_id uuid NOT NULL,
            revision_id uuid NOT NULL, digest varchar(64) NOT NULL, body jsonb NOT NULL,
            actor_id uuid NOT NULL, trace_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(tenant_id,project_id,workflow_id,revision_id,digest),
            FOREIGN KEY(tenant_id,project_id,workflow_id,revision_id)
                REFERENCES workflow_revision(tenant_id,project_id,workflow_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE workflow_release(
            manifest_id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            workflow_id uuid NOT NULL, revision_id uuid NOT NULL, digest varchar(64) NOT NULL,
            manifest_digest varchar(64) NOT NULL, actor_id uuid NOT NULL, trace_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY(tenant_id,project_id,workflow_id,revision_id,digest)
                REFERENCES workflow_ir(tenant_id,project_id,workflow_id,revision_id,digest)
        )
    """)


def downgrade() -> None:
    """先移除清单引用，再清除编译件。

    降级前必须核实运行中和留存期内的工作流已完成迁移。
    """
    op.execute("DROP TABLE workflow_release")
    op.execute("DROP TABLE workflow_ir")
