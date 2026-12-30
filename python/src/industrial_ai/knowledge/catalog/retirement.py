"""目录终态与原件处置的主库记录。

撤销或整份删除与墓碑、事件同事务。原件处置独立提交意图和结果，
存储无法提供明确结果时必须保留未完成意图，禁止再次分配不同处置号。
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4, uuid5

from sqlalchemy import Connection, RowMapping, text
from sqlalchemy.orm import Session

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import OutboxRelay
from industrial_ai.knowledge.catalog.contracts import State
from industrial_ai.knowledge.catalog.spaces import denied


@dataclass(frozen=True, slots=True)
class RetiredVersion:
    """已撤销或删除原版的最小定位信息。

    修订号对应发生终态变更的文档修订。同一原版先撤销后删除时只可用后者清理。
    """

    tombstone_id: UUID
    tenant_id: UUID
    project_id: UUID
    space_id: UUID
    document_id: UUID
    version_id: UUID
    revision: int
    state: str
    recorded_at: datetime


# 审批端口须在同一连接锁定合法保留、引用与外部依赖的判断依据，并按
# 版本、墓碑和实际操作人返回仍有效的批准号。缺少明确批准一律阻断。
type DisposalApproval = Callable[[Connection, RetiredVersion, UUID], UUID | None]


@dataclass(frozen=True, slots=True)
class Disposal:
    """主库锁下核对的单次处置凭证。

    意图与结果不包含原件内容或存储路径，原始摘要仅在执行处置时临时读取。
    """

    receipt: UUID
    blob_id: UUID
    approval_id: UUID
    completed: bool


def record_retirements(
    conn: Connection,
    tenant: UUID,
    project: UUID,
    document: UUID,
    versions: Sequence[UUID],
    revision: int,
    state: State,
    actor: UUID,
    trace: UUID,
) -> None:
    """为本次状态迁移实际涉及的每个原版追加独立投递。

    聚合号为不可变原版，版本号按文档修订递增。新删除覆盖旧撤销的投影需求，
    不覆盖旧墓碑。事件摘要不含文件名、字节摘要、原文或批准凭据。
    """
    if not versions or state not in (State.REVOKED, State.DELETED):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "原版终态变更为空或无效")
    with Session(bind=conn, join_transaction_mode="rollback_only") as session:
        for version in versions:
            tombstone = uuid5(version, f"knowledge.retired/{revision}")
            conn.execute(
                text("""
                INSERT INTO projection_tombstone(id,tenant_id,project_id,document_id,version_id,
                    revision,state,actor_id,trace_id)
                VALUES(:id,:tenant,:project,:doc,:version,:revision,:state,:actor,:trace)
            """),
                dict(
                    id=tombstone,
                    tenant=tenant,
                    project=project,
                    doc=document,
                    version=version,
                    revision=revision,
                    state=state.value,
                    actor=actor,
                    trace=trace,
                ),
            )
            OutboxRelay.enqueue(
                session,
                tenant,
                str(tombstone),
                "projection_tombstone",
                version,
                revision,
                "knowledge.retired",
                {
                    "tombstone_id": str(tombstone),
                    "version_id": str(version),
                    "revision": revision,
                    "state": state.value,
                },
                "knowledge",
            )
        session.commit()


def locate_retirement(
    conn: Connection, tenant: UUID, project: UUID, tombstone: UUID
) -> RetiredVersion:
    """按可信项目和租户定位原版，不能凭墓碑号取得数据或许可。

    墓碑只追加。调用方须另行锁住文档并复核最新终态与实时权限。
    """
    row = (
        conn.execute(
            text("""
        SELECT t.id AS tombstone_id,t.tenant_id,t.project_id,d.space_id,t.document_id,
            t.version_id,t.revision,t.state,t.recorded_at
        FROM projection_tombstone t JOIN document d
          ON (d.tenant_id,d.project_id,d.id)=(t.tenant_id,t.project_id,t.document_id)
        WHERE t.tenant_id=:tenant AND t.project_id=:project AND t.id=:tombstone
    """),
            dict(tenant=tenant, project=project, tombstone=tombstone),
        )
        .mappings()
        .first()
    )
    if row is None:
        raise denied()
    return RetiredVersion(**row)


def require_latest(conn: Connection, retired: RetiredVersion, row: RowMapping) -> None:
    """要求当前状态、墓碑和已锁定文档仍然相符。

    撤销后可以上传其他版本，不能因无关修订跳过旧版清理。整份删除后
    不再接受任何文档修订，且原版墓碑必须精确对应删除时的文档修订。
    """
    latest = conn.scalar(
        text("""
        SELECT t.id FROM projection_tombstone t JOIN document d ON d.id=t.document_id
        WHERE t.version_id=:version AND t.document_id=:doc
          AND t.tenant_id=:tenant AND t.project_id=:project
          AND (d.deleted_at IS NOT NULL)=(:state='DELETED')
        ORDER BY t.revision DESC LIMIT 1
    """),
        dict(
            tenant=retired.tenant_id,
            project=retired.project_id,
            doc=retired.document_id,
            version=retired.version_id,
            state=retired.state,
        ),
    )
    if (
        latest != retired.tombstone_id
        or retired.state not in (State.REVOKED, State.DELETED)
        or row["state"] != retired.state
        or row["space_id"] != retired.space_id
        or row["revision"] < retired.revision
        or (retired.state == State.DELETED and row["revision"] != retired.revision)
    ):
        raise DomainError(ErrorCode.STALE_FENCE, "墓碑与当前目录状态不一致")


def disposal_approval(
    conn: Connection, retired: RetiredVersion, actor: UUID, authorize: DisposalApproval
) -> UUID:
    """每次副作用前核验跨模块依赖与真实审批。

    依赖服务异常不能解释为无引用，批准标识只能来自当前受信端口。
    """
    if retired.state != State.DELETED:
        raise DomainError(ErrorCode.DATA_RESTRICTED, "撤销不允许处置原件")
    try:
        approval = authorize(conn, retired, actor)
    except DomainError:
        raise
    except Exception:
        raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "处置授权服务不可用") from None
    if not isinstance(approval, UUID) or not approval.int:
        raise DomainError(ErrorCode.APPROVAL_REQUIRED, "缺少原件处置授权")
    return approval


def prepare_disposal(
    conn: Connection, retired: RetiredVersion, actor: UUID, trace: UUID, approval: UUID
) -> Disposal:
    """保留期已过且无其他原版引用后方可登记处置意图。

    已有意图必须重用同一批准、主体和处置编号。主库提交前不得触及原件。
    """
    blob = conn.scalar(
        text("""
        SELECT v.blob_id FROM document_version v
        WHERE v.id=:version AND v.document_id=:doc AND v.tenant_id=:tenant
          AND v.project_id=:project AND v.state='DELETED' AND v.retain_until<=clock_timestamp()
          AND NOT EXISTS (
              SELECT 1 FROM document_version other
              WHERE other.blob_id=v.blob_id AND other.id<>v.id
          )
        FOR UPDATE OF v
    """),
        dict(
            tenant=retired.tenant_id,
            project=retired.project_id,
            doc=retired.document_id,
            version=retired.version_id,
        ),
    )
    if blob is None:
        raise DomainError(ErrorCode.DATA_RESTRICTED, "原件仍在保留或存在依赖")
    params = dict(
        receipt=uuid4(),
        tenant=retired.tenant_id,
        project=retired.project_id,
        tombstone=retired.tombstone_id,
        blob=blob,
        actor=actor,
        trace=trace,
        approval=approval,
    )
    conn.execute(
        text("""
        INSERT INTO document_blob_retirement(id,tenant_id,project_id,tombstone_id,blob_id,
            actor_id,trace_id,approval_id)
        VALUES(:receipt,:tenant,:project,:tombstone,:blob,:actor,:trace,:approval)
        ON CONFLICT(tombstone_id) DO NOTHING
    """),
        params,
    )
    row = conn.execute(
        text("""
        SELECT id,completed_at FROM document_blob_retirement
        WHERE tenant_id=:tenant AND project_id=:project AND tombstone_id=:tombstone
          AND blob_id=:blob AND actor_id=:actor AND approval_id=:approval FOR UPDATE
    """),
        params,
    ).first()
    if row is None:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "处置意图已绑定不同授权")
    return Disposal(row.id, blob, approval, row.completed_at is not None)


def finish_disposal(conn: Connection, disposal: Disposal, trace: UUID) -> None:
    """只有在存储明确确认处置后才追加一次完成信息。

    事务失败仍保留原意图，后续凭同一处置号和存储标记重新核对。
    """
    if disposal.completed:
        return
    saved = conn.scalar(
        text("""
        UPDATE document_blob_retirement
        SET completed_at=clock_timestamp(),completion_trace_id=:trace
        WHERE id=:receipt AND blob_id=:blob AND approval_id=:approval
          AND completed_at IS NULL RETURNING id
    """),
        dict(
            receipt=disposal.receipt,
            blob=disposal.blob_id,
            approval=disposal.approval_id,
            trace=trace,
        ),
    )
    if saved != disposal.receipt:
        raise DomainError(ErrorCode.STALE_FENCE, "原件处置回执已失效")
