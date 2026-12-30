"""协同计划的共享项及冲突记录。

权威执行状态、计费和事件仍归 M09 与 M02。
"""

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """只登记当前模块关系。

    所有外键都包含所属租户与项目。
    """
    op.execute("""
CREATE TABLE blackboard_entry(
    tenant_id uuid NOT NULL, project_id uuid NOT NULL, plan_id uuid NOT NULL,
    revision integer NOT NULL, writer uuid NOT NULL, command uuid NOT NULL,
    entry_key varchar(64) NOT NULL, version integer NOT NULL CHECK (version > 0),
    conflict boolean NOT NULL, body jsonb NOT NULL, trace_id uuid NOT NULL,
    PRIMARY KEY (tenant_id,project_id,plan_id,command),
    FOREIGN KEY (tenant_id,project_id,plan_id,revision)
      REFERENCES plan_revision(tenant_id,project_id,plan_id,revision),
    FOREIGN KEY (tenant_id,project_id,plan_id,writer)
      REFERENCES assignment(tenant_id,project_id,plan_id,item_id)
)
    """)
    op.execute("""
CREATE UNIQUE INDEX blackboard_accepted_version ON blackboard_entry
 (tenant_id,project_id,plan_id,entry_key,version) WHERE NOT conflict
    """)


def downgrade() -> None:
    """按依赖反序解除本次登记。

    不改写已有运行与账目。
    """
    op.drop_table("blackboard_entry")
