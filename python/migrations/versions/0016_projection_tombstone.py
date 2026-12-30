"""为撤销和整份删除登记版本墓碑，并独立保留原件处置凭证。

迁移仅登记现有终态，不重放旧操作，不改变任何字节、向量或原版引用。
历史记录的修订号优先取原命令，缺少凭证时以迁移时的文档修订作为保守上界。
"""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def _tombstones() -> None:
    """在安装终态约束之前补录旧版撤销和删除记录。

    锁住文档和原版直到约束生效，避免补录和触发器安装之间遗漏并发终态。
    缺少原命令时保留空主体，不用文档所有人冒充曾执行处置的主体。
    """
    op.execute("LOCK TABLE document, document_version IN SHARE ROW EXCLUSIVE MODE")
    op.execute("""
        CREATE TABLE projection_tombstone (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            document_id uuid NOT NULL, version_id uuid NOT NULL,
            revision bigint NOT NULL CHECK(revision>0),
            state text NOT NULL CHECK(state IN ('REVOKED','DELETED')),
            actor_id uuid, trace_id uuid NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            UNIQUE(version_id,revision), UNIQUE(version_id,state),
            FOREIGN KEY(tenant_id,project_id,document_id,version_id)
                REFERENCES document_version(tenant_id,project_id,document_id,id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_tombstone_scope
        ON projection_tombstone(tenant_id,project_id,document_id,version_id,revision DESC)
    """)
    op.execute("""
        INSERT INTO projection_tombstone(id,tenant_id,project_id,document_id,version_id,
            revision,state,actor_id,trace_id)
        SELECT gen_random_uuid(),v.tenant_id,v.project_id,v.document_id,v.id,
            coalesce(k.revision,d.revision),v.state,k.actor_id,coalesce(k.trace_id,d.trace_id)
        FROM document_version v JOIN document d
            ON (d.tenant_id,d.project_id,d.id)=(v.tenant_id,v.project_id,v.document_id)
        LEFT JOIN LATERAL (
            SELECT c.revision,c.actor_id,c.trace_id FROM knowledge_command c
            WHERE c.tenant_id=v.tenant_id AND c.project_id=v.project_id
              AND c.resource_id=v.document_id AND c.revision<=d.revision
              AND ((v.state='DELETED' AND c.operation='knowledge.deleted'
                    AND c.revision=d.revision)
                OR (v.state='REVOKED' AND c.operation='knowledge.revoked' AND c.version_id=v.id))
            ORDER BY c.revision DESC LIMIT 1
        ) k ON TRUE
        WHERE v.state IN ('REVOKED','DELETED')
    """)
    op.execute("""
        CREATE TRIGGER tombstone_append_only BEFORE UPDATE OR DELETE ON projection_tombstone
        FOR EACH ROW EXECUTE FUNCTION reject_knowledge_overwrite()
    """)
    op.execute("""
        CREATE FUNCTION guard_tombstone_origin() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.actor_id IS NULL OR NOT EXISTS (
                SELECT 1 FROM document d JOIN document_version v ON v.document_id=d.id
                WHERE d.tenant_id=NEW.tenant_id AND d.project_id=NEW.project_id
                  AND d.id=NEW.document_id AND d.revision=NEW.revision
                  AND d.trace_id=NEW.trace_id AND v.id=NEW.version_id AND v.state=NEW.state
                  AND (d.deleted_at IS NOT NULL)=(NEW.state='DELETED')
            ) OR EXISTS (
                SELECT 1 FROM projection_tombstone WHERE version_id=NEW.version_id
                AND revision>=NEW.revision
            ) THEN
                RAISE EXCEPTION 'invalid retirement origin' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER tombstone_origin BEFORE INSERT ON projection_tombstone
        FOR EACH ROW EXECUTE FUNCTION guard_tombstone_origin()
    """)


def _retirement_guard() -> None:
    """提交时逐版检查匹配的墓碑和持久投递事件。

    原版状态先改变，随后目录递增文档修订并登记全部墓碑。任何单版记录或投递
    丢失都要回滚整笔事务，不允许目录删除成功却没有可继续清理的版本凭证。
    """
    op.execute("""
        CREATE FUNCTION require_retirement_event() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM document d JOIN projection_tombstone t
                  ON t.document_id=d.id AND t.revision=d.revision
                JOIN outbox_event e ON e.event_id=t.id::text AND e.tenant_id=t.tenant_id
                JOIN outbox_delivery q ON q.event_id=e.event_id AND q.tenant_id=e.tenant_id
                WHERE d.id=NEW.document_id AND t.version_id=NEW.id AND t.state=NEW.state
                  AND t.tenant_id=NEW.tenant_id AND t.project_id=NEW.project_id
                  AND e.aggregate_type='projection_tombstone' AND e.aggregate_id=NEW.id
                  AND e.aggregate_version=t.revision AND e.operation='knowledge.retired'
                  AND q.target='knowledge'
            ) THEN
                RAISE EXCEPTION 'retirement event required' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER document_retirement_event AFTER UPDATE ON document_version
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        WHEN (NEW.state IN ('REVOKED','DELETED'))
        EXECUTE FUNCTION require_retirement_event()
    """)


def _disposal() -> None:
    """按原件登记不可覆写的处置意图及一次完成回执。

    处置只能作用于保留期已过的整份删除版本。外部保全、引用和审批的实时判定
    仍由受信端口提供，数据表不能自行发放审批。
    """
    op.execute("""
        CREATE TABLE document_blob_retirement (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            tombstone_id uuid NOT NULL UNIQUE REFERENCES projection_tombstone(id),
            blob_id uuid NOT NULL UNIQUE REFERENCES document_blob_ref(id),
            actor_id uuid NOT NULL, trace_id uuid NOT NULL,
            approval_id uuid NOT NULL CHECK(approval_id<>'00000000-0000-0000-0000-000000000000'),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            completed_at timestamptz, completion_trace_id uuid,
            CHECK((completed_at IS NULL)=(completion_trace_id IS NULL))
        )
    """)
    op.execute("""
        CREATE FUNCTION guard_blob_retirement() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM projection_tombstone t JOIN document_version v ON v.id=t.version_id
                JOIN document d ON d.id=t.document_id
                WHERE t.id=NEW.tombstone_id AND t.state='DELETED' AND v.state='DELETED'
                  AND t.tenant_id=NEW.tenant_id AND t.project_id=NEW.project_id
                  AND v.blob_id=NEW.blob_id AND v.retain_until<=clock_timestamp()
                  AND d.deleted_at IS NOT NULL AND d.revision=t.revision
            ) THEN
                RAISE EXCEPTION 'blob still retained' USING ERRCODE='23514';
            END IF;
            IF TG_OP='INSERT' THEN
                IF NEW.completed_at IS NOT NULL THEN
                    RAISE EXCEPTION 'disposal intent required' USING ERRCODE='23514';
                END IF;
            ELSIF OLD.completed_at IS NOT NULL OR NEW.completed_at IS NULL OR
                (to_jsonb(NEW)-ARRAY['completed_at','completion_trace_id']) IS DISTINCT FROM
                (to_jsonb(OLD)-ARRAY['completed_at','completion_trace_id']) THEN
                RAISE EXCEPTION 'invalid disposal receipt' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER blob_retirement_guard BEFORE INSERT OR UPDATE ON document_blob_retirement
        FOR EACH ROW EXECUTE FUNCTION guard_blob_retirement()
    """)
    op.execute("""
        CREATE TRIGGER blob_retirement_no_delete BEFORE DELETE ON document_blob_retirement
        FOR EACH ROW EXECUTE FUNCTION reject_knowledge_overwrite()
    """)


def upgrade() -> None:
    """在同一事务发布墓碑、事件与原件处置约束。

    历史补录没有虚构的投递事件，可由受权的全量清扫发现。
    """
    _tombstones()
    _retirement_guard()
    _disposal()


def downgrade() -> None:
    """只允许在从未登记墓碑和处置意图时撤回结构。

    已有历史的环境必须另行保全，不能删掉阻止迟到投影复活的证据。
    """
    op.execute("""
        LOCK TABLE document, document_version, projection_tombstone, document_blob_retirement
        IN ACCESS EXCLUSIVE MODE
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT 1 FROM projection_tombstone)
                OR EXISTS(SELECT 1 FROM document_blob_retirement) THEN
                RAISE EXCEPTION 'retirement records require explicit archival';
            END IF;
        END $$
    """)
    op.execute("DROP TRIGGER document_retirement_event ON document_version")
    op.execute("DROP FUNCTION require_retirement_event()")
    op.drop_table("document_blob_retirement")
    op.execute("DROP FUNCTION guard_blob_retirement()")
    op.drop_table("projection_tombstone")
    op.execute("DROP FUNCTION guard_tombstone_origin()")
