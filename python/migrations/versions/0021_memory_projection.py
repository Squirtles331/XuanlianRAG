"""M18 私有记忆投影和双向可恢复对账。

目标可重建，单独保存范围键以便检查主库恢复后多出的孤儿。不得用目标表授予访问权。
"""

from alembic import op

revision = "0021"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """添加版本化派生投影、扫描水位和修复回执。

    只保留受控对象的版本摘要及可选向量，不向投影复制记忆原文。
    """
    op.execute("""
        CREATE TABLE memory_projection (
            scope_hash varchar(64) NOT NULL REFERENCES memory_scope_binding(scope_hash),
            memory_id uuid NOT NULL,
            revision bigint NOT NULL CHECK (revision>0),
            revision_hash varchar(64) NOT NULL,
            state varchar(16) NOT NULL CHECK (state IN ('active','disabled','deleted','expired')),
            space_id uuid,
            vector double precision[],
            vector_hash varchar(64),
            orphaned_at timestamptz,
            trace_id uuid NOT NULL,
            PRIMARY KEY (scope_hash,memory_id),
            CHECK ((space_id IS NULL)=(vector IS NULL)),
            CHECK ((space_id IS NULL)=(vector_hash IS NULL)),
            CHECK (vector IS NULL OR (state='active' AND cardinality(vector) BETWEEN 1 AND 65536))
        )
    """)
    op.execute("""
        CREATE TABLE memory_reconciliation (
            scan_id uuid PRIMARY KEY,
            scope_hash varchar(64) NOT NULL REFERENCES memory_scope_binding(scope_hash),
            profile_hash varchar(64) NOT NULL,
            source_high uuid,
            target_high uuid,
            phase varchar(12) NOT NULL CHECK (phase IN ('source','target','done')),
            cursor_id uuid,
            counts jsonb NOT NULL,
            trace_id uuid NOT NULL,
            started_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)
    op.execute("""
        CREATE TABLE memory_projection_repair (
            scan_id uuid NOT NULL REFERENCES memory_reconciliation(scan_id),
            memory_id uuid NOT NULL,
            revision bigint NOT NULL CHECK (revision>0),
            cause varchar(16) NOT NULL,
            trace_id uuid NOT NULL,
            PRIMARY KEY(scan_id,memory_id,revision,cause)
        )
    """)


def downgrade() -> None:
    """按引用顺序移除本步派生数据。

    不修改主记录、撤销墓碑、原始事件和访问授权。
    """
    op.drop_table("memory_projection_repair")
    op.drop_table("memory_reconciliation")
    op.drop_table("memory_projection")
