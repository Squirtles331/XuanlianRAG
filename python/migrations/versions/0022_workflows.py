"""工作流定义、节点协议快照、不可变修订与幂等回执。

布局和语义使用独立 JSONB 字段，编译与运行状态不属于本迁移。
"""

from alembic import op

revision = "0022"
# 工作流仅依赖已接入的正式基线。知识库与记忆的工程前置独立恢复，
# 不应因工作流先行而在专库中提前创建其他业务表。
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """建表时把租户和项目纳入关联，拒绝跨项目绑定定义。

    节点启用状态由受审运行进程确定，不持久化为可由客户端修改的开关。
    """
    op.execute("""
        CREATE TABLE workflow_definition(
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            workflow_key varchar(64) NOT NULL, name varchar(128) NOT NULL,
            created_by uuid NOT NULL, trace_id uuid NOT NULL,
            row_version integer NOT NULL DEFAULT 1 CHECK (row_version>0),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(tenant_id,project_id,id), UNIQUE(tenant_id,workflow_key)
        )
    """)
    op.execute("""
        CREATE TABLE node_type_revision(
            tenant_id uuid NOT NULL, type_key varchar(64) NOT NULL, version varchar(16) NOT NULL,
            digest varchar(64) NOT NULL, spec jsonb NOT NULL, created_by uuid NOT NULL,
            trace_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(tenant_id,type_key,version)
        )
    """)
    op.execute("""
        CREATE TABLE workflow_revision(
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            workflow_id uuid NOT NULL, version integer NOT NULL CHECK (version>0),
            schema_version varchar(16) NOT NULL, semantic_version varchar(32) NOT NULL,
            semantic_json jsonb NOT NULL, layout_json jsonb NOT NULL,
            node_digests jsonb NOT NULL, semantic_digest varchar(64) NOT NULL,
            created_by uuid NOT NULL, trace_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(tenant_id,project_id,workflow_id,id),
            UNIQUE(tenant_id,project_id,workflow_id,version),
            FOREIGN KEY(tenant_id,project_id,workflow_id)
                REFERENCES workflow_definition(tenant_id,project_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE workflow_command(
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, actor_id uuid NOT NULL,
            operation varchar(64) NOT NULL, key_digest varchar(64) NOT NULL,
            request_digest varchar(64) NOT NULL, workflow_id uuid NOT NULL,
            response jsonb NOT NULL, trace_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(tenant_id,project_id,actor_id,operation,key_digest),
            FOREIGN KEY(tenant_id,project_id,workflow_id)
                REFERENCES workflow_definition(tenant_id,project_id,id)
        )
    """)


def downgrade() -> None:
    """按依赖逆序移除数据表。

    执行前需确认修订、审批及运行引用的保留要求。
    """
    op.execute("DROP TABLE workflow_command")
    op.execute("DROP TABLE workflow_revision")
    op.execute("DROP TABLE node_type_revision")
    op.execute("DROP TABLE workflow_definition")
