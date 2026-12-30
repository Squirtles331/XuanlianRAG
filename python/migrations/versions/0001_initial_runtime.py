"""初始运行时迁移：S01 已实现域的权威表。

Revision ID: 0001
Revises: 无（初始迁移）

范围约束：仅包含 S01 底座真实使用的运行时/投递表（specs/contracts/08
"不提前建立假业务表"）；表结构随模块开发逐包扩展并保持迁移可逆。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_TYPE = sa.Uuid()


def _stamp(name: str = "created_at") -> sa.Column:
    """生成 UTC 时间戳公共列。"""
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    """创建运行时权威表及索引（与 ORM 模型同源）。"""
    op.create_table(
        "task",
        sa.Column("id", UUID_TYPE, primary_key=True),
        _stamp(),
        _stamp("updated_at"),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("owner", UUID_TYPE, nullable=False),
        sa.Column("request_type", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
    )
    op.create_index(
        "uq_task_idem",
        "task",
        ["tenant_id", "owner", "request_type", "idempotency_key"],
        unique=True,
    )
    op.create_index("ix_task_status", "task", ["status"])

    op.create_table(
        "task_run",
        sa.Column("id", UUID_TYPE, primary_key=True),
        _stamp(),
        _stamp("updated_at"),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("task_id", UUID_TYPE, sa.ForeignKey("task.id"), nullable=False),
        sa.Column("root_run_id", UUID_TYPE, nullable=False),
        sa.Column("parent_run_id", UUID_TYPE, nullable=True),
        sa.Column("run_kind", sa.String(32), nullable=False),
        sa.Column("release_id", UUID_TYPE, nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("terminal_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_run_root_status", "task_run", ["root_run_id", "status"])
    op.create_index("ix_run_updated", "task_run", ["updated_at"])

    op.create_table(
        "step_run",
        sa.Column("id", UUID_TYPE, primary_key=True),
        _stamp(),
        _stamp("updated_at"),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("run_id", UUID_TYPE, sa.ForeignKey("task_run.id"), nullable=False),
        sa.Column("logical_node_id", sa.String(128), nullable=False),
        sa.Column("occurrence", sa.Integer, nullable=False),
        sa.Column("step_status", sa.String(32), nullable=False),
        sa.Column("input_ref", sa.Text, nullable=True),
        sa.Column("input_digest", sa.String(64), nullable=True),
        sa.Column("output_ref", sa.Text, nullable=True),
        sa.Column("effect_policy", sa.String(32), nullable=False),
    )
    op.create_index(
        "uq_step_node", "step_run", ["run_id", "logical_node_id", "occurrence"], unique=True
    )

    op.create_table(
        "step_attempt",
        sa.Column("id", UUID_TYPE, primary_key=True),
        _stamp(),
        _stamp("updated_at"),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column("step_id", UUID_TYPE, sa.ForeignKey("step_run.id"), nullable=False),
        sa.Column("attempt_no", sa.Integer, nullable=False),
        sa.Column("lease_owner", sa.String(128), nullable=True),
        sa.Column("lease_expires", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fence", sa.BigInteger, nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
    )
    op.create_index("uq_attempt_no", "step_attempt", ["step_id", "attempt_no"], unique=True)
    op.create_index("ix_attempt_expired", "step_attempt", ["status", "lease_expires"])


def downgrade() -> None:
    """回滚初始迁移（逆序删表）。"""
    op.drop_table("step_attempt")
    op.drop_table("step_run")
    op.drop_table("task_run")
    op.drop_table("task")
