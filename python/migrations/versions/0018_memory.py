"""为记忆候选与版本建立持久化约束。

本迁移只登记本模块拥有的数据，运行、凭据和审批仍由各自权威服务管理。
"""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """在同一事务建立业务表和约束。

    父记录先创建，版本与幂等命令通过键约束引用所属资源。
    """
    op.execute("""
        -- M18 主体和项目取自本次认证。摘要用于定位，读写还要核对全部范围列。
        CREATE TABLE memory_scope_binding (
            scope_hash varchar(64) PRIMARY KEY,
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            agent_id uuid NOT NULL,
            purpose varchar(64) NOT NULL,
            kind varchar(16) NOT NULL
                CHECK (kind IN ('session','preference','project','long_term')),
            session_id uuid,
            trace_id uuid NOT NULL,
            CHECK ((kind='session') = (session_id IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE TABLE memory_record (
            memory_id uuid PRIMARY KEY,
            scope_hash varchar(64) NOT NULL REFERENCES memory_scope_binding(scope_hash),
            field_id uuid NOT NULL,
            revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0),
            trace_id uuid NOT NULL,
            UNIQUE (scope_hash,field_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_memory_scope_page ON memory_record(scope_hash,memory_id)
    """)
    op.execute("""
        CREATE TABLE memory_candidate (
            candidate_id uuid PRIMARY KEY,
            memory_id uuid NOT NULL REFERENCES memory_record(memory_id),
            base_revision bigint NOT NULL CHECK (base_revision >= 0),
            binding jsonb NOT NULL,
            extracted_at timestamptz NOT NULL,
            valid_to timestamptz NOT NULL,
            trace_id uuid NOT NULL,
            decision varchar(16) CHECK (decision IN ('confirm','merge','reject','withdraw')),
            decision_id uuid UNIQUE,
            decided_at timestamptz,
            CHECK (valid_to > extracted_at),
            CHECK ((decision IS NULL) = (decision_id IS NULL)),
            CHECK ((decision IS NULL) = (decided_at IS NULL)),
            UNIQUE (memory_id,candidate_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_memory_open ON memory_candidate(memory_id,candidate_id)
            WHERE decision IS NULL
    """)
    op.execute("""
        -- 每次确认、更正、停用或删除都追加新版本。墓碑和停用版本没有可召回内容。
        CREATE TABLE memory_revision (
            memory_id uuid NOT NULL REFERENCES memory_record(memory_id),
            revision bigint NOT NULL CHECK (revision > 0),
            state varchar(16) NOT NULL CHECK (state IN ('active','disabled','deleted')),
            binding jsonb,
            valid_from timestamptz NOT NULL,
            valid_to timestamptz,
            decision_id uuid NOT NULL UNIQUE,
            candidate_id uuid,
            revision_hash varchar(64) NOT NULL,
            trace_id uuid NOT NULL,
            PRIMARY KEY (memory_id,revision),
            FOREIGN KEY (memory_id,candidate_id)
                REFERENCES memory_candidate(memory_id,candidate_id),
            CHECK ((state='active') = (binding IS NOT NULL)),
            CHECK ((state='active') = (valid_to IS NOT NULL)),
            CHECK (valid_to IS NULL OR valid_to > valid_from)
        )
    """)
    op.execute("""
        -- 当另一候选或已确认版本竞争同一语义键时保留双方，不能覆盖未决定的提取结果。
        CREATE TABLE memory_conflict (
            memory_id uuid NOT NULL REFERENCES memory_record(memory_id),
            candidate_id uuid PRIMARY KEY,
            competing_id uuid,
            competing_revision bigint,
            trace_id uuid NOT NULL,
            FOREIGN KEY (memory_id,candidate_id)
                REFERENCES memory_candidate(memory_id,candidate_id),
            FOREIGN KEY (memory_id,competing_id)
                REFERENCES memory_candidate(memory_id,candidate_id),
            FOREIGN KEY (memory_id,competing_revision)
                REFERENCES memory_revision(memory_id,revision),
            CHECK (competing_id IS NOT NULL OR competing_revision IS NOT NULL),
            CHECK (competing_id <> candidate_id)
        )
    """)
    op.execute("""
        CREATE TABLE memory_command (
            tenant_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            project_id uuid NOT NULL,
            key_hash varchar(64) NOT NULL,
            request_hash varchar(64) NOT NULL,
            command_id uuid NOT NULL UNIQUE,
            operation varchar(24) NOT NULL,
            result jsonb NOT NULL,
            trace_id uuid NOT NULL,
            PRIMARY KEY (tenant_id,owner_id,project_id,key_hash)
        )
    """)


def downgrade() -> None:
    """按外键依赖倒序撤销结构。

    降级会移除该能力的记录，仅可在已确认的数据处置范围内执行。
    """
    op.drop_table("memory_command")
    op.drop_table("memory_conflict")
    op.drop_table("memory_revision")
    op.drop_table("memory_candidate")
    op.drop_table("memory_record")
    op.drop_table("memory_scope_binding")
