"""S02 治理/资源/发布权威表迁移（06 冻结基线）。

Revision ID: 0003
Revises: 0002

范围：governance（audit_event/revocation_event/resource_acl）、
resources（budget_ledger/usage_receipt）、releases（release_manifest/
active_binding）。审计 append-only（禁止 UPDATE/DELETE 由应用层约束 +
无更新路径），绑定 CAS（row_version 条件更新）。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_TYPE = sa.Uuid()


def _stamp() -> sa.Column:
    """生成 UTC 时间戳公共列。"""
    return sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    )


def upgrade() -> None:
    """创建治理/资源/发布表及唯一索引。"""
    op.create_table(
        "audit_event",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("actor_id", UUID_TYPE, nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("object_ref", sa.String(256), nullable=False),
        sa.Column("allowed", sa.Boolean, nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("details", sa.JSON, nullable=False),
        sa.Column("trace_id", UUID_TYPE, nullable=True),
        _stamp(),
    )
    op.create_index(
        "ix_audit_event_tenant_time",
        "audit_event",
        ["tenant_id", "created_at"],
    )
    op.create_table(
        "revocation_event",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("jti", sa.String(128), nullable=False),
        sa.Column("reason", sa.String(256), nullable=False),
        _stamp(),
    )
    op.create_index("ux_revocation_jti", "revocation_event", ["jti"], unique=True)
    op.create_table(
        "resource_acl",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("project_id", UUID_TYPE, nullable=True),
        sa.Column("resource_id", UUID_TYPE, nullable=False),
        sa.Column("subject_id", UUID_TYPE, nullable=True),
        sa.Column("role", sa.String(64), nullable=True),
        sa.Column("actions", sa.JSON, nullable=False),
        sa.Column("required_object_version", sa.String(64), nullable=True),
        sa.Column("policy_revision", sa.Integer, nullable=False),
        _stamp(),
    )
    op.create_table(
        "budget_ledger",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("root_run_id", UUID_TYPE, nullable=False),
        sa.Column("model_profile_id", UUID_TYPE, nullable=False),
        sa.Column("available_minor", sa.BigInteger, nullable=False),
        sa.Column("reserved_minor", sa.BigInteger, nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("row_version", sa.Integer, nullable=False),
        _stamp(),
    )
    op.create_index(
        "ux_budget_root",
        "budget_ledger",
        ["tenant_id", "root_run_id"],
        unique=True,
    )
    op.create_table(
        "usage_receipt",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("ledger_id", UUID_TYPE, nullable=False),
        sa.Column("actual_minor", sa.BigInteger, nullable=False),
        sa.Column("currency", sa.String(8), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        _stamp(),
    )
    op.create_index(
        "ux_usage_receipt_key",
        "usage_receipt",
        ["idempotency_key"],
        unique=True,
    )
    op.create_table(
        "release_manifest",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("resource_kind", sa.String(64), nullable=False),
        sa.Column("resource_key", sa.String(128), nullable=False),
        sa.Column("version", sa.String(64), nullable=False),
        sa.Column("content_digest", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("config", sa.JSON, nullable=False),
        sa.Column("dependencies", sa.JSON, nullable=False),
        sa.Column("approved_digest", sa.String(64), nullable=True),
        sa.Column("row_version", sa.Integer, nullable=False),
        _stamp(),
    )
    op.create_index(
        "ux_manifest_version",
        "release_manifest",
        ["tenant_id", "resource_kind", "resource_key", "version"],
        unique=True,
    )
    op.create_table(
        "active_binding",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("resource_kind", sa.String(64), nullable=False),
        sa.Column("resource_key", sa.String(128), nullable=False),
        sa.Column("manifest_id", UUID_TYPE, nullable=False),
        sa.Column("manifest_digest", sa.String(64), nullable=False),
        sa.Column("row_version", sa.Integer, nullable=False),
        _stamp(),
    )
    op.create_index(
        "ux_active_binding",
        "active_binding",
        ["tenant_id", "resource_kind", "resource_key"],
        unique=True,
    )


def downgrade() -> None:
    """按依赖逆序删除 S02 表。"""
    op.drop_table("active_binding")
    op.drop_table("release_manifest")
    op.drop_table("usage_receipt")
    op.drop_table("budget_ledger")
    op.drop_table("resource_acl")
    op.drop_table("revocation_event")
    op.drop_table("audit_event")
