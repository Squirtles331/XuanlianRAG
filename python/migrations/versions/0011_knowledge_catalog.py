"""知识空间和原件目录的租户隔离约束。

只增加 M11 所属的新表，不迁移开发切片资料。权限和投影仍由对应模块管理。
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """以复合外键固定每条原件的租户、项目和归属关系。

    主库保留版本和墓碑。共享记录按修订追加，锁住空间行才能分配下一修订。
    """
    op.execute("""
        CREATE TABLE knowledge_space (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            owner_id uuid NOT NULL, trace_id uuid NOT NULL, agent_id uuid,
            name varchar(128) NOT NULL CHECK (length(trim(name)) > 0),
            kind text NOT NULL CHECK (kind IN ('public','enterprise','project','personal','agent')),
            revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
            schema_version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK ((kind = 'agent') = (agent_id IS NOT NULL)),
            UNIQUE(tenant_id, project_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE knowledge_binding (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            space_id uuid NOT NULL, subject_id uuid NOT NULL, actor_id uuid NOT NULL,
            trace_id uuid NOT NULL, revision bigint NOT NULL CHECK (revision > 1),
            active boolean NOT NULL, approval_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK(active = (approval_id IS NOT NULL)), CHECK(subject_id <> actor_id),
            UNIQUE(tenant_id, project_id, space_id, revision),
            FOREIGN KEY (tenant_id,project_id,space_id)
                REFERENCES knowledge_space(tenant_id,project_id,id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_kb_binding_latest ON knowledge_binding
        (tenant_id, project_id, space_id, subject_id, revision DESC)
    """)
    op.execute("""
        CREATE TABLE document (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            space_id uuid NOT NULL, owner_id uuid NOT NULL, trace_id uuid NOT NULL,
            revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
            latest bigint NOT NULL DEFAULT 1 CHECK(latest > 0 AND latest <= revision),
            deleted_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(tenant_id,project_id,id),
            FOREIGN KEY (tenant_id,project_id,space_id)
                REFERENCES knowledge_space(tenant_id,project_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE document_blob_ref (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            document_id uuid NOT NULL, trace_id uuid NOT NULL,
            digest varchar(64) NOT NULL CHECK(digest ~ '^[0-9a-f]{64}$'),
            size bigint NOT NULL CHECK(size > 0 AND size <= 8388608),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(tenant_id,project_id,document_id,id),
            FOREIGN KEY (tenant_id,project_id,document_id)
                REFERENCES document(tenant_id,project_id,id)
        )
    """)
    op.execute("""
        CREATE TABLE document_version (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            document_id uuid NOT NULL, version bigint NOT NULL CHECK(version > 0),
            blob_id uuid NOT NULL UNIQUE, trace_id uuid NOT NULL, owner_id uuid NOT NULL,
            filename varchar(255) NOT NULL, media_type varchar(128) NOT NULL,
            source_ref uuid NOT NULL, retain_until timestamptz NOT NULL,
            classification text CHECK(classification IN
                ('D1_public','D2_internal','D3_restricted','D4_prohibited')),
            scan_id uuid, generation_id uuid, approval_id uuid,
            state text NOT NULL DEFAULT 'QUARANTINED' CHECK(state IN
                ('QUARANTINED','READY','PUBLISHED','REVOKED','DELETED')),
            schema_version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK(retain_until > created_at),
            CHECK((classification IS NULL) = (scan_id IS NULL)),
            CHECK((generation_id IS NULL) = (approval_id IS NULL)),
            CHECK(generation_id IS NULL OR scan_id IS NOT NULL),
            CHECK(state <> 'QUARANTINED' OR scan_id IS NULL),
            CHECK(state <> 'READY' OR (scan_id IS NOT NULL AND generation_id IS NULL)),
            CHECK(state <> 'PUBLISHED' OR generation_id IS NOT NULL),
            UNIQUE(tenant_id,project_id,document_id,version),
            FOREIGN KEY (tenant_id,project_id,document_id,blob_id)
                REFERENCES document_blob_ref(tenant_id,project_id,document_id,id)
        )
    """)
    # 原版只接受受限的状态迁移。即使迟到的工作进程误更新了旧数据，
    # 也不能修改来源、重写原件、替换已登记回执或复活撤销和删除的版本。
    op.execute("""
        CREATE FUNCTION guard_knowledge_version() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.state <> 'QUARANTINED' THEN
                    RAISE EXCEPTION 'initial quarantine required' USING ERRCODE='23514';
                END IF;
                RETURN NEW;
            END IF;
            IF (to_jsonb(NEW) - ARRAY['state','scan_id','classification',
                    'generation_id','approval_id']) IS DISTINCT FROM
               (to_jsonb(OLD) - ARRAY['state','scan_id','classification',
                    'generation_id','approval_id'])
               OR NOT ((OLD.state='QUARANTINED' AND NEW.state='READY')
                    OR (OLD.state='READY' AND NEW.state='PUBLISHED')
                    OR (OLD.state IN ('QUARANTINED','READY','PUBLISHED') AND NEW.state='REVOKED')
                    OR (OLD.state<>'DELETED' AND NEW.state='DELETED'))
               OR (NEW.state<>'READY' AND (NEW.scan_id,NEW.classification)
                    IS DISTINCT FROM (OLD.scan_id,OLD.classification))
               OR (NEW.state<>'PUBLISHED' AND (NEW.generation_id,NEW.approval_id)
                    IS DISTINCT FROM (OLD.generation_id,OLD.approval_id)) THEN
                RAISE EXCEPTION 'invalid version transition' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER guard_knowledge_version BEFORE INSERT OR UPDATE ON document_version
        FOR EACH ROW EXECUTE FUNCTION guard_knowledge_version()
    """)
    # 命令表仅保留哈希和资源定位，重放时重新核对权限并读取最新状态。
    # 不在回执中复制文件名、原件、原始幂等键或用户提供的来源文本。
    op.execute("""
        CREATE TABLE knowledge_command (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            actor_id uuid NOT NULL, trace_id uuid NOT NULL, operation varchar(64) NOT NULL,
            key_hash varchar(64) NOT NULL, request_hash varchar(64) NOT NULL,
            resource_id uuid NOT NULL, version_id uuid, revision bigint NOT NULL CHECK(revision>0),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(tenant_id,project_id,actor_id,operation,key_hash)
        )
    """)

    # 已登记的摘要、权限历史和命令回执只允许追加。禁止删除最新绑定后
    # 让旧授权复活，或在扫描通过后替换对象引用和对应校验值。
    op.execute("""
        CREATE FUNCTION reject_knowledge_overwrite() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'immutable knowledge record' USING ERRCODE='23514';
        END $$
    """)
    for table in ("document_blob_ref", "knowledge_command", "knowledge_binding"):
        op.execute(f"""
            CREATE TRIGGER knowledge_append_only BEFORE UPDATE OR DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION reject_knowledge_overwrite()
        """)


def downgrade() -> None:
    """按依赖顺序移除本次新增对象。

    仅在全新隔离测试库演练。已有业务数据的环境须先批准保全和恢复方案。
    """
    for table in (
        "knowledge_command",
        "document_version",
        "document_blob_ref",
        "document",
        "knowledge_binding",
        "knowledge_space",
    ):
        op.drop_table(table)
    op.execute("DROP FUNCTION guard_knowledge_version()")
    op.execute("DROP FUNCTION reject_knowledge_overwrite()")
