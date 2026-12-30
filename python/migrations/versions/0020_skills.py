"""为技能登记与修订建立持久化约束。

本迁移只登记本模块拥有的数据，运行、凭据和审批仍由各自权威服务管理。
"""

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """在同一事务建立业务表和约束。

    父记录先创建，版本与幂等命令通过键约束引用所属资源。
    """
    op.execute("""
        CREATE TABLE skill_definition (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            skill_key varchar(128) NOT NULL,
            name varchar(128) NOT NULL,
            visibility varchar(16) NOT NULL CHECK (visibility IN ('private','project')),
            row_version bigint NOT NULL DEFAULT 1 CHECK (row_version > 0),
            latest_revision bigint NOT NULL DEFAULT 0 CHECK (latest_revision >= 0),
            trace_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, skill_key),
            UNIQUE (tenant_id, project_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE skill_revision (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            skill_id uuid NOT NULL,
            version bigint NOT NULL CHECK (version > 0),
            definition jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object'),
            digest varchar(64) NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
            manifest_id uuid,
            disabled boolean NOT NULL DEFAULT false,
            created_by uuid NOT NULL,
            trace_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (tenant_id, project_id, skill_id)
                REFERENCES skill_definition (tenant_id, project_id, id),
            UNIQUE (tenant_id, skill_id, version),
            UNIQUE (tenant_id, manifest_id),
            CHECK (NOT disabled OR manifest_id IS NOT NULL)
        )
    """)
    op.execute("""
        CREATE TABLE skill_command (
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            actor_id uuid NOT NULL,
            operation varchar(64) NOT NULL,
            key_hash varchar(64) NOT NULL,
            request_hash varchar(64) NOT NULL,
            skill_id uuid NOT NULL,
            response jsonb NOT NULL CHECK (jsonb_typeof(response) = 'object'),
            trace_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (tenant_id, project_id, skill_id)
                REFERENCES skill_definition (tenant_id, project_id, id),
            PRIMARY KEY (tenant_id, project_id, actor_id, operation, key_hash)
        )
    """)


def downgrade() -> None:
    """按外键依赖倒序撤销结构。

    降级会移除该能力的记录，仅可在已确认的数据处置范围内执行。
    """
    op.drop_table("skill_command")
    op.drop_table("skill_revision")
    op.drop_table("skill_definition")
