"""成果文件的权威登记及正式发布记录。

文件正文位于不可变对象存储，主库只记录经回读核对的摘要和版本。
"""

from alembic import op

revision = "0039"
# 成果既消费协同图，也消费材料及审核数据。将两条候选链汇入同一版本，
# 明确由 Alembic 计算已有依赖，避免第二条路线重跑第一条的建表语句。
down_revision = ("0035", "0036")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """以受信请求号约束重复登记。

    已撤销的发布继续占用该请求号，不能因重试复活。
    """
    op.execute("""
        CREATE TABLE artifact(
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            actor uuid NOT NULL, trace_id uuid NOT NULL,
            material_id uuid NOT NULL, revision integer NOT NULL,
            request_hash varchar(64) NOT NULL, file_ref uuid NOT NULL UNIQUE,
            content_hash varchar(64) NOT NULL, size bigint NOT NULL CHECK(size>0),
            format varchar(8) NOT NULL CHECK(format IN ('md','docx')),
            mime varchar(128) NOT NULL, formal boolean NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            FOREIGN KEY(material_id,revision) REFERENCES material_revision(material_id,revision)
        )
    """)
    op.execute("""
        CREATE TABLE artifact_publication(
            id uuid PRIMARY KEY REFERENCES artifact(id),
            draft_id uuid NOT NULL REFERENCES artifact(id),
            report_id uuid NOT NULL REFERENCES review_decision(report_id),
            format varchar(8) NOT NULL CHECK(format IN ('md','docx')),
            UNIQUE(report_id,format),
            proof_ref uuid NOT NULL, proof_hash varchar(64) NOT NULL,
            decision_hash varchar(64) NOT NULL,
            published_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            revoked_at timestamptz, revoked_by uuid, revoke_trace uuid, revoke_command uuid UNIQUE,
            CHECK((revoked_at IS NULL) = (revoke_command IS NULL))
        )
    """)


def downgrade() -> None:
    """仅供经授权的隔离库回退。

    不删除任何外部文件。
    """
    op.drop_table("artifact_publication")
    op.drop_table("artifact")
