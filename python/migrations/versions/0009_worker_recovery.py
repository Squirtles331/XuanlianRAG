"""M09 过期扫描、步骤重试时间和权威回执完成时间。

保留未确认的时间为空，历史数据不能被补写为本次升级时间。
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """扩展尝试和回执的时间信息并增加恢复扫描所需索引。

    步骤按运行和状态筛选，回执按步骤检查，不遍历整个租户的历史记录。
    """
    op.add_column("step_attempt", sa.Column("retry_at", sa.DateTime(timezone=True)))
    op.add_column("execution_receipt", sa.Column("committed_at", sa.DateTime(timezone=True)))
    op.create_index("ix_step_ready", "step_run", ["tenant_id", "step_status", "run_id"])
    op.create_index("ix_receipt_step", "execution_receipt", ["tenant_id", "step_id"])


def downgrade() -> None:
    """回退本次扩展，禁止清除已有的重试和回执时间。

    只支持尚未写入新字段的降级，已有业务记录时保留原表待授权处理。
    """
    conn = op.get_bind()
    # 排除检查与移除字段期间有新记录写入。已有时间不允许静默丢失。
    conn.exec_driver_sql("LOCK TABLE step_attempt,execution_receipt IN ACCESS EXCLUSIVE MODE")
    if conn.exec_driver_sql(
        "SELECT 1 FROM step_attempt WHERE retry_at IS NOT NULL "
        "UNION ALL SELECT 1 FROM execution_receipt WHERE committed_at IS NOT NULL LIMIT 1"
    ).first():
        raise RuntimeError("已有恢复或提交时间，禁止降级")
    op.drop_index("ix_receipt_step", table_name="execution_receipt")
    op.drop_index("ix_step_ready", table_name="step_run")
    op.drop_column("execution_receipt", "committed_at")
    op.drop_column("step_attempt", "retry_at")
