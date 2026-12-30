"""M22 固定事实快照和依赖索引。

撤销的同一事务中标记失效，即使下游尚未处理事件也无法再交付原快照。
"""

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """建立不可变快照和逐事实依赖索引。

    同项目共享的下游成果号只作为失效定位，由 M25 决定正式复核状态。
    """
    op.execute("""
        CREATE TABLE fact_snapshot(
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, snapshot_id uuid NOT NULL,
            actor_id uuid NOT NULL, decision_id uuid NOT NULL, digest varchar(64) NOT NULL,
            request_hash varchar(64) NOT NULL, key_hash varchar(64) NOT NULL,
            trace_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            invalidated_at timestamptz, invalidation varchar(32),
            PRIMARY KEY(tenant_id,project_id,snapshot_id),
            UNIQUE(tenant_id,project_id,actor_id,key_hash),
            UNIQUE(tenant_id,project_id,decision_id)
        )
    """)
    op.execute("""
        CREATE TABLE snapshot_item(
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, snapshot_id uuid NOT NULL,
            fact_id uuid NOT NULL, revision bigint NOT NULL,
            PRIMARY KEY(tenant_id,project_id,snapshot_id,fact_id),
            FOREIGN KEY(tenant_id,project_id,snapshot_id)
              REFERENCES fact_snapshot(tenant_id,project_id,snapshot_id),
            FOREIGN KEY(tenant_id,project_id,fact_id,revision)
              REFERENCES fact_revision(tenant_id,project_id,fact_id,revision)
        )
    """)
    op.execute("""
        CREATE INDEX ix_snapshot_fact ON snapshot_item(tenant_id,project_id,fact_id,revision)
    """)
    op.execute("""
        CREATE FUNCTION m22_invalidate_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.revision<>NEW.revision OR EXISTS (
                SELECT 1 FROM fact_conflict WHERE tenant_id=NEW.tenant_id
                AND project_id=NEW.project_id AND fact_id=NEW.fact_id AND resolved_by IS NULL
            ) THEN
                UPDATE fact_snapshot s SET invalidated_at=clock_timestamp(),
                    invalidation='fact_changed'
                WHERE s.tenant_id=NEW.tenant_id AND s.project_id=NEW.project_id
                  AND s.invalidated_at IS NULL AND EXISTS (
                    SELECT 1 FROM snapshot_item i WHERE i.tenant_id=s.tenant_id
                    AND i.project_id=s.project_id AND i.snapshot_id=s.snapshot_id
                    AND i.fact_id=NEW.fact_id
                  );
            END IF;
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER m22_fact_changed AFTER UPDATE OF generation,revision ON fact_record
        FOR EACH ROW EXECUTE FUNCTION m22_invalidate_snapshot()
    """)


def downgrade() -> None:
    """按相反顺序移除本步的依赖约束和版本监听。

    不删除任何已登记的事实及其决定。
    """
    op.execute("DROP TRIGGER m22_fact_changed ON fact_record")
    op.execute("DROP FUNCTION m22_invalidate_snapshot()")
    op.drop_table("snapshot_item")
    op.drop_table("fact_snapshot")
