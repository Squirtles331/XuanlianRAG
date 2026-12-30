"""M21 资产定义、固定修订和显式依赖。

目录保存受控内容指针和摘要。审核状态实时回读 M04，运行结果归 M09。
"""

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """绑定所有资产到租户和所属安全域。

    同一租户在不同工厂作用域可登记同名术语，依赖和引用不能跨租户。
    """
    op.execute("""
        CREATE TABLE asset(
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            kind varchar(3) NOT NULL CHECK(kind ~ '^I(0[1-9]|1[0-2])$'),
            asset_key varchar(128) NOT NULL, scope_kind varchar(16) NOT NULL,
            scope_id uuid NOT NULL, owner_id uuid NOT NULL, trace_id uuid NOT NULL,
            row_version bigint NOT NULL DEFAULT 1 CHECK(row_version>0),
            UNIQUE(tenant_id,id),
            UNIQUE(tenant_id,scope_kind,scope_id,kind,asset_key)
        )
    """)
    op.execute("""
        CREATE TABLE asset_revision(
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, asset_id uuid NOT NULL,
            version bigint NOT NULL CHECK(version>0),
            body jsonb NOT NULL, digest varchar(64) NOT NULL, manifest_id uuid,
            author_id uuid NOT NULL, trace_id uuid NOT NULL,
            UNIQUE(tenant_id,id), UNIQUE(tenant_id,asset_id,version),
            UNIQUE(tenant_id,manifest_id),
            FOREIGN KEY(tenant_id,asset_id) REFERENCES asset(tenant_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE asset_dependency(
            tenant_id uuid NOT NULL, revision_id uuid NOT NULL, depends_on uuid NOT NULL,
            PRIMARY KEY(tenant_id,revision_id,depends_on),
            CHECK(revision_id<>depends_on),
            FOREIGN KEY(tenant_id,revision_id) REFERENCES asset_revision(tenant_id,id),
            FOREIGN KEY(tenant_id,depends_on) REFERENCES asset_revision(tenant_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE asset_bundle(
            id uuid PRIMARY KEY,tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            bundle_key varchar(128) NOT NULL, version bigint NOT NULL CHECK(version>0),
            body jsonb NOT NULL, digest varchar(64) NOT NULL, manifest_id uuid NOT NULL,
            author_id uuid NOT NULL,trace_id uuid NOT NULL,
            UNIQUE(tenant_id,id),UNIQUE(tenant_id,manifest_id),
            UNIQUE(tenant_id,bundle_key,version)
        )
    """)
    op.execute("""
        CREATE TABLE asset_command(
            tenant_id uuid NOT NULL,project_id uuid NOT NULL,actor_id uuid NOT NULL,
            operation varchar(64) NOT NULL,key_hash varchar(64) NOT NULL,
            request_hash varchar(64) NOT NULL, response jsonb NOT NULL, trace_id uuid NOT NULL,
            PRIMARY KEY(tenant_id,project_id,actor_id,operation,key_hash)
        )
    """)


def downgrade() -> None:
    """仅在批准范围内按逆依赖顺序撤销结构。

    不删除独立来源、审批和运行记录。
    """
    for name in ("asset_command", "asset_bundle", "asset_dependency", "asset_revision", "asset"):
        op.drop_table(name)
