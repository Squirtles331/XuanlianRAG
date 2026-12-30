"""审核记录绑定到不可变的材料版本。

只保存受控报告与签核凭证引用，签名及其有效性仍须向授权端核实。
"""

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """创建不可重复使用的报告与决定关联。

    拒绝或整改后重新审核，禁止直接改写已有决定。
    """
    op.execute("""
        CREATE TABLE review_report (
            id uuid PRIMARY KEY, material_id uuid NOT NULL, revision bigint NOT NULL,
            digest varchar(64) NOT NULL, body jsonb NOT NULL, trace_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            FOREIGN KEY(material_id,revision) REFERENCES material_revision(material_id,revision)
        )
    """)
    op.execute("""
        CREATE TABLE review_decision (
            report_id uuid PRIMARY KEY REFERENCES review_report(id),
            command_id uuid NOT NULL UNIQUE,
            proof_ref uuid NOT NULL UNIQUE, digest varchar(64) NOT NULL,
            reviewer uuid NOT NULL, trace_id uuid NOT NULL,
            action varchar(16) NOT NULL CHECK(action IN ('approve','reject','revise')),
            recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)


def downgrade() -> None:
    """仅在具备明确授权的隔离环境撤销审核结构。

    不清理外部原始签核。
    """
    op.drop_table("review_decision")
    op.drop_table("review_report")
