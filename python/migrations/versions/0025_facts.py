"""为 M22 创建带租户隔离的事实候选、冲突和不可变版本。

事实主记录只维护版本指针和并发序号，候选不参与已确认值查询。
"""

from alembic import op

revision = "0025"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """使用相同租户和项目的组合外键约束业务关系。

    确认版本绑定当时的证据和审批。审查期间出现新候选时递增并发序号。
    """
    op.execute("""
        CREATE TABLE fact_record(
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, fact_id uuid NOT NULL,
            semantic_key varchar(64) NOT NULL, subject_id uuid NOT NULL,
            subject_type varchar(64) NOT NULL, attribute_key varchar(128) NOT NULL,
            scope_id uuid NOT NULL, period_start date NOT NULL, period_end date NOT NULL,
            revision bigint NOT NULL DEFAULT 0 CHECK (revision>=0),
            generation bigint NOT NULL DEFAULT 0 CHECK (generation>=revision),
            trace_id uuid NOT NULL, CHECK(period_start<=period_end),
            PRIMARY KEY(tenant_id,project_id,fact_id),
            UNIQUE(tenant_id,project_id,semantic_key)
        )
    """)
    op.execute("""
        CREATE TABLE fact_candidate(
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, fact_id uuid NOT NULL,
            candidate_id uuid NOT NULL, fingerprint varchar(64) NOT NULL,
            dictionary_id uuid NOT NULL, dictionary_revision bigint NOT NULL,
            nature varchar(16) NOT NULL, value_type varchar(16) NOT NULL,
            value_decimal numeric, value_text text, unit varchar(32),
            data jsonb NOT NULL, source_time timestamptz NOT NULL,
            valid_to timestamptz NOT NULL, author uuid NOT NULL,
            status varchar(16) NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','confirmed','rejected','superseded','revoked')),
            trace_id uuid NOT NULL, CHECK(valid_to>source_time),
            PRIMARY KEY(tenant_id,project_id,candidate_id),
            UNIQUE(tenant_id,project_id,fact_id,candidate_id),
            UNIQUE(tenant_id,project_id,fact_id,fingerprint),
            FOREIGN KEY (tenant_id,project_id,fact_id)
              REFERENCES fact_record(tenant_id,project_id,fact_id)
        )
    """)
    op.execute("""
        CREATE TABLE fact_evidence(
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, candidate_id uuid NOT NULL,
            evidence_id uuid NOT NULL, document_id uuid NOT NULL, version_id uuid NOT NULL,
            chunk_id uuid NOT NULL, content_hash varchar(64) NOT NULL,
            quote_start integer NOT NULL, quote_end integer NOT NULL,
            CHECK (quote_start>=0 AND quote_end>quote_start),
            PRIMARY KEY(tenant_id,project_id,candidate_id,evidence_id),
            FOREIGN KEY(tenant_id,project_id,candidate_id)
              REFERENCES fact_candidate(tenant_id,project_id,candidate_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_fact_evidence_version
          ON fact_evidence(tenant_id,project_id,document_id,version_id)
    """)
    op.execute("""
        CREATE TABLE fact_conflict(
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, fact_id uuid NOT NULL,
            first_id uuid NOT NULL, second_id uuid NOT NULL,
            resolved_by uuid, trace_id uuid NOT NULL, CHECK(first_id<>second_id),
            PRIMARY KEY(tenant_id,project_id,fact_id,first_id,second_id),
            FOREIGN KEY(tenant_id,project_id,fact_id,first_id)
              REFERENCES fact_candidate(tenant_id,project_id,fact_id,candidate_id),
            FOREIGN KEY(tenant_id,project_id,fact_id,second_id)
              REFERENCES fact_candidate(tenant_id,project_id,fact_id,candidate_id)
        )
    """)
    op.execute("""
        CREATE TABLE fact_revision(
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, fact_id uuid NOT NULL,
            revision bigint NOT NULL CHECK(revision>0), candidate_id uuid NOT NULL,
            state varchar(12) NOT NULL CHECK(state IN ('confirmed','revoked')),
            decision_id uuid NOT NULL, confirmed_by uuid NOT NULL,
            confirmed_at timestamptz NOT NULL, fingerprint varchar(64) NOT NULL,
            trace_id uuid NOT NULL,
            PRIMARY KEY(tenant_id,project_id,fact_id,revision),
            FOREIGN KEY(tenant_id,project_id,fact_id,candidate_id)
              REFERENCES fact_candidate(tenant_id,project_id,fact_id,candidate_id)
        )
    """)
    op.execute("""
        CREATE TABLE fact_command(
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, actor_id uuid NOT NULL,
            key_hash varchar(64) NOT NULL, request_hash varchar(64) NOT NULL,
            result jsonb NOT NULL, trace_id uuid NOT NULL, decision_id uuid,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(tenant_id,project_id,actor_id,key_hash),
            UNIQUE(tenant_id,project_id,decision_id)
        )
    """)


def downgrade() -> None:
    """只回退本迁移的业务表。

    快照引用须由后续迁移先解除。
    """
    for name in (
        "fact_command",
        "fact_revision",
        "fact_conflict",
        "fact_evidence",
        "fact_candidate",
        "fact_record",
    ):
        op.drop_table(name)
