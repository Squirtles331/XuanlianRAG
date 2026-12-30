"""M05 智能体定义、不可变修订、发布关联、用途范围和幂等回执。

0007 继承 0006。只登记 M04 清单与智能体修订的关系，发布状态由 M04 管理。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _uuid(name: str) -> sa.Column:
    """为每张表独立构造非空 UUID 列。

    标识由应用分配，数据库不会在重试时生成另一个标识。
    """
    return sa.Column(name, sa.Uuid(), nullable=False)


def _timestamp(name: str = "created_at") -> sa.Column:
    """使用数据库事务时间记录创建或初次更新时间。

    更新时由执行版本比较的同一条语句维护更新时间。
    """
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    """添加五张登记表和同租户复合引用约束。

    发布标识直接复用 M04 的清单主键，历史绑定不复制当前审批或授权状态。
    """
    op.create_table(
        "agent_definition",
        _uuid("id"),
        _uuid("tenant_id"),
        _uuid("project_id"),
        sa.Column("agent_key", sa.String(128), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        _uuid("owner_id"),
        sa.Column("status", sa.String(16), server_default="active", nullable=False),
        sa.Column("row_version", sa.BigInteger(), server_default="1", nullable=False),
        _timestamp(),
        _timestamp("updated_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "agent_key", name="uq_agent_definition_key"),
        sa.UniqueConstraint("tenant_id", "project_id", "name", name="uq_agent_definition_name"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_agent_definition_tenant_id"),
        sa.CheckConstraint("status IN ('active', 'retired')", name="ck_agent_definition_status"),
        sa.CheckConstraint("row_version >= 1", name="ck_agent_definition_row_version"),
    )
    op.create_index(
        "ix_agent_definition_project", "agent_definition", ["tenant_id", "project_id", "id"]
    )
    op.create_table(
        "agent_revision",
        _uuid("id"),
        _uuid("tenant_id"),
        _uuid("agent_id"),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("definition", JSONB(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        _uuid("created_by"),
        _timestamp(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "agent_id", "version", name="uq_agent_revision_version"),
        sa.UniqueConstraint("tenant_id", "agent_id", "id", name="uq_agent_revision_identity"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "agent_id"],
            ["agent_definition.tenant_id", "agent_definition.id"],
            name="fk_agent_revision_definition",
        ),
        sa.CheckConstraint("version >= 1", name="ck_agent_revision_version"),
    )
    # 旧发布与历史回执都依赖原修订。只允许追加新版本，直接更新或删除
    # 即使尚无发布引用也要拒绝，注销则只修改 agent_definition 的状态。
    op.execute("""
        CREATE FUNCTION reject_agent_revision_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'agent_revision is immutable'
                USING ERRCODE = '23514', CONSTRAINT = 'ck_agent_revision_immutable';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER agent_revision_immutable
        BEFORE UPDATE OR DELETE ON agent_revision
        FOR EACH ROW EXECUTE FUNCTION reject_agent_revision_change()
    """)

    # 原清单仅以 id 为主键。复合引用要求目标有相同列的唯一键，
    # 以免写入已知的其他租户清单标识时绕过所属租户检查。
    op.create_index("uq_manifest_tenant_id", "release_manifest", ["tenant_id", "id"], unique=True)
    op.create_table(
        "agent_release",
        _uuid("id"),
        _uuid("tenant_id"),
        _uuid("agent_id"),
        _uuid("revision_id"),
        _uuid("created_by"),
        _timestamp(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "agent_id", "id", name="uq_agent_release_identity"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "id"],
            ["release_manifest.tenant_id", "release_manifest.id"],
            name="fk_agent_release_manifest",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "agent_id", "revision_id"],
            ["agent_revision.tenant_id", "agent_revision.agent_id", "agent_revision.id"],
            name="fk_agent_release_revision",
        ),
    )
    op.create_table(
        "agent_scope_binding",
        _uuid("tenant_id"),
        _uuid("project_id"),
        _uuid("agent_id"),
        _uuid("release_id"),
        sa.Column("purpose", sa.String(64), nullable=False),
        _timestamp(),
        sa.PrimaryKeyConstraint("tenant_id", "agent_id", "release_id", "project_id", "purpose"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "agent_id", "release_id"],
            ["agent_release.tenant_id", "agent_release.agent_id", "agent_release.id"],
            name="fk_agent_scope_release",
        ),
    )
    op.create_table(
        "agent_command",
        _uuid("tenant_id"),
        _uuid("actor_id"),
        _uuid("project_id"),
        sa.Column("operation", sa.String(64), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        _uuid("agent_id"),
        sa.Column("response", JSONB(), nullable=False),
        _timestamp(),
        sa.PrimaryKeyConstraint("tenant_id", "actor_id", "project_id", "operation", "key_hash"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "agent_id"],
            ["agent_definition.tenant_id", "agent_definition.id"],
            name="fk_agent_command_definition",
        ),
    )


def downgrade() -> None:
    """按引用逆序回退到 0006，保留原有 M04 清单和绑定记录。

    此回退会删除 M05 登记数据，只在隔离测试库演练，生产使用需单独审批。
    """
    op.drop_table("agent_command")
    op.drop_table("agent_scope_binding")
    op.drop_table("agent_release")
    op.drop_index("uq_manifest_tenant_id", table_name="release_manifest")
    op.drop_table("agent_revision")
    op.execute("DROP FUNCTION reject_agent_revision_change()")
    op.drop_table("agent_definition")
