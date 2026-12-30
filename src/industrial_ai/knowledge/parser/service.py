"""解析修订服务，供获授权的工作进程与质检查询使用。

计算阶段不持有目录锁。登记结果与发送下一阶段的待投递事件共用一次短事务。
重试只复用同一份原件和同一解析器修订，读取时依然必须获得当前权限。
"""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import OutboxRelay, payload_hash_of
from industrial_ai.knowledge.parser.contracts import (
    PARSER_VERSION,
    DocumentIR,
    ParsedContent,
    ParseQuality,
)
from industrial_ai.knowledge.parser.isolation import Checkpoint, parse_isolated


@dataclass(frozen=True, slots=True)
class ParseInput:
    """仅由目录授权端口构造的原件快照。

    不携带外部地址或身份令牌，字节和显示名称不进入调试表示。
    """

    tenant_id: UUID
    project_id: UUID
    space_id: UUID
    document_id: UUID
    version_id: UUID
    source_ref: UUID
    source_digest: str
    classification: str
    actor_id: UUID
    trace_id: UUID
    filename: str = field(repr=False)
    media_type: str
    data: bytes = field(repr=False)

    def verify(self, document_id: UUID, version_id: UUID) -> None:
        """核对授权对象和实际读取的字节。

        不允许来源端口返回错版文件，禁止受限级别在本地降级。
        """
        if (self.document_id, self.version_id) != (document_id, version_id):
            raise DomainError(ErrorCode.ACL_DENIED, "原版范围不符")
        if self.classification not in ("D1_public", "D2_internal", "D3_restricted"):
            raise DomainError(ErrorCode.DATA_RESTRICTED, "当前密级不可解析")
        if sha256(self.data).hexdigest() != self.source_digest:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "原件摘要校验失败")


type Source = Callable[[UUID, UUID, str], AbstractContextManager[tuple[Connection, ParseInput]]]


def _document(content: ParsedContent, src: ParseInput, parse_id: UUID) -> DocumentIR:
    """将独立解析进程的纯内容与服务端权威标识绑定。

    元数据从输入快照取值，解析进程无权通过正文修改标识或分级。
    """
    if content.format != src.filename.rsplit(".", 1)[-1].lower():
        raise DomainError(ErrorCode.DOC_CORRUPT, "格式与原版不符")
    return DocumentIR.model_validate(
        {
            **content.model_dump(),
            "parse_id": parse_id,
            "tenant_id": src.tenant_id,
            "project_id": src.project_id,
            "space_id": src.space_id,
            "document_id": src.document_id,
            "version_id": src.version_id,
            "classification": src.classification,
            "source_ref": src.source_ref,
            "source_digest": src.source_digest,
        }
    )


def _keys(src: ParseInput) -> dict[str, UUID | str]:
    """构造不含原文的查询参数。

    每一次定位均前置限定租户、项目和文档主键。
    """
    return dict(
        tenant=src.tenant_id,
        project=src.project_id,
        doc=src.document_id,
        version=src.version_id,
        parser=PARSER_VERSION,
    )


def parsed_event(
    conn: Connection, event_id: UUID, tenant: UUID, project: UUID, actor: UUID
) -> tuple[UUID, UUID]:
    """核对解析修订、原始操作主体及真实投递引用。

    事件只能用于定位。取得原版和登记下游结果均需目录另行授权。
    """
    row = conn.execute(
        text("""
        SELECT p.document_id,p.version_id,p.id,p.result_digest,e.payload_hash
        FROM parse_revision p JOIN outbox_event e
            ON e.tenant_id=p.tenant_id AND e.aggregate_id=p.id
        JOIN outbox_delivery d ON d.event_id=e.event_id AND d.tenant_id=e.tenant_id
        WHERE p.tenant_id=:tenant AND p.project_id=:project AND p.actor_id=:actor
            AND e.event_id=:event AND e.operation='knowledge.parsed'
            AND e.aggregate_type='parse_revision' AND e.aggregate_version=1
            AND d.target='knowledge' AND p.parser_version=:parser
    """),
        dict(
            tenant=tenant, project=project, actor=actor, event=str(event_id), parser=PARSER_VERSION
        ),
    ).first()
    if row is None or row.payload_hash != payload_hash_of(
        {"parse_id": str(row.id), "digest": row.result_digest}
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "无可访问的解析事件")
    return row.document_id, row.version_id


def recorded_versions(
    conn: Connection, tenant: UUID, project: UUID, versions: tuple[UUID, ...]
) -> set[UUID]:
    """供目录在授权事务内批量核对已登记的解析修订。

    只投影当前解析器版本的原版标识。内容与原件完整性仍由实际读取入口核验。
    """
    return set(
        conn.scalars(
            text("""
            SELECT version_id FROM parse_revision
            WHERE tenant_id=:tenant AND project_id=:project AND parser_version=:parser
            AND version_id=ANY(:versions)
        """),
            dict(tenant=tenant, project=project, parser=PARSER_VERSION, versions=list(versions)),
        )
    )


def _lookup(conn: Connection, src: ParseInput) -> DocumentIR | None:
    """校验存储结构、原版定位及结果摘要。

    不信任投影、调用方的版本或损坏的历史记录，禁止用重新解析覆盖损坏证据。
    """
    row = (
        conn.execute(
            text("""
        SELECT id,source_digest,result_digest,document_ir FROM parse_revision
        WHERE tenant_id=:tenant AND project_id=:project AND document_id=:doc
        AND version_id=:version AND parser_version=:parser
    """),
            _keys(src),
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    try:
        ir = DocumentIR.model_validate(row["document_ir"])
    except ValidationError:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "解析修订无效") from None
    if (
        row["source_digest"] != src.source_digest
        or ir.format != src.filename.rsplit(".", 1)[-1].lower()
        or row["id"] != ir.parse_id
        or ir.space_id != src.space_id
        or ir.source_ref != src.source_ref
        or ir.classification != src.classification
        or ir.version_id != src.version_id
        or ir.document_id != src.document_id
        or ir.project_id != src.project_id
        or ir.tenant_id != src.tenant_id
        or ir.source_digest != src.source_digest
        or sha256(ir.model_dump_json().encode()).hexdigest() != row["result_digest"]
    ):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "解析修订与原版不符")
    return ir


def _persist(conn: Connection, src: ParseInput, content: ParsedContent) -> DocumentIR:
    """提交唯一解析结果。并发写入时要求同一版本的两份结果完全一致。

    只有首次成功登记才产生事件，事件只带不可变引用及摘要，正文不进入队列。
    """
    ir = _document(content, src, uuid4())
    encoded = ir.model_dump_json().encode()
    digest = sha256(encoded).hexdigest()
    inserted = conn.scalar(
        text("""
        INSERT INTO parse_revision(id,tenant_id,project_id,document_id,version_id,parser_version,
            schema_version,actor_id,trace_id,source_digest,result_digest,document_ir)
        VALUES (:id,:tenant,:project,:doc,:version,:parser,1,:actor,:trace,:source,:digest,
            CAST(convert_from(:payload,'UTF8') AS jsonb))
        ON CONFLICT ON CONSTRAINT uq_parse_origin DO NOTHING RETURNING id
    """),
        {
            **_keys(src),
            "id": ir.parse_id,
            "actor": src.actor_id,
            "trace": src.trace_id,
            "source": src.source_digest,
            "digest": digest,
            "payload": encoded,
        },
    )
    if inserted is None:
        other = _lookup(conn, src)
        if other is None or other != ir.model_copy(update={"parse_id": other.parse_id}):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "同版解析结果不一致")
        return other
    with Session(bind=conn, join_transaction_mode="rollback_only") as session:
        OutboxRelay.enqueue(
            session,
            src.tenant_id,
            str(uuid4()),
            "parse_revision",
            ir.parse_id,
            1,
            "knowledge.parsed",
            {"parse_id": str(ir.parse_id), "digest": digest},
            "knowledge",
        )
        session.commit()
    return ir


class ParserService:
    """按授权原版执行的同步工作单元。

    由工作进程消费已验证的目录事件。任务取消和租约校验由调用方的检查点控制，
    不在解析器内部另建运行状态或重试队列。
    """

    def __init__(
        self,
        source: Source,
        ready: Callable[[UUID], tuple[UUID, UUID]],
        reject: Callable[[UUID, ErrorCode], None],
    ) -> None:
        """绑定目录读取、事件定位与审计端口。

        端口对应同一份当前身份，不接收客户端传来的存储路径或权限值。
        """
        self._source = source
        self._ready = ready
        self._reject = reject

    def consume(self, event_id: UUID, *, checkpoint: Checkpoint | None = None) -> DocumentIR:
        """处理目录提交的扫描完成事件。

        必须由上游使用原主体的受信凭据重建请求上下文，过期消息重新检查授权。
        """
        doc, version = self._ready(event_id)
        return self.parse(doc, version, checkpoint=checkpoint)

    def parse(
        self, document_id: UUID, version_id: UUID, *, checkpoint: Checkpoint | None = None
    ) -> DocumentIR:
        """先验证输入，再于事务外解析，最后按当前授权提交。

        解析失败不会保存空修订。中断后允许按原版重试，不能用旧任务的身份重放。
        """
        if checkpoint is not None:
            checkpoint()
        with self._source(document_id, version_id, "parse.prepare") as (conn, src):
            src.verify(document_id, version_id)
            existing = _lookup(conn, src)
            if existing is not None:
                if checkpoint is not None:
                    checkpoint()
                return existing
        try:
            content = parse_isolated(src.filename, src.media_type, src.data, checkpoint=checkpoint)
        except DomainError as exc:
            self._reject(version_id, exc.code)
            raise
        with self._source(document_id, version_id, "parse.commit") as (conn, current):
            current.verify(document_id, version_id)
            if src != current:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "原版上下文已变化")
            if checkpoint is not None:
                checkpoint()
            result = _persist(conn, current, content)
            # 等待唯一键或者投影写入期间可能发生取消。提交前必须再次核对
            # 租约，异常让外层一并回滚解析修订和 outbox 记录。
            if checkpoint is not None:
                checkpoint()
            return result

    @contextmanager
    def processing_source(
        self, document_id: UUID, version_id: UUID, operation: str
    ) -> Iterator[tuple[Connection, DocumentIR, UUID, UUID]]:
        """向受权下游提供不可变解析修订和同一目录事务。

        actor 与 trace 来自已验证的请求，不能从队列或文档字段指定。
        """
        with self._source(document_id, version_id, operation) as (conn, src):
            src.verify(document_id, version_id)
            existing = _lookup(conn, src)
            if existing is None:
                raise DomainError(ErrorCode.NO_EVIDENCE, "当前原版没有解析修订")
            yield conn, existing, src.actor_id, src.trace_id

    def read(self, document_id: UUID, version_id: UUID) -> DocumentIR:
        """读取当前解析器生成的指定版本。

        原件丢失、撤权、过期或被删除时，即使已有解析结果也必须拒绝读取。
        """
        with self.processing_source(document_id, version_id, "parse.read") as (_, existing, _, _):
            return existing

    def quality(self, document_id: UUID, version_id: UUID) -> ParseQuality:
        """提供当前版本的抽查定位、实际计数与警告。

        仅对拥有对应原件访问权限的主体可见。
        """
        return ParseQuality.from_document(self.read(document_id, version_id))
