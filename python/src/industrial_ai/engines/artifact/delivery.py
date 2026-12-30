"""只经权威登记和实时授权提供成果。

存储端口按租户、项目、请求号和内容摘要不可变写入，重试返回同一引用。
失败时只可能留下未登记的隔离对象，不能直接向客户端提供存储地址。
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Self
from uuid import UUID

from pydantic import Field, model_validator
from sqlalchemy import Connection, RowMapping, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.render import MIME, Format, render
from industrial_ai.engines.review.gate import ReviewGate
from industrial_ai.engines.writing.material import MaterialIR, Reference, Value
from industrial_ai.engines.writing.store import MaterialStore
from industrial_ai.platform.security.contracts import Action
from industrial_ai.platform.security.pg_access import PgAccess

type Upload = Callable[[PgAccess, UUID, bytes, str], UUID]
type Fetch = Callable[[PgAccess, UUID], bytes]


class ArtifactRequest(Value):
    """生成草稿必须固定材料版本与格式。

    不提供客户端自定义版式、访问路径或跳过审核选项。
    """

    revision: int = Field(gt=0, strict=True)
    format: Format


class Publication(Value):
    """发布请求只包含已存在的签核引用。

    不允许客户端决定审批动作、签名者和有效期。
    """

    report_id: UUID
    proof: Reference


class ArtifactManifest(ArtifactRequest):
    """对外仅展示经回读核对的文件元信息。

    对象引用和签核凭据仅供服务内部复核。
    """

    id: UUID
    material_id: UUID
    formal: bool = Field(strict=True)
    mime: str
    content_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    size: int = Field(gt=0, strict=True)
    created_at: datetime

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """代理响应只允许受审格式对应的固定媒体类型。

        数据损坏时禁止把 Markdown 内容作为可执行的网页返回。
        """
        if self.mime != MIME[self.format]:
            raise ValueError("成果格式与媒体类型不一致")
        return self


@dataclass(frozen=True, slots=True, repr=False)
class PreparedArtifact:
    """服务端已校验的候选文件与一次登记操作。

    只在工作进程内传递，不从外部载荷反序列化，不授予读取或发布权限。
    进程丢失时以相同命令重新准备，由对象端和数据库共同保证去重。
    """

    id: UUID
    content_hash: str
    document: MaterialIR
    register: Callable[[Connection], ArtifactManifest]


class ArtifactPage(Value):
    """当前修订可用的成果清单。

    游标指向上一页最后扫描的登记号。旧签核失效时本页可以不足指定条数。
    """

    revision: int
    items: tuple[ArtifactManifest, ...]
    next_cursor: UUID | None


def _manifest(row: RowMapping) -> ArtifactManifest:
    """按白名单投影允许查看的元信息。

    内部字段绝不随着表结构变动自动对外暴露。
    """
    try:
        return ArtifactManifest.model_validate({k: row[k] for k in ArtifactManifest.model_fields})
    except (KeyError, ValueError):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "成果登记信息待核对") from None


def _request_hash(
    doc: MaterialIR, fmt: Format, draft_id: UUID | None, request: Publication | None
) -> str:
    """统一生成与回读时的请求指纹。

    即使两份草稿内容相同也保留原审批对应的草稿编号。
    """
    return sha256(
        f"{doc.digest()}|{fmt}|{draft_id}|{request.digest() if request else ''}".encode()
    ).hexdigest()


class Delivery:
    """正式版本每次操作都按当前事实和审批重放门禁。

    代理下载在读取字节前后各做一次检查，避免在等待对象存储时保持数据库锁。
    """

    def __init__(self, store: MaterialStore, gate: ReviewGate, upload: Upload, fetch: Fetch):
        """约束各端口共用当前认证上下文和同一主库。

        禁止拼接不同用户的业务权限和审核权限。
        """
        if store.engine is not gate.engine or store.access is not gate.access:
            raise DomainError(ErrorCode.ACL_DENIED, "交付请求上下文不匹配")
        self.store, self.gate, self.upload, self.fetch = store, gate, upload, fetch
        self.access, self.engine = store.access, store.engine
        self.scope = dict(t=self.access.principal.tenant_id, p=store.project)

    def _check(self, conn: Connection, doc: MaterialIR, action: Action) -> None:
        """在当前事务中锁定活跃版本并重新读取证据权限。

        下载、生成和独立发布分别需要对应权限。
        """
        row = conn.execute(
            text("""
            SELECT r.content_ref,r.content_hash FROM material m JOIN material_revision r
            ON m.id=r.material_id AND r.revision=m.revision
            WHERE m.id=:m AND m.revision=:v AND m.tenant_id=:t AND m.project_id=:p FOR SHARE
        """),
            {**self.scope, "m": doc.material_id, "v": doc.revision},
        ).first()
        if not row or row.content_hash != doc.digest():
            raise DomainError(ErrorCode.VERSION_CONFLICT, "材料已变化")
        self.store._authorize(
            conn, doc, Reference(ref=row.content_ref, digest_hex=row.content_hash), action
        )
        self.access.assert_live(conn)

    def _row(self, conn: Connection, key: UUID) -> RowMapping:
        """按租户和项目查找，不通过文件地址定位内容。

        正式成果需额外加锁核对发布记录，缺失或已撤销立即拒绝。
        """
        row = (
            conn.execute(
                text("""
            SELECT * FROM artifact WHERE tenant_id=:t AND project_id=:p AND id=:id FOR SHARE
        """),
                {**self.scope, "id": key},
            )
            .mappings()
            .first()
        )
        if not row:
            raise DomainError(ErrorCode.ACL_DENIED, "成果不可见")
        self.access.authorize(conn, row["material_id"], Action.READ, str(row["revision"]))
        return row

    def _active(self, conn: Connection, doc: MaterialIR, key: UUID) -> ArtifactManifest:
        """下载及命令重放不能绕开当前撤销状态。

        审核依据随事实、正文或签名撤回变化时不继续使用历史发布。
        """
        row = self._row(conn, key)
        view = _manifest(row)
        if (view.material_id, view.revision) != (doc.material_id, doc.revision):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "成果版本已变化")
        self._check(conn, doc, Action.READ)
        # 正式标志损坏不能把已撤销文件降为普通草稿。即使没有标为正式，
        # 也要核对发布关联和原始请求指纹，不能只看单个布尔字段。
        record = conn.execute(
            text("SELECT * FROM artifact_publication WHERE id=:id FOR SHARE"),
            dict(id=key),
        ).first()
        if not view.formal:
            if record or row["request_hash"] != _request_hash(doc, view.format, None, None):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "草稿登记与发布记录不一致")
            return view
        if not record or record.revoked_at is not None:
            raise DomainError(ErrorCode.REVOKED, "成果发布不可用")
        try:
            request = Publication(
                report_id=record.report_id,
                proof=Reference(ref=record.proof_ref, digest_hex=record.proof_hash),
            )
        except ValueError:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "发布依据格式无效") from None
        if record.format != view.format or row["request_hash"] != _request_hash(
            doc, view.format, record.draft_id, request
        ):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "正式成果与发布依据不一致")
        digest = self.gate.require(conn, doc, request.report_id, request.proof)
        if digest != record.decision_hash:
            raise DomainError(ErrorCode.REVIEW_BLOCKED, "签核已更改")
        return view

    def list_artifacts(
        self, material_id: UUID, *, cursor: UUID | None = None, limit: int = 20
    ) -> ArtifactPage:
        """按固定编号分页列出当前正文仍可使用的草稿和正式件。

        只返回受限元数据，不从存储批量下载。撤销或独立签核失效的正式件
        不再展示，授权失败或登记不一致则中止整页读取。
        """
        if type(limit) is not int or not 1 <= limit <= 50:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "成果分页大小不合法")
        doc = self.store.current(material_id)
        with self.engine.begin() as conn:
            self._check(conn, doc, Action.READ)
            ids = (
                conn.execute(
                    text("""
                SELECT a.id FROM artifact a
                WHERE a.tenant_id=:t AND a.project_id=:p AND a.material_id=:m AND a.revision=:v
                AND (CAST(:after AS uuid) IS NULL OR a.id>:after)
                AND NOT EXISTS (SELECT 1 FROM artifact_publication p
                                WHERE p.id=a.id AND p.revoked_at IS NOT NULL)
                ORDER BY a.id LIMIT :n
            """),
                    {
                        **self.scope,
                        "m": material_id,
                        "v": doc.revision,
                        "after": cursor,
                        "n": limit + 1,
                    },
                )
                .scalars()
                .all()
            )
            items = []
            for key in ids[:limit]:
                try:
                    view = self._active(conn, doc, key)
                except DomainError as exc:
                    if exc.code not in (ErrorCode.REVIEW_BLOCKED, ErrorCode.REVOKED):
                        raise
                    continue
                items.append(view)
            self._check(conn, doc, Action.READ)
            self.access.audit(
                conn,
                "artifact.list",
                material_id,
                allowed=True,
                reason="ALLOW",
                version=str(doc.revision),
            )
            return ArtifactPage(
                revision=doc.revision,
                items=tuple(items),
                next_cursor=ids[limit - 1] if len(ids) > limit else None,
            )

    def inspect(self, key: UUID) -> ArtifactManifest:
        """取得仍然有效的文件信息。

        读取原稿时仍执行来源复核。
        """
        with self.engine.begin() as conn:
            material_id = self._row(conn, key)["material_id"]
        doc = self.store.current(material_id)
        with self.engine.begin() as conn:
            return self._active(conn, doc, key)

    def draft(self, material_id: UUID, request: ArtifactRequest, command: UUID) -> ArtifactManifest:
        """生成可识别草稿，拒绝基于陈旧版本导出。

        请求号是幂等标识，提交不同正文不能得到旧文件。
        """
        doc = self.store.current(material_id)
        if request.revision != doc.revision:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "材料版本不匹配")
        prepared = self._prepare(doc, request.format, command, None, None)
        with self.engine.begin() as conn:
            return prepared.register(conn)

    def publish(self, draft_id: UUID, request: Publication, command: UUID) -> ArtifactManifest:
        """从指定草稿生成新的正式对象，不修改或重新标识原文件。

        发布必须同时具有单独发布权限及绑定到当前版本的有效独立签核。
        """
        prepared = self.prepare_publication(draft_id, request, command)
        with self.engine.begin() as conn:
            return prepared.register(conn)

    def prepare_publication(
        self,
        draft_id: UUID,
        request: Publication,
        command: UUID,
        *,
        check_source: Callable[[Connection, MaterialIR, Format], None] | None = None,
    ) -> PreparedArtifact:
        """准备已签核版式的不可变文件，最终登记交由调用方的短事务完成。

        工作流通过 check_source 在上传前核对派发、版本和格式。已生成的候选
        不会直接出现在成果查询中，登记时仍须重新经过当前权限和中央审核。
        """
        request = Publication.model_validate(request)
        # 成果以权威材料重新渲染。草稿登记后原对象缺失或损坏时，先阻断并对账。
        draft, _ = self.download(draft_id)
        doc = self.store.current(draft.material_id)
        if draft.formal or draft.revision != doc.revision:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "发布来源已变化")
        return self._prepare(doc, draft.format, command, draft_id, request, check_source)

    def _prepare(
        self,
        doc: MaterialIR,
        fmt: Format,
        key: UUID,
        draft_id: UUID | None,
        request: Publication | None,
        check_source: Callable[[Connection, MaterialIR, Format], None] | None = None,
    ) -> PreparedArtifact:
        """在事务外渲染、不可变写入并回读，再复核授权及当前版本。

        上传成功但数据库失败时只有同一命令可以重用该候选对象。
        """
        formal = request is not None
        action = Action.APPROVE if formal else Action.WRITE
        identity = _request_hash(doc, fmt, draft_id, request)
        params = {**self.scope, "id": key, "actor": self.store.actor, "h": identity}
        with self.engine.begin() as conn:
            if check_source is not None:
                check_source(conn, doc, fmt)
            self._check(conn, doc, action)
            approval = (
                self.gate.require(conn, doc, request.report_id, request.proof) if request else None
            )
            if formal:
                self._check(conn, doc, action)
            if conn.scalar(text("SELECT 1 FROM artifact WHERE id=:id"), params):
                saved = self._replay(conn, doc, key, identity)

                def replay(current: Connection) -> ArtifactManifest:
                    """复用现有登记，重新检查发布许可和撤销状态。

                    准备和回传之间可能发生撤权，禁止返回缓存的历史清单。
                    """
                    self._transaction(current)
                    self._check(current, doc, action)
                    view = self._replay(current, doc, key, identity)
                    if view != saved:
                        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "历史登记已变化")
                    return view

                return PreparedArtifact(key, saved.content_hash, doc, replay)
            # 每份报告每种版式只能登记一次。撤销后必须重新审核，换命令号也不能恢复。
            if request and conn.scalar(
                text("""
                SELECT 1 FROM artifact_publication WHERE report_id=:r AND format=:fmt
            """),
                dict(r=request.report_id, fmt=fmt),
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "该版式已登记，重新发布需要重新审核")
        data = render(doc, fmt, draft=not formal)
        digest = sha256(data).hexdigest()
        try:
            ref = self.upload(self.access, key, data, digest)
            if not isinstance(ref, UUID):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "成果引用无效")
            stored = self.fetch(self.access, ref)
            if type(stored) is not bytes or stored != data:
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "成果回读失败")
        except (FileNotFoundError, KeyError):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "成果对象待对账") from None
        except OSError:
            raise DomainError(ErrorCode.EFFECT_UNKNOWN, "上传结果待对账") from None

        def register(conn: Connection) -> ArtifactManifest:
            """在调用者已有事务登记候选对象，失败时与任务提交一起回滚。

            对象存储访问全部在进入该事务前结束。不从调用者接收替换后的文件引用。
            """
            self._transaction(conn)
            self._check(conn, doc, action)
            if (
                request
                and self.gate.require(conn, doc, request.report_id, request.proof) != approval
            ):
                raise DomainError(ErrorCode.REVIEW_BLOCKED, "审核依据已变化")
            if formal:
                # 审核门禁执行读取校验。回查签核期间若发布权限被撤回，即使
                # 仍有读取权限，也不能把已上传的隔离对象登记为正式成果。
                self._check(conn, doc, action)
            created = conn.scalar(
                text("""
                INSERT INTO artifact(id,tenant_id,project_id,actor,trace_id,material_id,
                    revision,request_hash,file_ref,content_hash,size,format,mime,formal)
                VALUES (:id,:t,:p,:actor,:tr,:m,:v,:h,:ref,:digest,:size,:fmt,:mime,:formal)
                ON CONFLICT(id) DO NOTHING RETURNING id
            """),
                dict(
                    **params,
                    tr=self.access.trace_id,
                    m=doc.material_id,
                    v=doc.revision,
                    ref=ref,
                    digest=digest,
                    size=len(data),
                    fmt=fmt,
                    mime=MIME[fmt],
                    formal=formal,
                ),
            )
            if not created:
                replayed = self._replay(conn, doc, key, identity)
                if replayed.content_hash != digest:
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "并发登记文件摘要不一致")
                return replayed
            if request:
                publication = conn.scalar(
                    text("""
                    INSERT INTO artifact_publication(id,draft_id,report_id,proof_ref,
                        proof_hash,decision_hash,format) VALUES (:id,:draft,:r,:proof,:ph,:dh,:fmt)
                    ON CONFLICT(report_id,format) DO NOTHING RETURNING id
                """),
                    dict(
                        id=key,
                        draft=draft_id,
                        r=request.report_id,
                        proof=request.proof.ref,
                        ph=request.proof.digest_hex,
                        dh=approval,
                        fmt=fmt,
                    ),
                )
                if not publication:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "版式发布命令冲突")
            self.access.audit(
                conn,
                "artifact.publish" if formal else "artifact.draft",
                key,
                allowed=True,
                reason="ALLOW",
                version=digest,
            )
            return _manifest(self._row(conn, key))

        return PreparedArtifact(key, digest, doc, register)

    def _transaction(self, conn: Connection) -> None:
        """登记必须与当前授权上下文使用同一主库上的活跃事务。

        防止候选在另一连接隐式提交，绕开调用方的最终提交栅栏。
        """
        if conn.engine is not self.engine or not conn.in_transaction():
            raise DomainError(ErrorCode.STALE_FENCE, "成果登记缺少原库事务")

    def _replay(
        self, conn: Connection, doc: MaterialIR, key: UUID, identity: str
    ) -> ArtifactManifest:
        """核对并发请求或历史重放的对象、调用人和全部输入。

        禁止用已撤销版本重复发布。
        """
        row = self._row(conn, key)
        if row["actor"] != self.store.actor or row["request_hash"] != identity:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "成果请求号冲突")
        return self._active(conn, doc, key)

    def download(self, key: UUID) -> tuple[ArtifactManifest, bytes]:
        """保持对象地址私有，校验完整性与实时权限后再返回字节。

        权限变更和文件替换都直接中断响应。
        """
        view = self.inspect(key)
        doc = self.store.current(view.material_id)
        with self.engine.begin() as conn:
            ref = self._row(conn, key)["file_ref"]
            self._active(conn, doc, key)
        try:
            data = self.fetch(self.access, ref)
        except (FileNotFoundError, KeyError):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "成果对象待对账") from None
        except OSError:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "成果读取失败") from None
        if (
            type(data) is not bytes
            or len(data) != view.size
            or sha256(data).hexdigest() != view.content_hash
        ):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "成果完整性异常")
        with self.engine.begin() as conn:
            if self._active(conn, doc, key) != view:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "成果已经变化")
            self.access.audit(
                conn,
                "artifact.download",
                key,
                allowed=True,
                reason="ALLOW",
                version=view.content_hash,
            )
        return view, data

    def revoke(self, key: UUID, command: UUID, *, expected: int | None = None) -> None:
        """允许有撤销权的人员在证据失效后继续停止正式交付。

        撤销不依赖已失效的审批证明，始终保留命令与操作人。
        """
        with self.engine.begin() as conn:
            row = self._row(conn, key)
            if expected is not None and row["revision"] != expected:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "成果版本不匹配")
            self.access.authorize(conn, self.store.project, Action.APPROVE, "1")
            self.access.authorize(conn, row["material_id"], Action.APPROVE, str(row["revision"]))
            # 按撤销命令串行，避免同一个键并发撤销两件成果时暴露数据库异常。
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:cmd, 0))"),
                dict(cmd=str(command)),
            )
            if conn.scalar(
                text("""
                SELECT 1 FROM artifact_publication WHERE revoke_command=:cmd AND id<>:id
            """),
                dict(cmd=command, id=key),
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "撤销命令已绑定其他成果")
            changed = conn.scalar(
                text("""
                UPDATE artifact_publication SET revoked_at=clock_timestamp(),revoked_by=:a,
                    revoke_trace=:tr,revoke_command=:cmd WHERE id=:id AND revoked_at IS NULL
                RETURNING id
            """),
                dict(id=key, a=self.store.actor, tr=self.access.trace_id, cmd=command),
            )
            if not changed:
                if not conn.scalar(
                    text("""
                    SELECT 1 FROM artifact_publication WHERE id=:id AND revoked_by=:a
                        AND revoke_command=:cmd
                """),
                    dict(id=key, a=self.store.actor, cmd=command),
                ):
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "成果不能重复撤销")
                return
            self.access.audit(
                conn,
                "artifact.revoke",
                key,
                allowed=True,
                reason="REVOKED",
                version=row["content_hash"],
            )
