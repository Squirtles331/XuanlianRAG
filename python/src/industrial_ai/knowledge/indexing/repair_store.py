"""保存每次扫描的主库高水位、游标、差异和操作回执。

修复事件只定位已封存清单，不包含正文或向量，不产生另一套任务调度。
每个动作由扫描号和点号唯一确定，主库登记与游标更新使用同一连接。
"""

from datetime import datetime, timedelta
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import OutboxRelay, payload_hash_of
from industrial_ai.knowledge.indexing.contracts import (
    Classification,
    IndexGeneration,
    IndexOrigin,
    Reconciliation,
)
from industrial_ai.knowledge.indexing.repository import record_report


class Scan(BaseModel):
    """一个代际的一轮可续扫记录，初扫和修复后复查分别计数。

    高水位是首次登记时的代际修订。只有本次封存核验报告才能推进
    generation_revision，任何其他写入都使尚未完成的操作失效。
    """

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    id: UUID
    tenant_id: UUID
    project_id: UUID
    document_id: UUID
    version_id: UUID
    generation_id: UUID
    chunk_set_id: UUID
    classification: Classification
    knowledge_space_id: UUID
    request_id: UUID
    actor_id: UUID
    tombstone_id: UUID | None
    document_revision: int
    high_water: int
    generation_revision: int
    revision: int
    phase: str
    cycle: int
    source_after: int
    target_after: UUID | None
    source_pages: int
    target_pages: int
    target_count: int
    report: Reconciliation | None
    final_report: Reconciliation | None
    event_id: UUID | None
    not_before: datetime | None
    finished_at: datetime | None
    completed_count: int
    due: bool

    def origin(self) -> IndexOrigin:
        """以主库代际和原版共同限定此次清扫范围。

        不接受事件载荷中额外给出的租户、分类、知识库或切片集合。
        """
        return IndexOrigin(**{k: getattr(self, k) for k in IndexOrigin.model_fields})


class Difference(BaseModel):
    """已封存的一项差异，只有完成回执可以在封存后补充。

    缺失点没有目标摘要，孤儿点没有源摘要，撤销清理不依赖原向量仍然可用。
    """

    model_config = ConfigDict(frozen=True)
    point_id: UUID
    chunk_id: UUID
    source_hash: str | None
    observed_hash: str | None
    action: str


def _receipt(conn: Connection, saved: object, expected: UUID) -> None:
    """要求修订条件和当前事务同时有效。

    未更新任何行时不能沿用调用方的旧快照继续操作。
    """
    if not conn.in_transaction() or saved != expected:
        raise DomainError(ErrorCode.STALE_FENCE, "对账游标修订已失效")


def load(conn: Connection, scan_id: UUID) -> Scan:
    """按调用者已锁定的代际读取游标和已完成明细数。

    是否达到延迟窗口由主库时钟决定，不接受工作进程的本地时间。
    """
    row = (
        conn.execute(
            text("""
        SELECT r.*,g.chunk_set_id,g.classification,g.knowledge_space_id,
          (r.phase='PENDING' AND coalesce(r.not_before<=clock_timestamp(),false)) AS due,
          (SELECT count(*) FROM reconcile_item i WHERE i.scan_id=r.id AND i.cycle=0
              AND i.completed_at IS NOT NULL) AS completed_count
        FROM reconcile_cursor r JOIN index_generation g ON g.id=r.generation_id
        WHERE r.id=:scan FOR UPDATE OF r
    """),
            dict(scan=scan_id),
        )
        .mappings()
        .first()
    )
    if row is None:
        raise DomainError(ErrorCode.NO_EVIDENCE, "无可用对账记录")
    return Scan.model_validate(row)


def begin(
    conn: Connection,
    generation: IndexGeneration,
    request_id: UUID,
    actor: UUID,
    trace: UUID,
    document_revision: int,
    tombstone: UUID | None,
) -> Scan:
    """把稳定请求固定到真实文档修订和不可变代际，重试复用原游标。

    同一请求不能转换主体或改为清理操作。旧任务不能借重试重新选择高水位。
    """
    if not request_id.int:
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "必须指定对账请求号")
    scan_id = uuid5(generation.generation_id, f"scan/{request_id}")
    conn.execute(
        text("""
        INSERT INTO reconcile_cursor(id,tenant_id,project_id,document_id,version_id,
            generation_id,request_id,actor_id,trace_id,tombstone_id,document_revision,
            high_water,generation_revision)
        VALUES(:scan,:tenant,:project,:doc,:version,:generation,:request,:actor,:trace,
            :tomb,:doc_revision,:revision,:revision)
        ON CONFLICT(id) DO NOTHING
    """),
        dict(
            scan=scan_id,
            tenant=generation.tenant_id,
            project=generation.project_id,
            doc=generation.document_id,
            version=generation.version_id,
            generation=generation.generation_id,
            request=request_id,
            actor=actor,
            trace=trace,
            tomb=tombstone,
            doc_revision=document_revision,
            revision=generation.revision,
        ),
    )
    scan = load(conn, scan_id)
    if (scan.actor_id, scan.tombstone_id, scan.generation_id, scan.request_id) != (
        actor,
        tombstone,
        generation.generation_id,
        request_id,
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "对账请求的授权范围冲突")
    return scan


def advance_source(conn: Connection, scan: Scan, after: int, total: int) -> None:
    """保存完整来源页，将最后一页的提交作为目标侧扫描的前置。

    两边采用各自的排序键，主库序号绝不作为目标点号使用。
    """
    saved = conn.scalar(
        text("""
        UPDATE reconcile_cursor SET source_after=:last,source_pages=source_pages+1,
          phase=:phase,revision=revision+1
        WHERE id=:id AND revision=:revision AND phase='SOURCE' RETURNING id
    """),
        dict(
            id=scan.id,
            revision=scan.revision,
            last=after,
            phase="TARGET" if after == total else "SOURCE",
        ),
    )
    _receipt(conn, saved, scan.id)


def _summary(conn: Connection, scan: Scan, actual: int) -> Reconciliation:
    """只对完整的一次扫描计算分母、目标可见性和方向性差异。

    墓碑要求的远端数量是零。此时主库原版子片数量另见 source_after，
    尚需清理的有效来源点与无来源孤儿分别记录。
    """
    row = conn.execute(
        text("""
        SELECT count(ordinal) AS input_count,count(observed_hash) AS seen,
            count(*) FILTER(WHERE action='MATCH') AS matched,
            count(*) FILTER(WHERE action='MISSING') AS missing,
            count(*) FILTER(WHERE action='ORPHAN') AS orphans,
            count(*) FILTER(WHERE action IN ('DRIFT','REMOVE')) AS drift,
            count(*) FILTER(WHERE sampled) AS probes,count(*) FILTER(WHERE failed) AS failed,
            (SELECT greatest(0,
                floor(extract(epoch FROM clock_timestamp()-pass_started_at)*1000))::bigint
                FROM reconcile_cursor WHERE id=:scan) AS elapsed
        FROM reconcile_item WHERE scan_id=:scan AND cycle=:cycle
    """),
        dict(scan=scan.id, cycle=scan.cycle),
    ).one()
    if row.input_count != scan.source_after or row.seen != actual:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "扫描分母与持久页不一致")
    return Reconciliation(
        generation_id=scan.generation_id,
        expected_count=0 if scan.tombstone_id else row.input_count,
        actual_count=actual,
        matched_count=row.matched,
        missing_count=row.missing,
        orphan_count=row.orphans,
        mismatch_count=row.drift,
        duplicate_count=0,
        source_pages=scan.source_pages,
        target_pages=scan.target_pages + 1,
        samples_checked=row.probes,
        sample_failures=row.failed,
        elapsed_ms=row.elapsed,
    )


def _payload(scan: Scan, report: Reconciliation) -> dict[str, object]:
    """发件箱摘要绑定第一次观察和权威版本，不受重放次数影响。

    工作进程不能通过变更事件参数来指定某个向量或替换墓碑。
    """
    return dict(
        scan_id=str(scan.id),
        generation_id=str(scan.generation_id),
        document_revision=scan.document_revision,
        high_water=scan.high_water,
        tombstone_id=str(scan.tombstone_id) if scan.tombstone_id else None,
        report=report.model_dump(mode="json"),
    )


def advance_target(
    conn: Connection,
    generation: IndexGeneration,
    scan: Scan,
    next_cursor: UUID | None,
    count: int,
    delay: timedelta,
) -> None:
    """只有两侧完成且主库修订仍有效时才封存报告并登记修复事件。

    初扫发现漂移会先使在用代际失效。复查失败只保留阻断报告，不生成
    无界重试链。下一轮清扫必须使用新的请求号和当时的真实版本。
    """
    actual = scan.target_count + count
    if (
        actual > 40000
        or scan.target_pages >= 40000
        or (
            next_cursor is not None
            and (count == 0 or (scan.target_after is not None and next_cursor <= scan.target_after))
        )
    ):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "对账页超限或游标未推进")
    base = dict(id=scan.id, revision=scan.revision, total=actual)
    if next_cursor is not None:
        saved = conn.scalar(
            text("""
            UPDATE reconcile_cursor SET target_after=:after,target_pages=target_pages+1,
              target_count=:total,revision=revision+1 WHERE id=:id AND revision=:revision
              AND phase='TARGET' RETURNING id
        """),
            dict(**base, after=next_cursor),
        )
        _receipt(conn, saved, scan.id)
        return
    report = _summary(conn, scan, actual)
    retired = scan.tombstone_id is not None
    current = generation if retired else record_report(conn, generation, report)
    passed = actual == 0 if retired else report.passed
    actionable = report.missing_count + report.orphan_count + report.mismatch_count
    pending = not passed and scan.cycle == 0 and actionable > 0
    phase = "DONE" if passed else ("PENDING" if pending else "BLOCKED")
    event = uuid5(scan.id, "repair") if pending else scan.event_id
    wait = delay if not retired and report.orphan_count else timedelta(0)
    saved = conn.scalar(
        text("""
        UPDATE reconcile_cursor SET target_after=NULL,target_pages=target_pages+1,
            target_count=:total,revision=revision+1,generation_revision=:generation_revision,
            phase=:phase,event_id=:event,
            report=CASE WHEN cycle=0 THEN CAST(:report AS jsonb) ELSE report END,
            final_report=CASE WHEN cycle=1 THEN CAST(:report AS jsonb) ELSE final_report END,
            not_before=CASE WHEN :pending THEN clock_timestamp()+CAST(:wait AS interval)
                ELSE not_before END,
            finished_at=CASE WHEN :pending THEN NULL ELSE clock_timestamp() END
        WHERE id=:id AND revision=:revision AND phase='TARGET' RETURNING id
    """),
        dict(
            **base,
            generation_revision=current.revision,
            phase=phase,
            report=report.model_dump_json(),
            event=event,
            pending=pending,
            wait=wait,
        ),
    )
    _receipt(conn, saved, scan.id)
    if pending:
        # 由同一主库时间控制首次领取和实际执行。避免提前派发后仅靠
        # 工作进程反复重试等待观察期，重复投递仍由消费端再次核对时刻。
        not_before = conn.scalar(text("SELECT not_before FROM reconcile_cursor WHERE id=:id"), base)
        if not isinstance(not_before, datetime):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "缺少处置窗口")
        with Session(bind=conn, join_transaction_mode="rollback_only") as session:
            OutboxRelay.enqueue(
                session,
                scan.tenant_id,
                str(event),
                "index_repair",
                scan.id,
                1,
                "knowledge.index_repair",
                _payload(scan, report),
                "knowledge",
                not_before=not_before,
            )
            session.commit()


def resolve_event(
    conn: Connection, event_id: UUID, tenant: UUID, project: UUID, actor: UUID
) -> Scan:
    """从真实投递和封存报告还原工作定位，重算不可变事件摘要。

    此查询不取得执行权。实际操作须在目录授权和代际锁下重新读取游标。
    """
    row = (
        conn.execute(
            text("""
        SELECT r.*,g.chunk_set_id,g.classification,g.knowledge_space_id,
               e.payload_hash,false AS due,0 AS completed_count
        FROM outbox_event e
        JOIN outbox_delivery d ON d.tenant_id=e.tenant_id AND d.event_id=e.event_id
        JOIN reconcile_cursor r ON r.id=e.aggregate_id AND r.tenant_id=e.tenant_id
        JOIN index_generation g ON g.id=r.generation_id
        WHERE e.tenant_id=:tenant AND e.event_id=:event AND d.target='knowledge'
          AND e.aggregate_type='index_repair' AND e.aggregate_version=1
          AND e.operation='knowledge.index_repair' AND r.project_id=:project AND r.actor_id=:actor
    """),
            dict(tenant=tenant, project=project, actor=actor, event=str(event_id)),
        )
        .mappings()
        .first()
    )
    if row is None:
        raise DomainError(ErrorCode.ACL_DENIED, "无可用修复事件")
    scan = Scan.model_validate(row)
    if (
        scan.event_id != event_id
        or scan.report is None
        or (payload_hash_of(_payload(scan, scan.report)) != row["payload_hash"])
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "修复事件与主库报告冲突")
    return scan


def pending_items(conn: Connection, scan: Scan, limit: int) -> tuple[Difference, ...]:
    """按固定次序先补写再清理，每次只读取尚无完成回执的点。

    明细与动作均取自第一次完整扫描，重试不能把目标端新出现的点混入原计划。
    """
    rows = conn.execute(
        text("""
        SELECT point_id,chunk_id,source_hash,observed_hash,action FROM reconcile_item
        WHERE scan_id=:scan AND cycle=0 AND completed_at IS NULL
          AND action IN ('MISSING','DRIFT','ORPHAN','REMOVE')
        ORDER BY CASE WHEN action IN ('MISSING','DRIFT') THEN 0 ELSE 1 END,point_id LIMIT :size
    """),
        dict(scan=scan.id, size=limit),
    ).mappings()
    return tuple(Difference.model_validate(r) for r in rows)


def complete(
    conn: Connection, scan: Scan, items: tuple[Difference, ...], approval: UUID, trace: UUID
) -> None:
    """仅在目标回读确认且权限再次有效时登记完成，不能用发送成功代替。

    部分回执不提交。重放仍从冻结的动作和目标实际状态决定是否需要发送。
    """
    keys = [item.point_id for item in items]
    changed = conn.scalars(
        text("""
        UPDATE reconcile_item
        SET completed_at=clock_timestamp(),approval_id=:approval,trace_id=:trace
        WHERE scan_id=:scan AND cycle=0 AND point_id=ANY(:points) AND completed_at IS NULL
        RETURNING point_id
    """),
        dict(scan=scan.id, points=keys, approval=approval, trace=trace),
    )
    if set(changed) != set(keys):
        raise DomainError(ErrorCode.STALE_FENCE, "修复回执不完整")


def rescan(conn: Connection, scan: Scan) -> None:
    """全部差异均有回执后从头复查，保留第一次扫描的每条明细。

    再次从源侧开始，防止中途新增的低点号被上次的目标游标跳过。
    """
    if scan.report is None or scan.completed_count != (
        scan.report.missing_count + scan.report.orphan_count + scan.report.mismatch_count
    ):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "修复回执未覆盖全部差异")
    saved = conn.scalar(
        text("""
        UPDATE reconcile_cursor SET revision=revision+1,phase='SOURCE',cycle=1,
          source_after=0,target_after=NULL,source_pages=0,target_pages=0,target_count=0,
          pass_started_at=clock_timestamp()
        WHERE id=:id AND revision=:revision AND phase='PENDING' RETURNING id
    """),
        dict(id=scan.id, revision=scan.revision),
    )
    _receipt(conn, saved, scan.id)
