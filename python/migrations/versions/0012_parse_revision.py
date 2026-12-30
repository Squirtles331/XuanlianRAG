"""登记不可变的解析修订。

以同租户、项目、文档和原版的组合外键约束来源。原件安全状态只由目录持有。
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """增加按原版和解析器版本幂等的分析结果。

    目录增加组合唯一键供跨表引用，不修改已有业务数据。结构通过应用合同
    复验，禁止插入空结果或改变已登记的原文出处。
    """
    op.create_unique_constraint(
        "uq_version_origin", "document_version", ["tenant_id", "project_id", "document_id", "id"]
    )
    op.execute("""
        CREATE TABLE parse_revision (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            document_id uuid NOT NULL, version_id uuid NOT NULL,
            actor_id uuid NOT NULL, trace_id uuid NOT NULL,
            parser_version varchar(64) NOT NULL,
            schema_version integer NOT NULL CHECK(schema_version = 1),
            source_digest varchar(64) NOT NULL CHECK(source_digest ~ '^[0-9a-f]{64}$'),
            result_digest varchar(64) NOT NULL CHECK(result_digest ~ '^[0-9a-f]{64}$'),
            document_ir jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_parse_origin UNIQUE
                (tenant_id,project_id,document_id,version_id,parser_version),
            FOREIGN KEY (tenant_id,project_id,document_id,version_id)
                REFERENCES document_version (tenant_id,project_id,document_id,id),
            CHECK ((jsonb_typeof(document_ir)='object'
                AND document_ir ?& ARRAY['blocks','parse_id','tenant_id','project_id',
                'document_id','version_id','source_digest','parser_version','schema_version']
                AND jsonb_typeof(document_ir->'blocks')='array'
                AND jsonb_array_length(document_ir->'blocks') BETWEEN 1 AND 10000
                AND document_ir->>'parse_id' = id::text
                AND document_ir->>'tenant_id' = tenant_id::text
                AND document_ir->>'project_id' = project_id::text
                AND document_ir->>'document_id' = document_id::text
                AND document_ir->>'version_id' = version_id::text
                AND document_ir->>'source_digest' = source_digest
                AND document_ir->>'parser_version' = parser_version
                AND document_ir->>'schema_version' = schema_version::text) IS TRUE)
        )
    """)
    op.execute("""
        CREATE TRIGGER parse_append_only BEFORE UPDATE OR DELETE ON parse_revision
        FOR EACH ROW EXECUTE FUNCTION reject_knowledge_overwrite()
    """)


def downgrade() -> None:
    """移除本次增加的表和组合约束。

    只在隔离空库演练。已有解析结果时拒绝有损回退。
    """
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT 1 FROM parse_revision) THEN
                RAISE EXCEPTION 'parse revisions require explicit archival';
            END IF;
        END $$
    """)
    op.drop_table("parse_revision")
    op.drop_constraint("uq_version_origin", "document_version", type_="unique")
