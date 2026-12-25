"""M02 被放弃尝试对账迁移：追加明细表与外键/唯一约束（仅 ADD）。

Revision ID: 0005
Revises: 0004

范围：F6-DS0026-01 的账本级 attempt 对账。usage_reconciliation 每次被放弃尝试
新增一行（status=abandoned，repair_key=attempt:<rid>:<ordinal>，由 0004 的
repair_key 唯一索引保证幂等），budget_attempt 通过 reconciliation_id 一一
关联并承载 ordinal/outcome/recorded_at。本迁移不 ALTER/DROP 0001–0004 的任何
对象，不写费用、不改预留状态；downgrade 只逆序删除 0005 新对象。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_TYPE = sa.Uuid()


def upgrade() -> None:
    """仅新增 budget_attempt 明细表及其查询索引。"""
    op.create_table(
        "budget_attempt",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("tenant_id", UUID_TYPE, nullable=False),
        sa.Column(
            "reservation_id",
            UUID_TYPE,
            sa.ForeignKey("budget_reservation.id"),
            nullable=False,
        ),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(64), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "reconciliation_id",
            UUID_TYPE,
            sa.ForeignKey("usage_reconciliation.id"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("ordinal >= 1", name="ck_budget_attempt_ordinal_positive"),
        sa.CheckConstraint("char_length(outcome) > 0", name="ck_budget_attempt_outcome_nonempty"),
        sa.UniqueConstraint(
            "reservation_id",
            "ordinal",
            name="ux_budget_attempt_reservation_ordinal",
        ),
        sa.UniqueConstraint("reconciliation_id", name="ux_budget_attempt_reconciliation"),
    )
    op.create_index(
        "ix_budget_attempt_tenant_reservation",
        "budget_attempt",
        ["tenant_id", "reservation_id"],
    )


def downgrade() -> None:
    """仅逆序删除 0005 的索引与明细表，不触碰 0001–0004 对象。"""
    op.drop_index("ix_budget_attempt_tenant_reservation", table_name="budget_attempt")
    op.drop_table("budget_attempt")
