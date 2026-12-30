"""协同计划的不可变修订。

权威执行状态、计费和事件仍归 M09 与 M02。
"""

from alembic import op

revision = "0033"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """只登记当前模块关系。

    所有外键都包含所属租户与项目。
    """
    op.execute("""
CREATE TABLE collaboration_plan(
    tenant_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
    root_run uuid NOT NULL, parent_run uuid NOT NULL, occurrence_id uuid NOT NULL,
    owner_id uuid NOT NULL, release_id uuid NOT NULL, revision integer NOT NULL,
    trace_id uuid NOT NULL, PRIMARY KEY (tenant_id,project_id,plan_id),
    UNIQUE(tenant_id,project_id,parent_run,occurrence_id)
)
    """)
    op.execute("""
CREATE TABLE plan_revision(
    tenant_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision BETWEEN 1 AND 3),
    digest varchar(64) NOT NULL, ir_hash varchar(64) NOT NULL, body jsonb NOT NULL,
    trace_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id,project_id,plan_id,revision),
    FOREIGN KEY (tenant_id,project_id,plan_id)
      REFERENCES collaboration_plan(tenant_id,project_id,plan_id)
)
    """)


def downgrade() -> None:
    """按依赖反序解除本次登记。

    不改写已有运行与账目。
    """
    op.drop_table("plan_revision")
    op.drop_table("collaboration_plan")
