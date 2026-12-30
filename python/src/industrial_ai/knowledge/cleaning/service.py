"""清洗工作单元和受权复核服务。

目录提供已授权事务与解析修订。转换在事务外完成，提交时复核原版与主体。
清洗状态独立于索引及发布，异常处置只生成新的审计事实。
"""

import re
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from industrial_ai.contracts.document import DocumentIR
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import OutboxRelay, payload_hash_of
from industrial_ai.knowledge.cleaning.contracts import (
    RULE_VERSION,
    CleanIR,
    Decision,
    FieldComparison,
    QualityReport,
    ReviewCommand,
)
from industrial_ai.knowledge.cleaning.records import digest
from industrial_ai.knowledge.cleaning.rules import Checkpoint
from industrial_ai.knowledge.cleaning.transform import transform

type CleanSource = Callable[
    [UUID, UUID, str], AbstractContextManager[tuple[Connection, DocumentIR, UUID, UUID]]
]


def _scope(doc: DocumentIR) -> dict[str, UUID | str]:
    """只用已授权的上游修订确定范围。

    不按文件摘要查找其他资料，不允许跨版本复用。
    """
    return dict(
        tenant=doc.tenant_id,
        project=doc.project_id,
        doc=doc.document_id,
        version=doc.version_id,
        parse=doc.parse_id,
        rule=RULE_VERSION,
    )


def _lookup(conn: Connection, doc: DocumentIR) -> CleanIR | None:
    """验证主库修订与解析原版及计算结果一致。

    读取时同样重建转换日志，损坏记录必须显式恢复，禁止用重算结果覆盖。
    """
    row = conn.execute(
        text("""
        SELECT id,parse_digest,result_digest,clean_ir FROM clean_revision
        WHERE tenant_id=:tenant AND project_id=:project AND document_id=:doc
          AND version_id=:version AND parse_id=:parse AND rule_version=:rule
    """),
        _scope(doc),
    ).first()
    if row is None:
        return None
    try:
        ir = CleanIR.model_validate(row.clean_ir)
    except ValidationError:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "清洗记录校验失败") from None
    if (
        ir.clean_id != row.id
        or ir.parse_digest != row.parse_digest
        or ir.parse_digest != digest(doc.model_dump_json())
        or digest(ir.model_dump_json()) != row.result_digest
    ):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "清洗结果与输入不匹配")
    return ir


def _required(conn: Connection, doc: DocumentIR) -> CleanIR:
    """只允许引用已有清洗结果，不因查询触发清洗。

    缺失与损坏分别处理，质量界面不得把缺失视作通过。
    """
    ir = _lookup(conn, doc)
    if ir is None:
        raise DomainError(ErrorCode.NO_EVIDENCE, "此版本尚无清洗修订")
    return ir


def _enqueue(conn: Connection, ir: CleanIR, operation: str, review: UUID | None = None) -> None:
    """登记只含不可变引用的事件，消息缺失时与业务事务一起回滚。

    处置事件单独使用复核编号，不能让人工作业重发首次清洗事件。
    """
    with Session(bind=conn, join_transaction_mode="rollback_only") as session:
        OutboxRelay.enqueue(
            session,
            ir.tenant_id,
            str(uuid4()),
            "clean_review" if review else "clean_revision",
            review or ir.clean_id,
            1,
            operation,
            {"clean_id": str(ir.clean_id), "review_id": str(review) if review else None},
            "knowledge",
        )
        session.commit()


def _persist(conn: Connection, doc: DocumentIR, ir: CleanIR, actor: UUID, trace: UUID) -> CleanIR:
    """同解析修订与同规则只允许一个结果。

    等待并发事务后重新核对结果一致性。只有插入成功的一方产生待投递事件。
    """
    encoded = ir.model_dump_json()
    inserted = conn.scalar(
        text("""
        INSERT INTO clean_revision(id,tenant_id,project_id,document_id,version_id,parse_id,
            parse_digest,rule_version,schema_version,actor_id,trace_id,result_digest,clean_ir)
        VALUES (:id,:tenant,:project,:doc,:version,:parse,:origin,:rule,1,:actor,:trace,:result,
            CAST(convert_from(:data,'UTF8') AS jsonb))
        ON CONFLICT ON CONSTRAINT uq_clean_origin DO NOTHING RETURNING id
    """),
        {
            **_scope(doc),
            "id": ir.clean_id,
            "origin": ir.parse_digest,
            "actor": actor,
            "trace": trace,
            "result": digest(encoded),
            "data": encoded.encode(),
        },
    )
    if inserted is None:
        existing = _required(conn, doc)
        if existing != ir:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "同版清洗结果冲突")
        return existing
    operation = "knowledge.clean_review_required" if ir.issues else "knowledge.cleaned"
    _enqueue(conn, ir, operation)
    return ir


def _review(conn: Connection, ir: CleanIR) -> Decision | None:
    """单独查询此修订的人工处置。

    不允许通过案件状态改写原始警告，未知状态不能默认放行。
    """
    result = conn.scalar(
        text("""
        SELECT decision FROM clean_review
        WHERE tenant_id=:tenant AND project_id=:project AND clean_id=:clean
    """),
        dict(tenant=ir.tenant_id, project=ir.project_id, clean=ir.clean_id),
    )
    if result is None or result == "acknowledge" or result == "request_correction":
        return result
    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "复核结果无效")


def cleaned_event(
    conn: Connection, event_id: UUID, tenant: UUID, project: UUID, actor: UUID
) -> tuple[UUID, UUID]:
    """仅从受权的清洗成功或已阅事件还原原版定位。

    异常待复核和要求改正的投递都不能驱动切片。处置事件按处置人核验，
    禁止将原清洗人的身份借给其他主体。投递记录不代替当前文档权限。
    """
    row = conn.execute(
        text("""
        SELECT c.document_id,c.version_id,c.id,r.id AS review,e.payload_hash
        FROM outbox_event e
        JOIN outbox_delivery d ON d.event_id=e.event_id AND d.tenant_id=e.tenant_id
        LEFT JOIN clean_review r ON e.aggregate_type='clean_review'
          AND r.tenant_id=e.tenant_id AND r.project_id=:project AND r.id=e.aggregate_id
        JOIN clean_revision c ON c.tenant_id=e.tenant_id AND c.project_id=:project
          AND c.id=COALESCE(r.clean_id,e.aggregate_id)
        WHERE e.tenant_id=:tenant AND e.event_id=:event AND e.aggregate_version=1
          AND d.target='knowledge' AND c.rule_version=:rule
          AND ((e.aggregate_type='clean_revision' AND e.operation='knowledge.cleaned'
                AND c.actor_id=:actor AND jsonb_array_length(c.clean_ir->'issues')=0)
            OR (e.operation='knowledge.clean_acknowledge' AND r.decision='acknowledge'
                AND r.actor_id=:actor))
    """),
        dict(tenant=tenant, project=project, event=str(event_id), rule=RULE_VERSION, actor=actor),
    ).first()
    if row is None or row.payload_hash != payload_hash_of(
        {"clean_id": str(row.id), "review_id": str(row.review) if row.review else None}
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "无可访问的清洗事件")
    return row.document_id, row.version_id


class CleaningService:
    """按原版执行的清洗与人工处置入口。

    工作调用只接收权威编号，权限和主体由每次授权事务重建。
    """

    def __init__(
        self,
        source: CleanSource,
        resolve: Callable[[UUID], tuple[UUID, UUID]],
        reject: Callable[[UUID, ErrorCode], None],
    ) -> None:
        """绑定受信来源、事件定位与拒绝审计。

        业务模块无需访问目录、身份表或解析器私有实现。
        """
        self._source = source
        self._resolve = resolve
        self._reject = reject

    def consume(self, event_id: UUID, *, checkpoint: Checkpoint | None = None) -> CleanIR:
        """消费已核验的解析完成事件。

        重复投递仍通过相同权限边界，不在这里创建运行状态。
        """
        return self.clean(*self._resolve(event_id), checkpoint=checkpoint)

    def clean(
        self, document_id: UUID, version_id: UUID, *, checkpoint: Checkpoint | None = None
    ) -> CleanIR:
        """短事务取得输入，锁外转换，再在受权事务内登记。

        缓存命中和并发等待后也得重新判断取消。提交前的异常撤销修订和投递两项写入。
        """
        with self._source(document_id, version_id, "clean.prepare") as (conn, doc, actor, trace):
            if checkpoint is not None:
                checkpoint()
            existing = _lookup(conn, doc)
            if existing is not None:
                if checkpoint is not None:
                    checkpoint()
                return existing
        try:
            ir = transform(doc, checkpoint=checkpoint)
        except DomainError as exc:
            self._reject(version_id, exc.code)
            raise
        with self._source(document_id, version_id, "clean.commit") as (
            conn,
            current,
            user,
            request,
        ):
            if (doc, actor, trace) != (current, user, request):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "清洗输入已变化")
            if checkpoint is not None:
                checkpoint()
            result = _persist(conn, current, ir, user, request)
            if checkpoint is not None:
                checkpoint()
            return result

    @contextmanager
    def processing_source(
        self, document_id: UUID, version_id: UUID, operation: str
    ) -> Iterator[tuple[Connection, CleanIR, UUID, UUID]]:
        """向切片工作单元交付实时授权且允许继续处理的清洗修订。

        不自行触发复核。处理异常必须已由有权主体明确处置，已阅不等于发布审批。
        """
        with self._source(document_id, version_id, operation) as (conn, doc, actor, trace):
            ir = _required(conn, doc)
            if ir.issues and _review(conn, ir) != "acknowledge":
                raise DomainError(ErrorCode.REVIEW_BLOCKED, "清洗异常尚未放行")
            yield conn, ir, actor, trace

    def read(self, document_id: UUID, version_id: UUID) -> CleanIR:
        """受权读取完整清洗结果，保留全部原件引用和警告。

        本方法不表示通过人工复核或索引发布。
        """
        with self._source(document_id, version_id, "clean.read") as (conn, doc, _, _):
            return _required(conn, doc)

    def quality(
        self, document_id: UUID, version_id: UUID, offset: int = 0, limit: int = 20
    ) -> QualityReport:
        """查询汇总及指定警告页，不返回内容或摘要哈希。

        质检和处置记录均限定在同一份受权修订。
        """
        with self._source(document_id, version_id, "clean.read") as (conn, doc, _, _):
            if offset < 0 or not 1 <= limit <= 100:
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "清洗分页无效")
            ir = _required(conn, doc)
            return QualityReport.build(ir, _review(conn, ir), offset, limit)

    def compare(
        self, document_id: UUID, version_id: UUID, clean_id: UUID, index: int
    ) -> FieldComparison:
        """按从一开始的日志编号对照单个字段，仅向有复核权限的操作主体展示。

        同时核对原版与清洗编号，防止翻页时取到错误修订。
        """
        with self._source(document_id, version_id, "clean.compare") as (conn, doc, _, _):
            ir = _required(conn, doc)
            if ir.clean_id != clean_id:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "清洗版本不匹配")
            if not 1 <= index <= len(ir.changes):
                raise DomainError(ErrorCode.NO_EVIDENCE, "变更记录不存在")
            log = ir.changes[index - 1]
            block = ir.blocks[log.order - 1]
            value = block.text if log.cell is None else block.cells[log.cell - 1].text
            return FieldComparison(
                clean_id=ir.clean_id,
                index=index,
                order=log.order,
                cell=log.cell,
                locator=log.old_locator,
                rules=log.rules,
                before=value if log.original is None else log.original,
                after=value,
                hints=log.hints,
            )

    def review(self, document_id: UUID, data: ReviewCommand, key: str) -> QualityReport:
        """追加一次人工异常处置，原始结果和警告保持不变。

        只有同一主体、同一幂等键、同一清洗修订和相同决定可以重放。
        需要更正时必须重新提交原版，不在此处直接修改文档。
        """
        with self._source(document_id, data.version_id, "clean.review") as (
            conn,
            doc,
            actor,
            trace,
        ):
            if not re.fullmatch(r"[!-~]{1,128}", key):
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "非法处置幂等键")
            ir = _required(conn, doc)
            if ir.clean_id != data.clean_id:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "清洗修订不一致")
            if not ir.issues:
                raise DomainError(ErrorCode.REVIEW_BLOCKED, "此版本无待核对异常")
            args = dict(
                id=uuid4(),
                tenant=ir.tenant_id,
                project=ir.project_id,
                clean=ir.clean_id,
                actor=actor,
                trace=trace,
                key=digest(key),
                decision=data.decision,
            )
            inserted = conn.scalar(
                text("""
                INSERT INTO clean_review(id,tenant_id,project_id,clean_id,actor_id,trace_id,
                    key_hash,decision)
                VALUES(:id,:tenant,:project,:clean,:actor,:trace,:key,:decision)
                ON CONFLICT DO NOTHING RETURNING id
            """),
                args,
            )
            if inserted is None:
                prior = conn.scalar(
                    text("""
                    SELECT id FROM clean_review WHERE tenant_id=:tenant AND project_id=:project
                      AND clean_id=:clean AND actor_id=:actor
                      AND key_hash=:key AND decision=:decision
                """),
                    args,
                )
                if prior is None:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "处置已记录或幂等键冲突")
            else:
                _enqueue(conn, ir, "knowledge.clean_" + data.decision, inserted)
            return QualityReport.build(ir, data.decision)
