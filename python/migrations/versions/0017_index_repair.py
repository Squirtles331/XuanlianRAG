"""保存索引对账的双向游标、逐点差异和修复凭据。

只保存主库引用和摘要。扫描按代际修订及文档修订定界，首次扫描和写后复查
各自保存明细，不能把写后观察覆盖到原始故障分母上。
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """对账和修复意图随主库事务提交，投递使用已有的事务发件箱。

    这些表记录派生索引的事实。工作进程的状态、租约和重投仍由运行时管理。
    """
    op.execute("""
        CREATE TABLE reconcile_cursor (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            document_id uuid NOT NULL, version_id uuid NOT NULL, generation_id uuid NOT NULL,
            request_id uuid NOT NULL, actor_id uuid NOT NULL, trace_id uuid NOT NULL,
            tombstone_id uuid REFERENCES projection_tombstone(id),
            document_revision bigint NOT NULL CHECK(document_revision>0),
            high_water bigint NOT NULL CHECK(high_water>0),
            generation_revision bigint NOT NULL CHECK(generation_revision>=high_water),
            revision bigint NOT NULL DEFAULT 1 CHECK(revision>0),
            cycle smallint NOT NULL DEFAULT 0 CHECK(cycle IN (0,1)),
            phase text NOT NULL DEFAULT 'SOURCE'
                CHECK(phase IN ('SOURCE','TARGET','PENDING','DONE','BLOCKED')),
            source_after integer NOT NULL DEFAULT 0 CHECK(source_after BETWEEN 0 AND 20000),
            target_after uuid, source_pages integer NOT NULL DEFAULT 0 CHECK(source_pages>=0),
            target_pages integer NOT NULL DEFAULT 0 CHECK(target_pages>=0),
            target_count integer NOT NULL DEFAULT 0 CHECK(target_count BETWEEN 0 AND 40000),
            started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            pass_started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            not_before timestamptz, finished_at timestamptz,
            report jsonb, final_report jsonb, event_id uuid UNIQUE,
            CHECK((phase IN ('DONE','BLOCKED'))=(finished_at IS NOT NULL)),
            CHECK((cycle=1 OR phase='PENDING') IS NOT TRUE OR
                (event_id IS NOT NULL AND not_before IS NOT NULL AND report IS NOT NULL)),
            CHECK(phase<>'PENDING' OR cycle=0),
            CHECK(report IS NULL OR jsonb_typeof(report)='object'),
            CHECK(final_report IS NULL OR jsonb_typeof(final_report)='object'),
            UNIQUE(tenant_id,project_id,generation_id,request_id),
            FOREIGN KEY(tenant_id,project_id,document_id,version_id,generation_id)
                REFERENCES index_generation(tenant_id,project_id,document_id,version_id,id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_reconcile_pending ON reconcile_cursor(tenant_id,project_id,not_before,id)
            WHERE phase='PENDING'
    """)
    op.execute("""
        CREATE TABLE reconcile_item (
            scan_id uuid NOT NULL REFERENCES reconcile_cursor(id), cycle smallint NOT NULL
                CHECK(cycle IN (0,1)), point_id uuid NOT NULL, chunk_id uuid NOT NULL,
            ordinal integer CHECK(ordinal>0),
            source_hash text CHECK(source_hash ~ '^[a-f0-9]{64}$'),
            observed_hash text CHECK(observed_hash ~ '^[a-f0-9]{64}$'),
            action text NOT NULL CHECK(action IN
                ('ABSENT','MATCH','MISSING','DRIFT','ORPHAN','REMOVE')),
            sampled boolean NOT NULL DEFAULT false, failed boolean NOT NULL DEFAULT false,
            approval_id uuid, completed_at timestamptz, trace_id uuid,
            PRIMARY KEY(scan_id,cycle,point_id),
            UNIQUE(scan_id,cycle,ordinal),
            CHECK((ordinal IS NULL)=(action='ORPHAN')),
            CHECK((observed_hash IS NULL)=(action IN ('MISSING','ABSENT'))),
            CHECK(NOT failed OR sampled),
            CHECK(approval_id IS NULL OR approval_id<>'00000000-0000-0000-0000-000000000000'),
            CHECK((completed_at IS NULL)=(approval_id IS NULL)
                AND (completed_at IS NULL)=(trace_id IS NULL)),
            CHECK(completed_at IS NULL OR
                (cycle=0 AND action IN ('MISSING','DRIFT','ORPHAN','REMOVE')))
        )
    """)
    op.execute("""
        CREATE INDEX ix_reconcile_repairs ON reconcile_item(scan_id,action,point_id)
        WHERE cycle=0 AND completed_at IS NULL AND action IN ('MISSING','DRIFT','ORPHAN','REMOVE')
    """)
    # 固定来源、扫描归属和原始观察。翻页、封存、复查都必须取得预期修订，
    # 删除或覆盖已执行的动作会丢失计费及清理追溯依据，因此明确禁止。
    op.execute("""
        CREATE FUNCTION guard_reconcile_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_TABLE_NAME='reconcile_cursor' THEN
                IF OLD.phase IN ('DONE','BLOCKED') OR NEW.revision<>OLD.revision+1
                    OR (NEW.id,NEW.tenant_id,NEW.project_id,NEW.document_id,NEW.version_id,
                        NEW.generation_id,NEW.request_id,NEW.actor_id,NEW.trace_id,NEW.tombstone_id,
                        NEW.document_revision,NEW.high_water,NEW.started_at) IS DISTINCT FROM
                       (OLD.id,OLD.tenant_id,OLD.project_id,OLD.document_id,OLD.version_id,
                        OLD.generation_id,OLD.request_id,OLD.actor_id,OLD.trace_id,OLD.tombstone_id,
                        OLD.document_revision,OLD.high_water,OLD.started_at)
                    OR (OLD.report IS NOT NULL AND
                        (NEW.report,NEW.event_id,NEW.not_before) IS DISTINCT FROM
                        (OLD.report,OLD.event_id,OLD.not_before))
                    OR NEW.generation_revision<OLD.generation_revision
                    OR NOT (
                        (OLD.phase='SOURCE' AND NEW.phase IN ('SOURCE','TARGET')
                            AND NEW.cycle=OLD.cycle AND NEW.source_after>OLD.source_after)
                        OR (OLD.phase='TARGET'
                            AND NEW.phase IN ('TARGET','PENDING','DONE','BLOCKED')
                            AND NEW.cycle=OLD.cycle AND NEW.target_pages=OLD.target_pages+1)
                        OR (OLD.phase='PENDING' AND NEW.phase='SOURCE' AND NEW.cycle=1)
                    ) THEN
                    RAISE EXCEPTION 'stale scan' USING ERRCODE='23514';
                END IF;
            ELSE
                IF TG_OP='INSERT' THEN
                    IF NEW.completed_at IS NOT NULL OR NEW.sampled OR NEW.failed OR NOT EXISTS (
                        SELECT 1 FROM reconcile_cursor r
                        WHERE r.id=NEW.scan_id AND r.cycle=NEW.cycle
                          AND ((r.phase='SOURCE' AND NEW.action='MISSING'
                                    AND r.tombstone_id IS NULL AND NEW.source_hash IS NOT NULL)
                            OR (r.phase='SOURCE' AND NEW.action='ABSENT'
                                    AND r.tombstone_id IS NOT NULL AND NEW.source_hash IS NULL)
                            OR (r.phase='TARGET' AND NEW.action='ORPHAN'
                                    AND NEW.source_hash IS NULL))
                        FOR SHARE
                    ) THEN
                        RAISE EXCEPTION 'sealed or invalid scan item' USING ERRCODE='23514';
                    END IF;
                    RETURN NEW;
                END IF;
                IF OLD.completed_at IS NOT NULL
                    OR (OLD.scan_id,OLD.cycle,OLD.point_id,OLD.chunk_id,OLD.ordinal,OLD.source_hash)
                        IS DISTINCT FROM
                       (NEW.scan_id,NEW.cycle,NEW.point_id,NEW.chunk_id,NEW.ordinal,NEW.source_hash)
                    OR NOT (
                        (OLD.observed_hash IS NULL AND NEW.observed_hash IS NOT NULL
                            AND NEW.completed_at IS NULL AND EXISTS(
                                SELECT 1 FROM reconcile_cursor WHERE id=NEW.scan_id
                                    AND phase='TARGET' AND cycle=NEW.cycle))
                        OR (NEW.completed_at IS NOT NULL AND
                            (OLD.observed_hash,OLD.action,OLD.sampled,OLD.failed)
                                IS NOT DISTINCT FROM
                            (NEW.observed_hash,NEW.action,NEW.sampled,NEW.failed)
                            AND EXISTS(SELECT 1 FROM reconcile_cursor
                                WHERE id=NEW.scan_id AND phase='PENDING'))
                    ) THEN
                    RAISE EXCEPTION 'invalid scan item transition' USING ERRCODE='23514';
                END IF;
            END IF;
            RETURN NEW;
        END $$
    """)
    for table in ("reconcile_cursor", "reconcile_item"):
        change = "UPDATE" if table == "reconcile_cursor" else "INSERT OR UPDATE"
        op.execute(f"""
            CREATE TRIGGER {table}_guard BEFORE {change} ON {table}
            FOR EACH ROW EXECUTE FUNCTION guard_reconcile_change()
        """)
        op.execute(f"""
            CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION reject_knowledge_overwrite()
        """)


def downgrade() -> None:
    """只允许回退从未登记扫描的空表。

    尚有对账凭据的环境需先按受权保全流程处理，降级不能清除修复历史。
    """
    op.execute("LOCK TABLE reconcile_cursor,reconcile_item IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT 1 FROM reconcile_cursor) OR EXISTS(SELECT 1 FROM reconcile_item)
            THEN RAISE EXCEPTION 'reconciliation history requires explicit archival';
            END IF;
        END $$
    """)
    op.drop_table("reconcile_item")
    op.drop_table("reconcile_cursor")
    op.execute("DROP FUNCTION guard_reconcile_change()")
