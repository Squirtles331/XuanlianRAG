"""WP-018 发布增强迁移：ConfigRevision/schema、逐 Agent 灰度、运行固定。

Revision ID: 0006
Revises: 0005

范围（M04 拥有对象）：
- release_manifest 增补可空列（审批人/时间/有效期、schema 引用与已校验
  schema 摘要、能力集合、固定闭包及摘要），兼容 0003 既有列与原始插入路径；
- 新增 config_schema（按租户隔离的不可变 schema 定义，tenant+schema_id+version
  唯一）、config_revision（配置 revision 生命周期 + 审批/schema 绑定）、
  config_binding（租户级配置活跃 CAS 绑定）、agent_binding（逐 Agent 显式
  opt-in CAS 绑定）、release_rollout（逐 Agent 灰度：流量/观察期/基准/回滚
  条件/状态）、run_release_pin（在途运行固定 manifest 快照，不可漂移）。

约束：UUID 主键、tenant_id 非空、row_version CAS、UTC timestamptz；
downgrade 逆序删除 0006 新增对象并移除新增列（可逆回到 0005；新表数据随
回退丢弃属预期）。0003 时代旧 release_manifest 行的 content_digest 是旧
算法值，新校验会按摘要不一致 fail-closed 拒绝其解析（无生产写入方，未回填；
需新版本重新验证审批）。
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_TYPE = sa.Uuid()


def _created_at() -> sa.Column:
    """生成 UTC 创建时间列（NOT NULL + server_default now）。"""
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )


def _updated_at() -> sa.Column:
    """生成 UTC 更新时间列（NOT NULL + server_default now）。"""
    return sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )


def upgrade() -> None:
    """新增 WP-018 发布增强列与六张权威表（全部为 ADD，不删既有对象）。"""
    # 1. release_manifest 增补列：全部可空，旧行/NULL 按缺省语义解释。
    op.add_column("release_manifest", sa.Column("approved_by", UUID_TYPE, nullable=True))
    op.add_column(
        "release_manifest",
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "release_manifest",
        sa.Column("approval_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("release_manifest", sa.Column("schema_ref", sa.String(128), nullable=True))
    op.add_column("release_manifest", sa.Column("schema_digest", sa.String(64), nullable=True))
    op.add_column("release_manifest", sa.Column("capabilities", sa.JSON(), nullable=True))
    op.add_column(
        "release_manifest", sa.Column("required_capabilities", sa.JSON(), nullable=True)
    )
    op.add_column("release_manifest", sa.Column("pinned_closure", sa.JSON(), nullable=True))
    op.add_column(
        "release_manifest", sa.Column("closure_digest", sa.String(64), nullable=True)
    )

    # 2. config_schema：按租户隔离的不可变 schema 定义（tenant+schema_id+version 唯一）。
    op.create_table(
        "config_schema",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("schema_id", sa.String(128), nullable=False),
        sa.Column("version", sa.String(64), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("definition", sa.JSON(), nullable=False),
        _created_at(),
    )
    op.create_index(
        "ux_config_schema_tenant_version",
        "config_schema",
        ["tenant_id", "schema_id", "version"],
        unique=True,
    )

    # 3. config_revision：配置 revision 生命周期与 schema/审批绑定。
    op.create_table(
        "config_revision",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("config_key", sa.String(128), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("schema_id", sa.String(128), nullable=True),
        sa.Column("schema_version", sa.String(64), nullable=True),
        sa.Column("schema_digest", sa.String(64), nullable=True),
        sa.Column("approved_by", UUID_TYPE, nullable=True),
        sa.Column("approved_digest", sa.String(64), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approval_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("row_version", sa.Integer(), nullable=False),
        _created_at(),
        _updated_at(),
        sa.CheckConstraint("revision >= 1", name="ck_config_revision_revision_positive"),
        sa.CheckConstraint("row_version >= 1", name="ck_config_revision_row_version_positive"),
        sa.UniqueConstraint(
            "tenant_id", "config_key", "revision", name="ux_config_revision_key"
        ),
    )

    # 4. config_binding：租户×config_key 的活跃配置（CAS）。
    op.create_table(
        "config_binding",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("config_key", sa.String(128), nullable=False),
        sa.Column("revision_id", UUID_TYPE, nullable=False),
        sa.Column("revision_digest", sa.String(64), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        _created_at(),
        sa.CheckConstraint("row_version >= 1", name="ck_config_binding_row_version_positive"),
        sa.UniqueConstraint("tenant_id", "config_key", name="ux_config_binding"),
    )

    # 5. agent_binding：逐 Agent 显式 opt-in 的活跃版本（CAS）。
    op.create_table(
        "agent_binding",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("agent_key", sa.String(128), nullable=False),
        sa.Column("resource_kind", sa.String(64), nullable=False),
        sa.Column("resource_key", sa.String(128), nullable=False),
        sa.Column("manifest_id", UUID_TYPE, nullable=False),
        sa.Column("manifest_digest", sa.String(64), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        _created_at(),
        _updated_at(),
        sa.CheckConstraint("row_version >= 1", name="ck_agent_binding_row_version_positive"),
        sa.UniqueConstraint(
            "tenant_id",
            "agent_key",
            "resource_kind",
            "resource_key",
            name="ux_agent_binding",
        ),
    )

    # 6. release_rollout：逐 Agent 灰度（观察期/流量/基准/回滚条件）。
    op.create_table(
        "release_rollout",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("agent_key", sa.String(128), nullable=False),
        sa.Column("resource_kind", sa.String(64), nullable=False),
        sa.Column("resource_key", sa.String(128), nullable=False),
        sa.Column("manifest_id", UUID_TYPE, nullable=False),
        sa.Column("previous_manifest_id", UUID_TYPE, nullable=False),
        sa.Column("previous_binding_row_version", sa.Integer(), nullable=False),
        sa.Column("traffic_percent", sa.Integer(), nullable=False),
        sa.Column("baseline_ref", sa.String(256), nullable=False),
        sa.Column("observation_seconds", sa.Integer(), nullable=False),
        sa.Column("rollback_condition", sa.String(512), nullable=False),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observation_ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("rollback_blocked_reason", sa.String(256), nullable=True),
        _created_at(),
        _updated_at(),
        sa.CheckConstraint(
            "traffic_percent >= 1 AND traffic_percent <= 100",
            name="ck_release_rollout_traffic_percent_range",
        ),
        sa.CheckConstraint(
            "observation_seconds > 0", name="ck_release_rollout_observation_positive"
        ),
        sa.CheckConstraint("row_version >= 1", name="ck_release_rollout_row_version_positive"),
    )
    op.create_index(
        "ix_release_rollout_agent",
        "release_rollout",
        ["tenant_id", "agent_key", "resource_kind", "resource_key", "state"],
    )

    # 7. run_release_pin：在途运行固定的 manifest 快照（不可漂移、只插入）。
    op.create_table(
        "run_release_pin",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("run_id", UUID_TYPE, nullable=False),
        sa.Column("agent_key", sa.String(128), nullable=False),
        sa.Column("resource_kind", sa.String(64), nullable=False),
        sa.Column("resource_key", sa.String(128), nullable=False),
        sa.Column("manifest_id", UUID_TYPE, nullable=False),
        sa.Column("manifest_digest", sa.String(64), nullable=False),
        sa.Column("pinned_at", sa.DateTime(timezone=True), nullable=False),
        _created_at(),
        sa.UniqueConstraint(
            "tenant_id",
            "run_id",
            "resource_kind",
            "resource_key",
            name="ux_run_release_pin",
        ),
    )
    op.create_index(
        "ix_run_release_pin_manifest", "run_release_pin", ["tenant_id", "manifest_id"]
    )


def downgrade() -> None:
    """逆序移除 0006 新增对象与列（回到 0005 可再次 upgrade）。"""
    op.drop_index("ix_run_release_pin_manifest", table_name="run_release_pin")
    op.drop_table("run_release_pin")
    op.drop_index("ix_release_rollout_agent", table_name="release_rollout")
    op.drop_table("release_rollout")
    op.drop_table("agent_binding")
    op.drop_table("config_binding")
    op.drop_table("config_revision")
    op.drop_index("ux_config_schema_tenant_version", table_name="config_schema")
    op.drop_table("config_schema")
    op.drop_column("release_manifest", "closure_digest")
    op.drop_column("release_manifest", "pinned_closure")
    op.drop_column("release_manifest", "required_capabilities")
    op.drop_column("release_manifest", "capabilities")
    op.drop_column("release_manifest", "schema_digest")
    op.drop_column("release_manifest", "schema_ref")
    op.drop_column("release_manifest", "approval_expires_at")
    op.drop_column("release_manifest", "approved_at")
    op.drop_column("release_manifest", "approved_by")
