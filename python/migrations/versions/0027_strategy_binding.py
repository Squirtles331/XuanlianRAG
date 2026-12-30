"""按智能体追加受审的订阅。

授权、回归结果、发布状态和运行实例仍由原始所有者维护。
"""

from alembic import op

revision = "0027"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """创建按租户和项目隔离的版本表。

    只记录引用和影响摘要，外键防止跨租户引用资产包。
    """
    op.execute("""
        CREATE TABLE strategy_binding(
            tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            agent_id uuid NOT NULL, revision bigint NOT NULL CHECK(revision>0),
            bundle_key varchar(128) NOT NULL, bundle_id uuid NOT NULL,
            body jsonb NOT NULL, author_id uuid NOT NULL, trace_id uuid NOT NULL,
            PRIMARY KEY(tenant_id,project_id,agent_id,revision),
            FOREIGN KEY(tenant_id,bundle_id) REFERENCES asset_bundle(tenant_id,id)
        )
    """)
    op.execute("""
        CREATE INDEX strategy_consumers ON strategy_binding
        (tenant_id,project_id,bundle_key,agent_id,revision DESC)
    """)


def downgrade() -> None:
    """只撤销本次引入的订阅表及索引。

    已有公共包和私有策略不受影响。
    """
    op.drop_table("strategy_binding")
