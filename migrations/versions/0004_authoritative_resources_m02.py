"""M02 权威资源表迁移：逐预留/配额/价格版本/逐预留对账（06 冻结基线）。

Revision ID: 0004
Revises: 0003

范围（06 resources M02 权威实体）：budget_reservation（逐预留）、quota_policy
（含 revision，immutable + active binding CAS）、price_revision（价格版本不可变）、
usage_reconciliation（逐预留对账）。仅 ADD 表/索引，禁止 ALTER/DROP 既有表；
单 head，down_revision="0003"，upgrade/downgrade 成对。

一致性口径（06）：主键 UUID、UTC timestamptz、金额 Decimal/minor（BIGINT）、
币种字段、tenant_id 非空、revision 不可变、row_version CAS、逐预留对账唯一键。
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_TYPE = sa.Uuid()


def _stamp(name: str = "created_at") -> sa.Column:
    """生成 UTC 时间戳公共列（NOT NULL + server_default now）。"""
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade() -> None:
    """创建 resources M02 四张权威表及唯一/查询索引。"""
    # 1. budget_reservation（逐预留权威）：预留/结算/释放/未知状态与金额落库。
    op.create_table(
        "budget_reservation",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("ledger_id", UUID_TYPE, sa.ForeignKey("budget_ledger.id"), nullable=False),
        sa.Column("root_run_id", UUID_TYPE, nullable=False),
        sa.Column(
            "parent_reservation_id",
            UUID_TYPE,
            sa.ForeignKey("budget_reservation.id"),
            nullable=True,
        ),
        sa.Column("model_profile_id", UUID_TYPE, nullable=False),
        sa.Column("reserved_minor", sa.BigInteger, nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("worst_case_tokens", sa.BigInteger, nullable=False),
        sa.Column("call_count", sa.Integer, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("price_revision", sa.Integer, nullable=False),
        sa.Column("level", sa.String(16), nullable=False),
        sa.Column("trace_id", UUID_TYPE, nullable=True),
        sa.Column("row_version", sa.Integer, nullable=False),
        _stamp(),
    )
    op.create_index(
        "ix_budget_reservation_tenant_root",
        "budget_reservation",
        ["tenant_id", "root_run_id"],
    )
    op.create_index(
        "ix_budget_reservation_parent",
        "budget_reservation",
        ["parent_reservation_id"],
    )

    # 2. quota_policy（含 revision，immutable + active binding CAS）。
    op.create_table(
        "quota_policy",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("level", sa.String(16), nullable=False),
        sa.Column("project_id", UUID_TYPE, nullable=True),
        sa.Column("agent_id", UUID_TYPE, nullable=True),
        sa.Column("root_run_id", UUID_TYPE, nullable=True),
        sa.Column("model_profile_id", UUID_TYPE, nullable=True),
        sa.Column("node_id", sa.String(128), nullable=True),
        sa.Column("max_root_budget_minor", sa.BigInteger, nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("max_calls_per_minute", sa.Integer, nullable=False),
        sa.Column("max_concurrency", sa.Integer, nullable=False),
        sa.Column("price_revision", sa.Integer, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("row_version", sa.Integer, nullable=False),
        _stamp(),
    )
    # 分层策略唯一语义（06：不用 null 自动当公共）：因 scope 维度 nullable +
    # PG NULLS DISTINCT，单条复合唯一索引对任意两行不冲突，故拆为「1 条非唯一
    # 复合查询索引 + 6 条按 level 的部分唯一索引」，同 scope + 同 revision 才唯一。
    op.create_index(
        "ix_quota_policy_scope",
        "quota_policy",
        [
            "tenant_id",
            "level",
            "project_id",
            "agent_id",
            "root_run_id",
            "model_profile_id",
            "node_id",
            "revision",
        ],
    )
    op.create_index(
        "ux_quota_policy_tenant",
        "quota_policy",
        ["tenant_id", "revision"],
        unique=True,
        postgresql_where=sa.text("level = 'tenant'"),
    )
    op.create_index(
        "ux_quota_policy_project",
        "quota_policy",
        ["tenant_id", "project_id", "revision"],
        unique=True,
        postgresql_where=sa.text("level = 'project' AND project_id IS NOT NULL"),
    )
    op.create_index(
        "ux_quota_policy_agent",
        "quota_policy",
        ["tenant_id", "agent_id", "revision"],
        unique=True,
        postgresql_where=sa.text("level = 'agent' AND agent_id IS NOT NULL"),
    )
    op.create_index(
        "ux_quota_policy_root_task",
        "quota_policy",
        ["tenant_id", "root_run_id", "revision"],
        unique=True,
        postgresql_where=sa.text("level = 'root_task' AND root_run_id IS NOT NULL"),
    )
    op.create_index(
        "ux_quota_policy_node",
        "quota_policy",
        ["tenant_id", "node_id", "revision"],
        unique=True,
        postgresql_where=sa.text("level = 'node' AND node_id IS NOT NULL"),
    )
    op.create_index(
        "ux_quota_policy_model",
        "quota_policy",
        ["tenant_id", "model_profile_id", "revision"],
        unique=True,
        postgresql_where=sa.text("level = 'model' AND model_profile_id IS NOT NULL"),
    )

    # 3. price_revision（价格版本不可变）。
    op.create_table(
        "price_revision",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("model_profile_id", UUID_TYPE, nullable=False),
        sa.Column("provider", sa.String(64), nullable=True),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("input_per_1k_minor", sa.BigInteger, nullable=False),
        sa.Column("output_per_1k_minor", sa.BigInteger, nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        _stamp(),
    )
    op.create_index(
        "ux_price_revision",
        "price_revision",
        ["model_profile_id", "revision"],
        unique=True,
    )

    # 4. usage_reconciliation（逐预留对账）。
    op.create_table(
        "usage_reconciliation",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column(
            "reservation_id",
            UUID_TYPE,
            sa.ForeignKey("budget_reservation.id"),
            nullable=False,
        ),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("repair_key", sa.String(128), nullable=False),
        sa.Column("source_cursor", sa.String(256), nullable=True),
        sa.Column("row_version", sa.Integer, nullable=False),
        _stamp(),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ux_usage_reconciliation_key",
        "usage_reconciliation",
        ["repair_key"],
        unique=True,
    )


def downgrade() -> None:
    """按依赖逆序删除四张权威表及索引（upgrade/downgrade 成对）。"""
    op.drop_table("usage_reconciliation")
    op.drop_table("price_revision")
    # quota_policy 新增索引逆序移除（部分唯一 + 复合查询）。
    op.drop_index("ux_quota_policy_model", table_name="quota_policy")
    op.drop_index("ux_quota_policy_node", table_name="quota_policy")
    op.drop_index("ux_quota_policy_root_task", table_name="quota_policy")
    op.drop_index("ux_quota_policy_agent", table_name="quota_policy")
    op.drop_index("ux_quota_policy_project", table_name="quota_policy")
    op.drop_index("ux_quota_policy_tenant", table_name="quota_policy")
    op.drop_index("ix_quota_policy_scope", table_name="quota_policy")
    op.drop_table("quota_policy")
    op.drop_table("budget_reservation")
