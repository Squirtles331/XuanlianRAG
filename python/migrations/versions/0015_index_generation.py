"""为知识库增加向量空间、代际、投影回执和活动绑定。

原版、切片及模型输入保持不可变。新代际核验成功且审批有效后，
绑定和目录引用才能在同一事务中切换。迁移不调用模型或向量服务。
"""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def _generation_tables() -> None:
    """登记不可变的向量空间和绑定精确切片来源的索引代际。

    空间只记录模型与输入口径，不保留凭据。构建序号由主库分配，
    禁止根据核验完成时间或请求的客户端时间判断代际新旧。
    """
    op.execute("""
        CREATE TABLE embedding_space (
            id uuid PRIMARY KEY, config jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CHECK ((jsonb_typeof(config)='object'
                AND config - ARRAY['profile_id','profile_revision','provider','model',
                    'model_revision','name','dimensions','metric','security_domain',
                    'preprocess','input_schema'] = '{}'::jsonb
                AND (config->>'profile_id')::uuid IS NOT NULL
                AND (config->>'security_domain')::uuid IS NOT NULL
                AND jsonb_typeof(config->'profile_revision')='number'
                AND (config->>'profile_revision')::bigint > 0
                AND jsonb_typeof(config->'dimensions')='number'
                AND (config->>'dimensions')::integer BETWEEN 1 AND 65536
                AND config->>'metric' IN ('cosine','dot','euclid','manhattan')
                AND config->>'preprocess'='verbatim.v1'
                AND config->>'input_schema'='child.text.v1'
                AND length(config->>'provider') BETWEEN 1 AND 256
                AND length(config->>'model') BETWEEN 1 AND 256
                AND length(config->>'model_revision') BETWEEN 1 AND 256
                AND length(config->>'name') BETWEEN 1 AND 256) IS TRUE)
        )
    """)
    op.execute("""
        CREATE TRIGGER embedding_space_immutable BEFORE UPDATE OR DELETE ON embedding_space
        FOR EACH ROW EXECUTE FUNCTION reject_knowledge_overwrite()
    """)
    op.execute("""
        CREATE TABLE index_generation (
            id uuid PRIMARY KEY, tenant_id uuid NOT NULL, project_id uuid NOT NULL,
            knowledge_space_id uuid NOT NULL, document_id uuid NOT NULL, version_id uuid NOT NULL,
            chunk_set_id uuid NOT NULL, classification text NOT NULL,
            space_id uuid NOT NULL REFERENCES embedding_space(id),
            request_id uuid NOT NULL, actor_id uuid NOT NULL, trace_id uuid NOT NULL,
            build_order bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
            revision bigint NOT NULL DEFAULT 1 CHECK(revision > 0),
            state text NOT NULL DEFAULT 'BUILDING'
                CHECK(state IN ('BUILDING','VERIFIED','INVALID')),
            expected_count integer NOT NULL CHECK(expected_count BETWEEN 1 AND 20000),
            actual_count integer CHECK(actual_count >= 0),
            verification_ref uuid, verification jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE(tenant_id,project_id,request_id),
            UNIQUE(tenant_id,project_id,document_id,version_id,id),
            UNIQUE(id,chunk_set_id),
            FOREIGN KEY(tenant_id,project_id,knowledge_space_id)
                REFERENCES knowledge_space(tenant_id,project_id,id),
            FOREIGN KEY(chunk_set_id,tenant_id,project_id,document_id,version_id,classification)
                REFERENCES chunk_set(id,tenant_id,project_id,document_id,version_id,classification),
            CHECK(state <> 'BUILDING' OR (revision=1 AND actual_count IS NULL
                AND verification_ref IS NULL AND verification IS NULL)),
            CHECK(verification IS NULL OR (jsonb_typeof(verification)='object'
                AND verification @> jsonb_build_object('generation_id',id::text,
                    'expected_count',expected_count,'actual_count',actual_count))),
            CHECK(state <> 'VERIFIED' OR (actual_count=expected_count
                AND verification_ref IS NOT NULL AND verification IS NOT NULL
                AND verification @> jsonb_build_object('matched_count',expected_count,
                    'samples_checked',least(expected_count,3),'sample_failures',0,
                    'missing_count',0,'orphan_count',0,'mismatch_count',0,'duplicate_count',0)
                AND (verification->>'source_pages')::integer>0
                AND (verification->>'target_pages')::integer>0) IS TRUE)
        )
    """)
    op.execute("""
        CREATE INDEX ix_verified_generation_reuse
        ON index_generation(chunk_set_id,space_id,build_order DESC) WHERE state='VERIFIED'
    """)


def _projection_tables() -> None:
    """绑定子片、向量回执及词法索引，并限制每个原版只有一个活动代际。

    向量按大端单精度字节保存，回执摘要覆盖完整字节串。复用引用关联到
    旧代际中同一个子片的真实记录，不能借用同字面但不同出处的凭据。
    """
    op.execute("""
        CREATE TABLE projection_delivery (
            generation_id uuid NOT NULL, chunk_set_id uuid NOT NULL, chunk_id uuid NOT NULL,
            point_id uuid NOT NULL, parent_id uuid NOT NULL, ordinal integer NOT NULL,
            kind varchar(6) NOT NULL DEFAULT 'child' CHECK(kind='child'),
            batch_id uuid NOT NULL, content_hash text NOT NULL,
            input_hash text NOT NULL CHECK(input_hash ~ '^[0-9a-f]{64}$'),
            state text NOT NULL DEFAULT 'REQUESTED'
                CHECK(state IN ('REQUESTED','EMBEDDED','DELIVERED')),
            vector bytea, vector_hash text, reused_from uuid, lexemes tsvector NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(generation_id,chunk_id),
            UNIQUE(generation_id,point_id), UNIQUE(generation_id,ordinal),
            FOREIGN KEY(generation_id,chunk_set_id) REFERENCES index_generation(id,chunk_set_id),
            FOREIGN KEY(chunk_set_id,chunk_id,kind) REFERENCES chunk(chunk_set_id,chunk_id,kind),
            FOREIGN KEY(reused_from,chunk_id)
                REFERENCES projection_delivery(generation_id,chunk_id),
            CHECK(reused_from IS NULL OR reused_from<>generation_id),
            CHECK((state='REQUESTED' AND vector IS NULL AND vector_hash IS NULL
                    AND reused_from IS NULL)
                OR (state IN ('EMBEDDED','DELIVERED') AND vector IS NOT NULL
                    AND vector_hash IS NOT NULL AND octet_length(vector) BETWEEN 4 AND 262144
                    AND octet_length(vector) % 4=0
                    AND vector_hash=encode(sha256(vector),'hex')))
        )
    """)
    op.execute("""
        CREATE INDEX ix_projection_lexemes ON projection_delivery USING gin(lexemes)
    """)
    op.execute("""
        CREATE INDEX ix_projection_batch ON projection_delivery(generation_id,batch_id,ordinal)
    """)
    op.execute("""
        CREATE TABLE generation_binding (
            tenant_id uuid NOT NULL, project_id uuid NOT NULL, document_id uuid NOT NULL,
            version_id uuid NOT NULL, generation_id uuid NOT NULL,
            approval_id uuid NOT NULL CHECK(approval_id<>'00000000-0000-0000-0000-000000000000'),
            revision bigint NOT NULL DEFAULT 1 CHECK(revision>0),
            actor_id uuid NOT NULL, trace_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(tenant_id,project_id,document_id,version_id),
            FOREIGN KEY(tenant_id,project_id,document_id,version_id,generation_id)
                REFERENCES index_generation(tenant_id,project_id,document_id,version_id,id)
        )
    """)
    for table in ("index_generation", "projection_delivery", "generation_binding"):
        op.execute(f"""
            CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table}
            FOR EACH ROW EXECUTE FUNCTION reject_knowledge_overwrite()
        """)


def _generation_guard() -> None:
    """限制代际只能从构建进入核验，保持来源、空间和数量不变。

    允许重新核验失败的投影。核验报告不能代替实际投递记录，成功前还要核对
    已交付数量。切片表的唯一键与来源约束保证计数不会混入父片或其他版本。
    """
    op.execute("""
        CREATE FUNCTION guard_index_generation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP='INSERT' THEN
                IF NEW.state<>'BUILDING' OR NOT EXISTS(
                    SELECT 1 FROM chunk_set c JOIN document d
                        ON (d.tenant_id,d.project_id,d.id)=(c.tenant_id,c.project_id,c.document_id)
                    WHERE c.id=NEW.chunk_set_id AND c.child_count=NEW.expected_count
                        AND d.space_id=NEW.knowledge_space_id AND d.deleted_at IS NULL
                ) THEN
                    RAISE EXCEPTION 'invalid generation origin' USING ERRCODE='23514';
                END IF;
            ELSIF NEW.revision<>OLD.revision+1 OR NEW.state='BUILDING'
                OR (to_jsonb(NEW)-ARRAY['revision','state','actual_count',
                        'verification_ref','verification']) IS DISTINCT FROM
                   (to_jsonb(OLD)-ARRAY['revision','state','actual_count',
                        'verification_ref','verification']) THEN
                RAISE EXCEPTION 'invalid generation revision' USING ERRCODE='23514';
            END IF;
            IF NEW.state='VERIFIED' AND NEW.expected_count<>(
                SELECT count(*) FROM projection_delivery
                WHERE generation_id=NEW.id AND state='DELIVERED'
            ) THEN
                RAISE EXCEPTION 'incomplete projection' USING ERRCODE='23514';
            END IF;
            IF NEW.state='VERIFIED' AND OLD.state<>'VERIFIED' THEN
                -- 已回执的复用批次和最终核验不一定在同一事务。按构建顺序锁住
                -- 所有实际依赖的上游代际，防止投递结束后旧代际失效却仍首次放行。
                PERFORM g.id FROM index_generation g
                WHERE g.id IN (
                    SELECT p.reused_from FROM projection_delivery p
                    WHERE p.generation_id=NEW.id AND p.reused_from IS NOT NULL
                ) ORDER BY g.build_order FOR SHARE;
                IF EXISTS(
                    SELECT 1 FROM projection_delivery p JOIN index_generation g
                        ON g.id=p.reused_from
                    WHERE p.generation_id=NEW.id AND g.state<>'VERIFIED'
                ) THEN
                    RAISE EXCEPTION 'invalidated reuse origin' USING ERRCODE='23514';
                END IF;
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER index_generation_guard BEFORE INSERT OR UPDATE ON index_generation
        FOR EACH ROW EXECUTE FUNCTION guard_index_generation()
    """)


def _delivery_guard() -> None:
    """复核来源、维度和状态变迁，禁止迟到工作覆盖已核验的向量。

    使用写入后的行级触发器，冲突且未插入的幂等意图不会再次执行状态变更。
    获取代际共享锁使投递与核验串行。复用必须同时通过上层实时权限检查。
    """
    op.execute("""
        CREATE FUNCTION guard_projection_delivery() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            target index_generation%ROWTYPE;
            dims integer;
        BEGIN
            SELECT * INTO STRICT target FROM index_generation
                WHERE id=NEW.generation_id FOR SHARE;
            SELECT (config->>'dimensions')::integer INTO STRICT dims
                FROM embedding_space WHERE id=target.space_id;
            IF target.state='VERIFIED' OR octet_length(NEW.vector)<>4*dims THEN
                RAISE EXCEPTION 'invalid projection target' USING ERRCODE='23514';
            END IF;
            IF TG_OP='UPDATE' THEN
                IF (NEW.generation_id,NEW.chunk_set_id,NEW.chunk_id,NEW.point_id,NEW.parent_id,
                        NEW.ordinal,NEW.kind,NEW.batch_id,NEW.content_hash,NEW.input_hash,
                        NEW.reused_from,NEW.lexemes,NEW.created_at) IS DISTINCT FROM
                   (OLD.generation_id,OLD.chunk_set_id,OLD.chunk_id,OLD.point_id,OLD.parent_id,
                        OLD.ordinal,OLD.kind,OLD.batch_id,OLD.content_hash,OLD.input_hash,
                        OLD.reused_from,OLD.lexemes,OLD.created_at)
                    OR NOT ((OLD.state='REQUESTED' AND NEW.state='EMBEDDED')
                        OR (OLD.state='EMBEDDED' AND NEW.state='DELIVERED'
                            AND NEW.vector=OLD.vector AND NEW.vector_hash=OLD.vector_hash)) THEN
                    RAISE EXCEPTION 'invalid projection transition' USING ERRCODE='23514';
                END IF;
                IF NEW.reused_from IS NULL THEN
                    RETURN NEW;
                END IF;
            ELSIF NOT EXISTS(
                SELECT 1 FROM chunk c
                WHERE c.chunk_set_id=NEW.chunk_set_id AND c.chunk_id=NEW.chunk_id
                    AND c.parent_id=NEW.parent_id AND c.ordinal=NEW.ordinal
                    AND c.content_hash=NEW.content_hash
            ) THEN
                RAISE EXCEPTION 'invalid projection source' USING ERRCODE='23514';
            END IF;
            IF NEW.state='REQUESTED' THEN
                RETURN NEW;
            END IF;
            IF (TG_OP='INSERT' AND NEW.state<>'EMBEDDED') OR NOT EXISTS(
                SELECT 1 FROM projection_delivery p JOIN index_generation g
                    ON p.generation_id=g.id
                WHERE g.id=NEW.reused_from AND g.chunk_set_id=target.chunk_set_id
                    AND g.space_id=target.space_id AND g.build_order<target.build_order
                    AND g.state='VERIFIED' AND p.state='DELIVERED' AND p.chunk_id=NEW.chunk_id
                    AND p.input_hash=NEW.input_hash AND p.vector=NEW.vector FOR SHARE OF g
            ) THEN
                RAISE EXCEPTION 'invalid vector reuse' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER projection_delivery_guard AFTER INSERT OR UPDATE ON projection_delivery
        FOR EACH ROW EXECUTE FUNCTION guard_projection_delivery()
    """)


def _binding_guards() -> None:
    """限制活动代际只能向较新且已通过核验的构建推进。

    激活端口先写绑定，随后知识目录保存代际和签核引用。延迟约束在提交前
    才比对两方最终值，防止只更新索引指针就对外发布或绕过目录状态。
    """
    op.execute("""
        CREATE FUNCTION guard_generation_binding() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            next_order bigint;
        BEGIN
            SELECT build_order INTO next_order FROM index_generation
            WHERE id=NEW.generation_id AND state='VERIFIED' FOR SHARE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'unverified generation' USING ERRCODE='23514';
            END IF;
            IF TG_OP='INSERT' THEN
                IF NEW.revision<>1 THEN
                    RAISE EXCEPTION 'invalid initial binding' USING ERRCODE='23514';
                END IF;
            ELSIF NEW.revision<>OLD.revision+1
                OR (NEW.tenant_id,NEW.project_id,NEW.document_id,NEW.version_id)
                   IS DISTINCT FROM (OLD.tenant_id,OLD.project_id,OLD.document_id,OLD.version_id)
                OR next_order<=(SELECT build_order FROM index_generation WHERE id=OLD.generation_id)
            THEN
                RAISE EXCEPTION 'stale generation binding' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER generation_binding_guard BEFORE INSERT OR UPDATE ON generation_binding
        FOR EACH ROW EXECUTE FUNCTION guard_generation_binding()
    """)
    op.execute("""
        CREATE FUNCTION require_catalog_generation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS(
                SELECT 1 FROM document_version v JOIN index_generation g
                    ON v.generation_id=g.id AND v.classification=g.classification
                WHERE v.tenant_id=NEW.tenant_id AND v.project_id=NEW.project_id
                    AND v.document_id=NEW.document_id AND v.id=NEW.version_id
                    AND v.generation_id=NEW.generation_id AND v.approval_id=NEW.approval_id
                    AND v.state='PUBLISHED' AND v.retain_until>clock_timestamp()
                    AND g.state='VERIFIED'
            ) THEN
                RAISE EXCEPTION 'unpublished generation binding' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE CONSTRAINT TRIGGER generation_binding_catalog
        AFTER INSERT OR UPDATE ON generation_binding DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION require_catalog_generation()
    """)


def _version_guard(*, allow_switch: bool) -> None:
    """在 0011 原版不可变规则上有条件开放代际切换。

    未接入本代际表的外部发布端口仍可从 READY 首发。凡已登记的代际、
    已有本地绑定或二次发布，必须精确命中当前版本的活动绑定和审批。
    回退时完整移除新增分支，恢复原触发器的状态转换约束。
    """
    # 下列片段仅由本迁移的固定布尔参数选择，不拼接客户端输入。
    switch = ""
    validate = ""
    if allow_switch:
        switch = """
            OR (OLD.state='PUBLISHED' AND NEW.state='PUBLISHED'
                AND NEW.generation_id IS DISTINCT FROM OLD.generation_id)
        """
        validate = """
            IF NEW.state='PUBLISHED' AND (
                OLD.state='PUBLISHED'
                OR EXISTS(SELECT 1 FROM index_generation WHERE id=NEW.generation_id)
                OR EXISTS(
                    SELECT 1 FROM generation_binding
                    WHERE tenant_id=NEW.tenant_id AND project_id=NEW.project_id
                        AND document_id=NEW.document_id AND version_id=NEW.id
                )
            ) AND NOT EXISTS(
                SELECT 1 FROM generation_binding b JOIN index_generation g
                    ON b.generation_id=g.id
                WHERE b.tenant_id=NEW.tenant_id AND b.project_id=NEW.project_id
                    AND b.document_id=NEW.document_id AND b.version_id=NEW.id
                    AND b.generation_id=NEW.generation_id AND b.approval_id=NEW.approval_id
                    AND g.classification=NEW.classification AND g.state='VERIFIED'
            ) THEN
                RAISE EXCEPTION 'invalid catalog generation' USING ERRCODE='23514';
            END IF;
        """
    op.execute(f"""
        CREATE OR REPLACE FUNCTION guard_knowledge_version()
        RETURNS trigger LANGUAGE plpgsql AS $$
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
                    {switch}
                    OR (OLD.state IN ('QUARANTINED','READY','PUBLISHED') AND NEW.state='REVOKED')
                    OR (OLD.state<>'DELETED' AND NEW.state='DELETED'))
               OR (NEW.state<>'READY' AND (NEW.scan_id,NEW.classification)
                    IS DISTINCT FROM (OLD.scan_id,OLD.classification))
               OR (NEW.state<>'PUBLISHED' AND (NEW.generation_id,NEW.approval_id)
                    IS DISTINCT FROM (OLD.generation_id,OLD.approval_id)) THEN
                RAISE EXCEPTION 'invalid version transition' USING ERRCODE='23514';
            END IF;
            {validate}
            RETURN NEW;
        END $$
    """)


def upgrade() -> None:
    """增加代际及投影表，并在同一迁移事务内启用发布约束。

    不重建目录或回填历史向量。现有发布服务切换前应评估目录写锁等待。
    """
    _generation_tables()
    _projection_tables()
    _generation_guard()
    _delivery_guard()
    _binding_guards()
    _version_guard(allow_switch=True)


def downgrade() -> None:
    """仅允许在四张新增表均为空时恢复旧版发布规则。

    先锁定原版及整个代际依赖链再检查。任何已登记配置、投递或索引都应走
    经批准的保全流程，不能依赖降级脚本删除仍可追溯的业务事实。
    """
    op.execute("""
        LOCK TABLE document_version, embedding_space, index_generation,
            projection_delivery, generation_binding IN ACCESS EXCLUSIVE MODE
    """)
    op.execute("""
        DO $$ BEGIN
            IF EXISTS(SELECT 1 FROM embedding_space) OR EXISTS(SELECT 1 FROM index_generation)
                OR EXISTS(SELECT 1 FROM projection_delivery)
                OR EXISTS(SELECT 1 FROM generation_binding) THEN
                RAISE EXCEPTION 'index generations require explicit archival';
            END IF;
        END $$
    """)
    _version_guard(allow_switch=False)
    op.drop_table("generation_binding")
    op.execute("DROP FUNCTION require_catalog_generation()")
    op.execute("DROP FUNCTION guard_generation_binding()")
    op.drop_table("projection_delivery")
    op.execute("DROP FUNCTION guard_projection_delivery()")
    op.drop_table("index_generation")
    op.execute("DROP FUNCTION guard_index_generation()")
    op.drop_table("embedding_space")
