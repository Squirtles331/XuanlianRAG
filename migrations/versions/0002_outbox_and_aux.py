"""运行时辅助表迁移：变量/事件/人审/回执/Outbox 投递。

Revision ID: 0002
Revises: 0001

范围约束：与 0001 同口径，仅包含 S01 底座真实使用的表；事件 seq 与
投递幂等键的唯一索引为 06 冻结一致性语义的物理保障。
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_TYPE = sa.Uuid()
BIG_PK = sa.BigInteger().with_variant(sa.Integer, "sqlite")


def _stamp(name: str = "created_at") -> sa.Column:
    """生成 UTC 时间戳公共列。"""
    return sa.Column(name, sa.DateTime(timezone=True),
                     server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    """创建变量/事件/人审/回执/Outbox 表及唯一索引。"""
    op.create_table(
        "runtime_variable",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("run_id", UUID_TYPE, sa.ForeignKey("task_run.id"), nullable=False),
        sa.Column("scope_node", sa.String(128), nullable=False),
        sa.Column("variable_key", sa.String(128), nullable=False),
        sa.Column("value_ref", sa.Text, nullable=False),
        sa.Column("value_schema", sa.String(128), nullable=False),
        sa.Column("variable_revision", sa.Integer, nullable=False),
    )
    op.create_index("uq_variable", "runtime_variable",
                    ["run_id", "scope_node", "variable_key"], unique=True)

    op.create_table(
        "task_event",
        sa.Column("id", BIG_PK, primary_key=True, autoincrement=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("root_run_id", UUID_TYPE, nullable=False),
        sa.Column("seq", sa.BigInteger, nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("event_version", sa.String(16), nullable=False),
        sa.Column("run_id", UUID_TYPE, nullable=False),
        sa.Column("trace_id", sa.String(64), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("sanitized_data", sa.Text, nullable=False),
    )
    op.create_index("uq_event_seq", "task_event", ["root_run_id", "seq"], unique=True)
    op.create_index("ix_event_cursor", "task_event", ["root_run_id", "id"])

    op.create_table(
        "human_action_request",
        sa.Column("id", UUID_TYPE, primary_key=True),
        _stamp(), _stamp("updated_at"),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("run_id", UUID_TYPE, sa.ForeignKey("task_run.id"), nullable=False),
        sa.Column("subject_ref", sa.Text, nullable=False),
        sa.Column("subject_version", sa.Integer, nullable=False),
        sa.Column("subject_digest", sa.String(64), nullable=False),
        sa.Column("required_role", sa.String(64), nullable=False),
        sa.Column("nonce_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("decision", sa.String(32), nullable=True),
        sa.Column("actor", UUID_TYPE, nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "execution_receipt",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("effect_key", sa.String(256), nullable=False),
        sa.Column("step_id", UUID_TYPE, sa.ForeignKey("step_run.id"), nullable=False),
        sa.Column("effect_slot", sa.String(64), nullable=False),
        sa.Column("canonical_args_hash", sa.String(64), nullable=False),
        sa.Column("intent_ref", sa.Text, nullable=True),
        sa.Column("response_ref", sa.Text, nullable=True),
        sa.Column("external_idempotency_key", sa.String(128), nullable=True),
        sa.Column("effect_status", sa.String(32), nullable=False),
    )
    op.create_index("uq_effect_key", "execution_receipt",
                    ["tenant_id", "effect_key"], unique=True)

    op.create_table(
        "outbox_event",
        sa.Column("id", BIG_PK, primary_key=True, autoincrement=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("event_id", sa.String(128), nullable=False),
        sa.Column("aggregate_type", sa.String(64), nullable=False),
        sa.Column("aggregate_id", UUID_TYPE, nullable=False),
        sa.Column("aggregate_version", sa.BigInteger, nullable=False),
        sa.Column("operation", sa.String(64), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
    )
    op.create_index("uq_outbox_event", "outbox_event", ["event_id"], unique=True)

    op.create_table(
        "outbox_delivery",
        sa.Column("id", BIG_PK, primary_key=True, autoincrement=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("event_id", sa.String(128),
                  sa.ForeignKey("outbox_event.event_id"), nullable=False),
        sa.Column("target", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempt_count", sa.Integer, nullable=False),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_owner", sa.String(128), nullable=True),
        sa.Column("lease_expires", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fence", sa.BigInteger, nullable=False),
        sa.Column("last_error", sa.String(256), nullable=True),
    )
    op.create_index("uq_delivery", "outbox_delivery", ["event_id", "target"], unique=True)
    op.create_index("ix_delivery_pending", "outbox_delivery", ["status", "next_retry_at"])

    op.create_table(
        "inbox_receipt",
        sa.Column("id", BIG_PK, primary_key=True, autoincrement=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("target", sa.String(64), nullable=False),
        sa.Column("event_id", sa.String(128), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
    )
    op.create_index("uq_inbox", "inbox_receipt",
                    ["tenant_id", "target", "event_id"], unique=True)


def downgrade() -> None:
    """回滚辅助表（逆序删表，保持迁移可逆）。"""
    op.drop_table("inbox_receipt")
    op.drop_table("outbox_delivery")
    op.drop_table("outbox_event")
    op.drop_table("execution_receipt")
    op.drop_table("human_action_request")
    op.drop_table("task_event")
    op.drop_table("runtime_variable")
