"""协同计划的委派与预算绑定。

权威执行状态、计费和事件仍归 M09 与 M02。
"""

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """只登记当前模块关系。

    所有外键都包含所属租户与项目。
    """
    op.execute("""
CREATE TABLE assignment (
    tenant_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
    revision integer NOT NULL, item_id uuid NOT NULL, child_run uuid NOT NULL,
    effect varchar(64) NOT NULL, release_id uuid NOT NULL, budget_ref uuid NOT NULL,
    budget bigint NOT NULL CHECK (budget >= 0), body jsonb NOT NULL, trace_id uuid NOT NULL,
    PRIMARY KEY (tenant_id,project_id,plan_id,item_id),
    UNIQUE(tenant_id,child_run), UNIQUE(tenant_id,effect),
    FOREIGN KEY (tenant_id,project_id,plan_id,revision)
      REFERENCES plan_revision(tenant_id,project_id,plan_id,revision)
)
    """)


def downgrade() -> None:
    """按依赖反序解除本次登记。

    不改写已有运行与账目。
    """
    op.drop_table("assignment")
