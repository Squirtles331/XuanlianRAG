"""登记清洗修订和单独的人工异常处理记录。

父修订、权限域和摘要共同组成来源约束。重试不能覆盖原值或事后改写审核结果。
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """增加清洗结果和处置表，保留所有历史解析记录。

    由解析器版本与规则版本共同决定幂等粒度，事件和修订在同一事务提交。
    """
    op.create_unique_constraint(
        "uq_clean_source",
        "parse_revision",
        ["tenant_id", "project_id", "document_id", "version_id", "id", "result_digest"],
    )
    op.execute("""
        CREATE TABLE clean_revision (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            document_id uuid NOT NULL, version_id uuid NOT NULL, parse_id uuid NOT NULL,
            parse_digest varchar(64) NOT NULL,
            rule_version varchar(64) NOT NULL,
            schema_version integer NOT NULL CHECK(schema_version=1),
            actor_id uuid NOT NULL, trace_id uuid NOT NULL,
            result_digest varchar(64) NOT NULL CHECK(result_digest ~ '^[0-9a-f]{64}$'),
            clean_ir jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_clean_origin UNIQUE(tenant_id,project_id,parse_id,rule_version),
            UNIQUE(tenant_id,project_id,id),
            FOREIGN KEY(tenant_id,project_id,document_id,version_id,parse_id,parse_digest)
                REFERENCES parse_revision(
                    tenant_id,project_id,document_id,version_id,id,result_digest),
            CHECK ((jsonb_typeof(clean_ir)='object'
                AND jsonb_typeof(clean_ir->'blocks')='array'
                AND jsonb_array_length(clean_ir->'blocks') BETWEEN 1 AND 10000
                AND jsonb_typeof(clean_ir->'changes')='array'
                AND jsonb_typeof(clean_ir->'mappings')='array'
                AND jsonb_typeof(clean_ir->'issues')='array'
                AND clean_ir->>'clean_id'=id::text
                AND clean_ir->>'parse_id'=parse_id::text
                AND clean_ir->>'parse_digest'=parse_digest
                AND clean_ir->>'tenant_id'=tenant_id::text
                AND clean_ir->>'project_id'=project_id::text
                AND clean_ir->>'document_id'=document_id::text
                AND clean_ir->>'version_id'=version_id::text
                AND clean_ir->>'rule_version'=rule_version
                AND clean_ir->>'schema_version'=schema_version::text) IS TRUE)
        )
    """)
    op.execute("""
        CREATE TABLE clean_review (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, clean_id uuid NOT NULL UNIQUE,
            actor_id uuid NOT NULL, trace_id uuid NOT NULL,
            key_hash varchar(64) NOT NULL CHECK(key_hash ~ '^[0-9a-f]{64}$'),
            decision varchar(32) NOT NULL CHECK(decision IN ('acknowledge','request_correction')),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(tenant_id,project_id,actor_id,key_hash),
            FOREIGN KEY(tenant_id,project_id,clean_id)
                REFERENCES clean_revision(tenant_id,project_id,id)
        )
    """)
    for table in ("clean_revision", "clean_review"):
        op.execute(f"""
            CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION reject_knowledge_overwrite()
        """)


def downgrade() -> None:
    """只允许在没有业务记录的环境移除本次结构。

    先锁住父子表，避免检查通过后并发写入导致丢失。
    """
    op.execute("""
        LOCK TABLE clean_revision, clean_review IN ACCESS EXCLUSIVE MODE
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT 1 FROM clean_revision) THEN
                RAISE EXCEPTION 'clean revisions require explicit archival';
            END IF;
        END $$
    """)
    op.drop_table("clean_review")
    op.drop_table("clean_revision")
    op.drop_constraint("uq_clean_source", "parse_revision", type_="unique")
