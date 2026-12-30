"""为工具登记与准入建立持久化约束。

本迁移只登记本模块拥有的数据，运行、凭据和审批仍由各自权威服务管理。
"""

from alembic import op

revision = "0019"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """在同一事务建立业务表和约束。

    父记录先创建，版本与幂等命令通过键约束引用所属资源。
    """
    op.execute("""
        CREATE TABLE tool_definition (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            tool_key varchar(128) NOT NULL,
            owner_id uuid NOT NULL,
            latest_revision integer NOT NULL DEFAULT 0 CHECK (latest_revision >= 0),
            row_version bigint NOT NULL DEFAULT 1 CHECK (row_version > 0),
            trace_id uuid NOT NULL,
            UNIQUE (tenant_id, tool_key),
            UNIQUE (tenant_id, project_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE tool_revision (
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            tool_id uuid NOT NULL,
            version integer NOT NULL CHECK (version > 0),
            spec jsonb NOT NULL CHECK (jsonb_typeof(spec) = 'object'),
            digest varchar(64) NOT NULL CHECK (length(digest)=64),
            connector_digest varchar(64) NOT NULL CHECK (length(connector_digest)=64),
            author_id uuid NOT NULL,
            trace_id uuid NOT NULL,
            manifest_id uuid,
            revoked boolean NOT NULL DEFAULT false,
            PRIMARY KEY (tenant_id, project_id, tool_id, version),
            FOREIGN KEY (tenant_id, project_id, tool_id)
                REFERENCES tool_definition (tenant_id, project_id, id),
            UNIQUE (tenant_id, manifest_id)
        )
    """)
    op.execute("""
        CREATE TABLE tool_command (
            tenant_id uuid NOT NULL,
            project_id uuid NOT NULL,
            actor_id uuid NOT NULL,
            operation varchar(64) NOT NULL,
            key_hash varchar(64) NOT NULL,
            request_hash varchar(64) NOT NULL,
            tool_id uuid NOT NULL,
            response jsonb NOT NULL CHECK (jsonb_typeof(response) = 'object'),
            trace_id uuid NOT NULL,
            PRIMARY KEY (tenant_id, project_id, actor_id, operation, key_hash),
            FOREIGN KEY (tenant_id, project_id, tool_id)
                REFERENCES tool_definition (tenant_id, project_id, id)
        )
    """)


def downgrade() -> None:
    """按外键依赖倒序撤销结构。

    降级会移除该能力的记录，仅可在已确认的数据处置范围内执行。
    """
    op.drop_table("tool_command")
    op.drop_table("tool_revision")
    op.drop_table("tool_definition")
