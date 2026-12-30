"""保存清洗修订对应的不可变父子切片。

来源外键绑定精确版本与清洗摘要。子片只能指向同一集合内的父片，
不能把相同正文或其他版本中已知的切片标识当成合法父引用。
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """建立集合、切片及来源约束，保留已有清洗记录。

    清洗表仅增加组合唯一键。该操作需扫描已有记录并持有表锁，
    应在受控窗口评估表规模和锁等待后执行。
    """
    op.create_unique_constraint(
        "uq_chunk_source",
        "clean_revision",
        ["tenant_id", "project_id", "document_id", "version_id", "id", "result_digest"],
    )
    op.execute("""
        CREATE TABLE chunk_set (
            id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            document_id uuid NOT NULL, version_id uuid NOT NULL,
            clean_id uuid NOT NULL, clean_digest varchar(64) NOT NULL,
            classification text NOT NULL CHECK(classification IN
                ('D1_public','D2_internal','D3_restricted')),
            strategy_digest varchar(64) NOT NULL CHECK(strategy_digest ~ '^[0-9a-f]{64}$'),
            strategy jsonb NOT NULL,
            schema_version integer NOT NULL CHECK(schema_version=1),
            actor_id uuid NOT NULL, trace_id uuid NOT NULL,
            result_digest varchar(64) NOT NULL CHECK(result_digest ~ '^[0-9a-f]{64}$'),
            parent_count integer NOT NULL CHECK(parent_count BETWEEN 1 AND 20000),
            child_count integer NOT NULL CHECK(child_count BETWEEN 1 AND 20000),
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_chunk_origin UNIQUE(tenant_id,project_id,clean_id,strategy_digest),
            UNIQUE(id,tenant_id,project_id,document_id,version_id,classification),
            FOREIGN KEY(tenant_id,project_id,document_id,version_id,clean_id,clean_digest)
                REFERENCES clean_revision(
                    tenant_id,project_id,document_id,version_id,id,result_digest),
            CHECK(parent_count <= child_count AND parent_count + child_count <= 20000),
            CHECK ((jsonb_typeof(strategy)='object'
                AND strategy->>'revision'='m14.1'
                AND strategy->>'count_method'='utf8_bytes'
                AND jsonb_typeof(strategy->'parent_tokens')='number'
                AND (strategy->>'parent_tokens')::integer BETWEEN 800 AND 1600
                AND jsonb_typeof(strategy->'child_tokens')='number'
                AND (strategy->>'child_tokens')::integer BETWEEN 250 AND 500
                AND jsonb_typeof(strategy->'overlap_percent')='number'
                AND (strategy->>'overlap_percent')::integer BETWEEN 10 AND 15
                AND strategy->'hard_tokens'='8192'::jsonb) IS TRUE)
        )
    """)
    # 生成列由数据库固定为父级，调用方无法指定子级或以空值跳过自引用检查。
    # 父片本身不带引用。复合外键同时约束集合、父编号和父级类型。
    op.execute("""
        CREATE TABLE chunk (
            chunk_set_id uuid NOT NULL, chunk_id uuid NOT NULL,
            tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            document_id uuid NOT NULL, version_id uuid NOT NULL,
            classification text NOT NULL,
            kind varchar(6) NOT NULL CHECK(kind IN ('parent','child')),
            ordinal integer NOT NULL CHECK(ordinal BETWEEN 1 AND 20000),
            parent_id uuid,
            parent_kind varchar(6) GENERATED ALWAYS AS
                (CASE WHEN parent_id IS NOT NULL THEN 'parent' END) STORED,
            content_hash varchar(64) NOT NULL,
            token_count integer NOT NULL CHECK(token_count BETWEEN 1 AND 8192),
            body text NOT NULL,
            locator jsonb NOT NULL, headings jsonb NOT NULL, warnings jsonb NOT NULL,
            PRIMARY KEY(chunk_set_id,chunk_id),
            UNIQUE(chunk_set_id,chunk_id,kind),
            UNIQUE(chunk_set_id,kind,ordinal),
            CHECK((kind='child') = (parent_id IS NOT NULL)),
            FOREIGN KEY(chunk_set_id,tenant_id,project_id,document_id,version_id,classification)
                REFERENCES chunk_set(id,tenant_id,project_id,document_id,version_id,classification),
            CONSTRAINT fk_chunk_parent FOREIGN KEY(chunk_set_id,parent_id,parent_kind)
                REFERENCES chunk(chunk_set_id,chunk_id,kind),
            CHECK(token_count=octet_length(body)),
            CHECK(content_hash=encode(sha256(convert_to(body,'UTF8')),'hex')),
            CHECK(jsonb_typeof(locator)='array' AND jsonb_array_length(locator) BETWEEN 1 AND 4096),
            CHECK(jsonb_typeof(headings)='array' AND jsonb_array_length(headings)<=16),
            CHECK(jsonb_typeof(warnings)='array' AND jsonb_array_length(warnings)<=32)
        )
    """)
    op.execute("""
        CREATE INDEX ix_chunk_children ON chunk(chunk_set_id,parent_id,ordinal)
        WHERE parent_id IS NOT NULL
    """)
    for table in ("chunk_set", "chunk"):
        op.execute(f"""
            CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION reject_knowledge_overwrite()
        """)


def downgrade() -> None:
    """仅允许回退尚未保存任何集合或切片的环境。

    在检查前按父表、子表顺序锁定两表，防止空表判断后发生并发写入。
    已有数据须先按审批流程归档，迁移本身不清理业务记录。
    """
    op.execute("LOCK TABLE chunk_set, chunk IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT 1 FROM chunk_set) OR EXISTS(SELECT 1 FROM chunk) THEN
                RAISE EXCEPTION 'chunk sets require explicit archival';
            END IF;
        END $$
    """)
    op.drop_table("chunk")
    op.drop_table("chunk_set")
    op.drop_constraint("uq_chunk_source", "clean_revision", type_="unique")
