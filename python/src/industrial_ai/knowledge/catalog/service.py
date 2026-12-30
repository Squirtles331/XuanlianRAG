"""原件的隔离登记、扫描、发布、撤销和授权读取。

PG 决定版本与状态，私有存储只保存不可变字节。扫描、分类、索引核验与审批
由受信端口提供，端口未配置时不放行。不在本模块启动模型或另建异步任务状态。
"""

import hashlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, RowMapping, text
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.blobs import BlobStore, RetiringBlobs
from industrial_ai.knowledge.catalog.contracts import (
    AddVersion,
    BatchProgress,
    DocumentVersion,
    GenerationRef,
    Original,
    ReindexCommand,
    ScanReceipt,
    ScopeKind,
    State,
    Upload,
    VersionCommand,
    VersionProgress,
)
from industrial_ai.knowledge.catalog.policy import (
    require_readable,
    verified_generation,
    verified_scan,
)
from industrial_ai.knowledge.catalog.retirement import (
    DisposalApproval,
    RetiredVersion,
    disposal_approval,
    finish_disposal,
    locate_retirement,
    prepare_disposal,
    record_retirements,
    require_latest,
)
from industrial_ai.knowledge.catalog.scanning import validate_upload
from industrial_ai.knowledge.catalog.spaces import (
    AgentVersion,
    ShareCheck,
    Spaces,
    check_revision,
    denied,
)
from industrial_ai.platform.security.contracts import Action, DataLevel

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess

# 扫描器仅可在已批准的本地隔离区运行，输入与回执必须绑定同一份内容。
# 发布端口在当前连接复核主库中对应代际、可见性、分类与审批的有效性。
type Scanner = Callable[[Original, bytes], ScanReceipt | None]
type VerifyGeneration = Callable[[Connection, Original, DataLevel], GenerationRef | None]
# 激活端口只在目录持有文档写锁时调用。目标和旧代际分别用于精确选择和并发比较。
# 端口不得自行提交事务，核验或授权失效时目录和索引绑定必须共同回滚。
type ActivateGeneration = Callable[
    [Connection, Original, DataLevel, UUID, UUID | None], GenerationRef
]


def _lock_blob(conn: Connection, tenant: UUID, blob: UUID) -> None:
    """在写字节和孤儿清理之间建立互斥。

    锁必须从 put 之前持续至主库提交，避免回收器误删尚不可见的合法对象。
    """
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:ref,0))"),
        {"ref": f"knowledge/blob/{tenant}/{blob}"},
    )


def collect_orphans(engine: Engine, blobs: BlobStore, before: datetime) -> int:
    """供受控维护任务按指定宽限时间清理未被登记的临时对象和孤儿。

    回查全租户引用，按读已提交获取锁后的新快照。墓碑原件仍有权威引用，
    不允许该任务越过业务保留策略清除。数据库状态不明时停止回收。
    """
    try:
        with engine.begin() as conn:
            conn.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
            conn.execute(text("SET LOCAL lock_timeout='3s'"))

            def referenced(tenant: UUID, blob: UUID) -> bool:
                """先同步该对象所有正在进行的写入，再查询最新权威引用。

                锁保持到整个清理事务退出，新上传也永不复用历史对象号。
                """
                _lock_blob(conn, tenant, blob)
                return (
                    conn.scalar(
                        text("""
                    SELECT EXISTS (SELECT 1 FROM document_blob_ref
                    WHERE tenant_id=:tenant AND id=:blob)
                """),
                        {"tenant": tenant, "blob": blob},
                    )
                    is True
                )

            return blobs.collect(before, referenced)
    except SQLAlchemyError:
        raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "无法核对原件引用") from None


def _view(row: RowMapping) -> DocumentVersion:
    """只投影授权后允许返回的字段。

    保留原件的逻辑来源，不返回内部对象号、去重摘要或审批回执。
    """
    return DocumentVersion.model_validate({k: row[k] for k in DocumentVersion.model_fields})


class Catalog(Spaces):
    """请求级知识目录。

    上传前必须显式配置私有存储和保留时长，未装配安全服务不影响隔离和撤销。
    """

    def __init__(
        self,
        engine: Engine,
        access: "PgAccess",
        blobs: BlobStore,
        *,
        retention: timedelta,
        scanner: Scanner | None = None,
        verify_generation: VerifyGeneration | None = None,
        activate_generation: ActivateGeneration | None = None,
        share_check: ShareCheck | None = None,
        agent_version: AgentVersion | None = None,
    ) -> None:
        """绑定本次请求的安全策略，禁止调用方通过上传数据覆盖配置。

        未给出有限正保留时间时不允许创建服务。
        """
        super().__init__(engine, access, share_check, agent_version)
        if not isinstance(retention, timedelta) or retention <= timedelta(0):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "缺少有效原件保留策略")
        self._retention = retention
        self._blobs = blobs
        self._scanner = scanner
        self._verify = verify_generation
        self._activate = activate_generation

    def _get(
        self,
        conn: Connection,
        doc: UUID,
        version: UUID | None,
        action: Action,
        *,
        lock: bool = False,
        tombstone: bool = False,
        retrieval_agent: UUID | None = None,
    ) -> RowMapping:
        """前置租户和项目过滤，锁住文档后定位指定原版或当前最新版本。

        获取文档锁后另发查询，避免等待并发提交时在旧快照中混用新版修订和旧版状态。
        只有撤销、删除与受控清理可以取回墓碑元数据。
        """
        args = {**self._scope, "doc": doc, "version": version}
        document = (
            conn.execute(
                text(
                    """
            SELECT * FROM document WHERE tenant_id=:tenant AND project_id=:project AND id=:doc
        """
                    + (" FOR UPDATE" if lock else " FOR SHARE")
                ),
                args,
            )
            .mappings()
            .first()
        )
        if document is None or (document["deleted_at"] is not None and not tombstone):
            raise denied()
        space = self._space(conn, document["space_id"], action)
        # 操作者即使同时管理多个智能体，也不能为本次检索借用另一智能体的私有空间。
        if retrieval_agent is not None and space.agent_id not in (None, retrieval_agent):
            raise denied()
        row = (
            conn.execute(
                text(
                    """
            SELECT v.id AS version_id,v.*,b.digest,b.size,d.revision,d.space_id,d.latest,
                EXISTS(SELECT 1 FROM projection_tombstone t WHERE t.version_id=v.id) AS retired,
                v.retain_until <= clock_timestamp() AS expired
            FROM document_version v JOIN document_blob_ref b
              ON (b.tenant_id,b.project_id,b.document_id,b.id)=
                 (v.tenant_id,v.project_id,v.document_id,v.blob_id)
            JOIN document d ON (d.tenant_id,d.project_id,d.id)=
                (v.tenant_id,v.project_id,v.document_id)
            WHERE v.tenant_id=:tenant AND v.project_id=:project AND v.document_id=:doc AND
        """
                    + ("v.id=:version" if version is not None else "v.version=d.latest")
                ),
                args,
            )
            .mappings()
            .first()
        )
        if row is None:
            raise denied()
        self._access.authorize(conn, doc, action, str(row["version_id"]))
        # 隔离恢复时原版快照可能早于墓碑。即使目录状态仍显示可读，
        # 也不能重新授权下载、索引或发布已由主库明确撤销的版本。
        if row["retired"] and row["state"] not in (State.REVOKED, State.DELETED):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "原版状态与墓碑不符")
        if action == Action.READ:
            if row["expired"] or row["state"] in (State.REVOKED, State.DELETED):
                raise denied()
            if row["state"] != State.PUBLISHED:
                if space.owner_id != self._actor:
                    raise denied()
                self._access.authorize(conn, doc, Action.WRITE, str(row["version_id"]))
        return row

    def _original(self, row: RowMapping) -> Original:
        """从已授权的权威记录构造跨模块引用。

        索引和扫描均需匹配租户、项目、空间、文档、原版和摘要。
        """
        return Original.model_validate({k: row[k] for k in Original.model_fields})

    def _bytes(self, row: RowMapping) -> bytes:
        """读取私有字节并独立核验摘要，禁止缓存回退。

        即使替换了存储适配器，错误内容也不能进入扫描、发布或下载。
        """
        data = self._blobs.read(self._tenant, row["blob_id"], row["digest"], row["size"])
        if len(data) != row["size"] or hashlib.sha256(data).hexdigest() != row["digest"]:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "原件校验失败")
        return data

    def _generation(self, conn: Connection, row: RowMapping) -> GenerationRef:
        """只接受当前原件的已核验索引和有效审批。

        链接回查时还必须匹配已登记的审批和代际，禁止晚到或残留的投影借用新授权。
        """
        if self._verify is None or row["classification"] is None:
            raise DomainError(ErrorCode.INDEX_NOT_READY, "缺少索引核验")
        original = self._original(row)
        level = DataLevel(row["classification"])
        result = self._verify(conn, original, level)
        return verified_generation(
            original, level, result, row["generation_id"], row["approval_id"]
        )

    def retrieval_version(
        self,
        conn: Connection,
        access: "PgAccess",
        agent_id: UUID,
        document_id: UUID,
        version_id: UUID,
        generation_id: UUID,
        *,
        verify_bytes: bool,
    ) -> tuple[DocumentVersion, UUID]:
        """在检索事务内核准一个明确发布的原版及其当前审批。

        候选、草稿和已失效版本一律不可检索。交付命中编号前独立核实原件，
        避免仅依赖主库记录继续使用已经丢失或被替换的对象。
        """
        if (
            access is not self._access
            or conn.engine is not self._engine
            or not conn.in_transaction()
            or not isinstance(agent_id, UUID)
            or not agent_id.int
            or type(verify_bytes) is not bool
        ):
            raise denied()
        self._access.authorize(conn, self._project, Action.READ, "1")
        row = self._get(conn, document_id, version_id, Action.READ, retrieval_agent=agent_id)
        if row["state"] != State.PUBLISHED or row["generation_id"] != generation_id:
            raise denied()
        if verify_bytes:
            self._bytes(row)
        binding = self._generation(conn, row)
        # 读取对象和复核投影可能耗时，行锁不能阻止新策略版本插入。
        # 本入口复用调用方事务，不能依赖独立目录事务退出时的项目授权检查。
        current = self._get(conn, document_id, version_id, Action.READ, retrieval_agent=agent_id)
        self._access.authorize(conn, self._project, Action.READ, "1")
        if (
            current["state"] != State.PUBLISHED
            or current["generation_id"] != binding.generation_id
            or current["approval_id"] != binding.approval_id
        ):
            raise denied()
        return _view(current), binding.approval_id

    def upload(self, data: Upload, key: str) -> DocumentVersion:
        """创建新文档并隔离首版。

        文件名和内容相同的不同请求也获得独立文档和存储引用。
        """
        return self._register(None, data, key)

    def add_version(self, document_id: UUID, data: AddVersion, key: str) -> DocumentVersion:
        """锁定文档后分配新版本序号。

        不改变旧版状态，新版在扫描通过前始终隔离。
        """
        return self._register(document_id, data, key)

    def _register(self, doc: UUID | None, data: Upload | AddVersion, key: str) -> DocumentVersion:
        """先校验格式和授权，再持锁写入私有存储，最后登记权威引用。

        若对象已写而事务失败，残留字节没有可见引用，后续由受控清理任务复查。
        """
        target = data.space_id if isinstance(data, Upload) else doc
        if target is None:
            raise denied()
        op = "knowledge.upload" if doc is None else "knowledge.version"
        with self._command(op, target, Action.WRITE, data, key) as cmd:
            conn = cmd.conn
            if cmd.previous is not None:
                doc, previous = cmd.previous["resource_id"], cmd.previous["version_id"]
                row = self._get(conn, doc, previous, Action.WRITE)
                if row["expired"] or row["state"] == State.REVOKED:
                    raise denied()
                self._bytes(row)
                if row["state"] == State.PUBLISHED:
                    self._generation(conn, row)
                return self._recheck(conn, doc, previous, Action.WRITE)
            if isinstance(data, Upload):
                space = self._space(conn, data.space_id, Action.WRITE)
                doc = uuid4()
                conn.execute(
                    text("""
                    INSERT INTO document(id,tenant_id,project_id,space_id,owner_id,trace_id)
                    VALUES(:doc,:tenant,:project,:space,:actor,:trace)
                """),
                    {**self._scope, "doc": doc, "space": space.space_id},
                )
                revision = number = 1
            else:
                if doc is None:
                    raise denied()
                latest = self._get(conn, doc, None, Action.WRITE, lock=True)
                check_revision(latest["revision"], data.expected_revision)
                revision, number = latest["revision"] + 1, latest["latest"] + 1
                conn.execute(
                    text("""
                    UPDATE document SET revision=:revision,latest=:number,trace_id=:trace
                    WHERE id=:doc AND tenant_id=:tenant AND project_id=:project
                """),
                    {**self._scope, "doc": doc, "revision": revision, "number": number},
                )
            raw = data.decode()
            validate_upload(data.filename, data.media_type, raw)
            blob, version = uuid4(), uuid4()
            digest = hashlib.sha256(raw).hexdigest()
            _lock_blob(conn, self._tenant, blob)
            self._blobs.put(self._tenant, blob, raw, digest)
            # 文件系统 I/O 期间权限可能已发生变化。写库前复核原授权目标，
            # 失败仅遗留没有权威引用的隔离字节，不把已撤权的内容登记到目录。
            if isinstance(data, Upload):
                self._space(conn, data.space_id, Action.WRITE)
            else:
                self._get(conn, doc, latest["version_id"], Action.WRITE)
            values = {
                **self._scope,
                "doc": doc,
                "blob": blob,
                "version": version,
                "size": len(raw),
                "digest": digest,
                "filename": data.filename,
                "media": data.media_type,
                "source": data.source_ref,
                "number": number,
                "retention": self._retention,
            }
            conn.execute(
                text("""
                INSERT INTO document_blob_ref(id,tenant_id,project_id,document_id,
                    trace_id,digest,size) VALUES(:blob,:tenant,:project,:doc,:trace,:digest,:size)
            """),
                values,
            )
            expires = conn.execute(
                text("""
                INSERT INTO document_version(id,tenant_id,project_id,document_id,version,
                    blob_id,trace_id,owner_id,filename,media_type,source_ref,retain_until)
                VALUES(:version,:tenant,:project,:doc,:number,:blob,:trace,:actor,:filename,
                    :media,:source,clock_timestamp()+:retention) RETURNING retain_until
            """),
                values,
            ).scalar_one()
            cmd.save(doc, revision, version)
            return DocumentVersion(
                space_id=target if isinstance(data, Upload) else latest["space_id"],
                document_id=doc,
                version_id=version,
                version=number,
                revision=revision,
                owner_id=self._actor,
                filename=data.filename,
                media_type=data.media_type,
                source_ref=data.source_ref,
                size=len(raw),
                retain_until=expires,
                classification=None,
                state=State.QUARANTINED,
                generation_id=None,
            )

    def _recheck(
        self, conn: Connection, doc: UUID, version: UUID, action: Action
    ) -> DocumentVersion:
        """耗时端口返回之后复核实时权限、版本与保留期。

        共享行锁不能阻止插入更高的策略版本，因此必须在回传数据前重新查询。
        """
        row = self._get(conn, doc, version, action)
        if row["expired"]:
            raise denied()
        return _view(row)

    def process(self, document_id: UUID, data: VersionCommand, key: str) -> DocumentVersion:
        """在隔离区进行可信扫描和分类。

        只将已核验原版标记为可处理，不启动解析或索引。
        """
        return self._transition(document_id, data, key, State.READY, Action.WRITE)

    def publish(self, document_id: UUID, data: VersionCommand, key: str) -> DocumentVersion:
        """发布已核验代际。

        发布权限、真实审批和索引检查分别执行。
        """
        return self._transition(document_id, data, key, State.PUBLISHED, Action.APPROVE)

    def reindex(self, document_id: UUID, data: ReindexCommand, key: str) -> DocumentVersion:
        """按明确的目标代际首次发布或原子切换已发布原版。

        只激活通过审核的既有候选，不引发模型调用。重投必须重新验证当前绑定，
        不能把已经被替换的代际再次设为活动状态。
        """
        return self._transition(
            document_id,
            data,
            key,
            State.PUBLISHED,
            Action.APPROVE,
            generation_id=data.target_generation_id,
        )

    def _publication(
        self, conn: Connection, row: RowMapping, generation_id: UUID | None
    ) -> GenerationRef:
        """核准首次发布或代际切换，拒绝客户端代替核验和审批。

        兼容只提供发布核验端口的目录。启用显式激活端口后，旧发布命令
        不得再凭同版候选的存在自动选择待发布代际。
        """
        if row["expired"] or row["state"] not in (State.READY, State.PUBLISHED):
            raise DomainError(ErrorCode.SCAN_REQUIRED, "原件尚不可用")
        if (
            row["classification"] is None
            or row["classification"] == DataLevel.D4_PROHIBITED
            or (
                self._space(conn, row["space_id"], Action.APPROVE).kind == ScopeKind.PUBLIC
                and row["classification"] != DataLevel.D1_PUBLIC
            )
        ):
            raise DomainError(ErrorCode.DATA_RESTRICTED, "密级不允许发布")
        self._bytes(row)
        if generation_id is None:
            if self._activate is not None:
                raise DomainError(ErrorCode.INDEX_NOT_READY, "请指定待激活的索引代际")
            if row["state"] != State.READY:
                raise DomainError(ErrorCode.SCAN_REQUIRED, "原件尚不可用")
            return self._generation(conn, row)
        if self._activate is None or self._verify is None or not generation_id.int:
            raise DomainError(ErrorCode.INDEX_NOT_READY, "无法核验或激活索引代际")
        if row["generation_id"] == generation_id:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "目标代际已生效")
        original = self._original(row)
        level = DataLevel(row["classification"])
        result = self._activate(conn, original, level, generation_id, row["generation_id"])
        return verified_generation(original, level, result, generation_id, None)

    def revoke(self, document_id: UUID, data: VersionCommand, key: str) -> DocumentVersion:
        """撤销精确版本。

        即使原件丢失或扫描未完成也能立即撤销。
        """
        return self._transition(document_id, data, key, State.REVOKED, Action.ADMIN)

    def delete(self, document_id: UUID, data: VersionCommand, key: str) -> DocumentVersion:
        """以最新版本为前提为整份文档建立删除墓碑。

        原件的物理删除遵循独立保留策略，不通过请求直接清除。
        """
        return self._transition(document_id, data, key, State.DELETED, Action.ADMIN)

    def _retired_row(self, conn: Connection, retired: RetiredVersion) -> RowMapping:
        """以与删除相同的顺序锁定目录并复核项目、空间与精确原版的管理权。

        该路径仅用于处理墓碑，不读取原件，不要求仍有可见投影。
        """
        self._access.authorize(conn, self._project, Action.ADMIN, "1")
        row = self._get(
            conn,
            retired.document_id,
            retired.version_id,
            Action.ADMIN,
            lock=True,
            tombstone=True,
        )
        require_latest(conn, retired, row)
        return row

    @contextmanager
    def retired_scope(
        self, tombstone_id: UUID
    ) -> Iterator[tuple[Connection, RetiredVersion, UUID, UUID]]:
        """只授权当前最新且原版持续不可读的墓碑清理事务。

        文档排他锁与构建、投递、发布和整份删除互斥。旧撤销事件若已被删除
        覆盖必须终止，不能把原版缺失或权限变化解释为允许清空投影。
        """
        if type(tombstone_id) is not UUID or not tombstone_id.int:
            raise denied()
        with self._transaction("knowledge.retirement", tombstone_id, Action.ADMIN) as conn:
            retired = locate_retirement(conn, self._tenant, self._project, tombstone_id)
            self._retired_row(conn, retired)
            yield conn, retired, self._actor, self._access.trace_id
            self._retired_row(conn, retired)

    def purge_retired_blob(self, tombstone_id: UUID, *, authorize: DisposalApproval) -> UUID:
        """在两次受权事务间保存原件处置意图，确认处置后返回唯一回执。

        仅供受控维护工作进程调用。授权端口必须核实跨模块引用、保全要求、
        当前工作租约和真实批准，不允许由请求体提供批准号或放行标记。
        """
        if not isinstance(self._blobs, RetiringBlobs):
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "存储尚未配置受控处置")
        with self.retired_scope(tombstone_id) as (conn, retired, actor, trace):
            approval = disposal_approval(conn, retired, actor, authorize)
            intent = prepare_disposal(conn, retired, actor, trace, approval)
        # 两个事务之间保留可恢复的意图。若已撤权、处置批准变化或仍有依赖，
        # 第二次事务必须中止，不能凭第一次批准直接执行物理操作。
        with self.retired_scope(tombstone_id) as (conn, retired, actor, trace):
            _lock_blob(conn, self._tenant, intent.blob_id)
            approval = disposal_approval(conn, retired, actor, authorize)
            current = prepare_disposal(conn, retired, actor, trace, approval)
            if current.receipt != intent.receipt:
                raise DomainError(ErrorCode.STALE_FENCE, "处置意图已失效")
            row = self._retired_row(conn, retired)

            def checkpoint() -> None:
                """在改名、清空和登记结果前再次复核处置条件。

                文件系统和主库不能原子提交，中断重投只能对同一处置意图继续。
                """
                latest = self._retired_row(conn, retired)
                if (
                    not latest["expired"]
                    or latest["blob_id"] != current.blob_id
                    or disposal_approval(conn, retired, actor, authorize) != current.approval_id
                ):
                    raise DomainError(ErrorCode.STALE_FENCE, "处置条件或审批已发生变化")

            checkpoint()
            self._blobs.purge(
                self._tenant,
                current.blob_id,
                row["digest"],
                row["size"],
                current.receipt,
                completed=current.completed,
                checkpoint=checkpoint,
            )
            checkpoint()
            finish_disposal(conn, current, trace)
            return current.receipt

    def _transition(
        self,
        doc: UUID,
        data: VersionCommand,
        key: str,
        target: State,
        action: Action,
        *,
        generation_id: UUID | None = None,
    ) -> DocumentVersion:
        """锁文档后检查并发版本和状态，原子提交变更、事件和审计。

        重放只能回看仍满足原操作的状态，不触发二次扫描、审批或投递。
        """
        op = (
            "knowledge.reindex"
            if generation_id is not None
            else "knowledge." + target.value.lower()
        )
        with self._command(op, doc, action, data, key) as cmd:
            conn = cmd.conn
            row = self._get(
                conn,
                doc,
                data.version_id,
                action,
                lock=True,
                tombstone=cmd.previous is not None and target == State.DELETED,
            )
            if cmd.previous is not None:
                if row["state"] != target or (
                    generation_id is not None and generation_id != row["generation_id"]
                ):
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "命令结果已失效")
                if target in (State.READY, State.PUBLISHED):
                    if row["expired"]:
                        raise denied()
                    self._bytes(row)
                    if target == State.PUBLISHED:
                        self._generation(conn, row)
                    return self._recheck(conn, doc, data.version_id, action)
                return _view(row)
            check_revision(row["revision"], data.expected_revision)
            args = {**self._scope, "doc": doc, "version": data.version_id, "state": target.value}
            retiring: list[UUID] = []
            if target == State.READY:
                receipt = self._scan(row)
                args.update(scan=receipt.receipt_id, level=receipt.classification.value)
                conn.execute(
                    text("""
                    UPDATE document_version SET state=:state,scan_id=:scan,classification=:level
                    WHERE tenant_id=:tenant AND project_id=:project AND document_id=:doc
                      AND id=:version
                """),
                    args,
                )
            elif target == State.PUBLISHED:
                generation = self._publication(conn, row, generation_id)
                args.update(
                    generation=generation.generation_id,
                    approval=generation.approval_id,
                    prior=row["generation_id"],
                    old_state=row["state"],
                )
                # 代际端口已经在同一事务更新绑定。目录只允许从刚锁定的旧值切换，
                # 条件不满足时回滚绑定、审批引用及本命令的后续副作用。
                updated = conn.scalar(
                    text("""
                    UPDATE document_version SET state=:state,generation_id=:generation,
                        approval_id=:approval WHERE tenant_id=:tenant AND project_id=:project
                        AND document_id=:doc AND id=:version
                        AND state=:old_state AND generation_id IS NOT DISTINCT FROM :prior
                    RETURNING id
                """),
                    args,
                )
                if updated != data.version_id:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "原版代际已变化")
            else:
                if target == State.DELETED:
                    check_revision(row["latest"], row["version"])
                    # 整份删除会影响所有原版。最新版本的权限不能扩大到历史版本。
                    # 文档锁保证在枚举和统一写墓碑之间不会插入其他版本。
                    versions = conn.scalars(
                        text("""
                        SELECT id FROM document_version WHERE tenant_id=:tenant
                        AND project_id=:project AND document_id=:doc ORDER BY version
                    """),
                        args,
                    )
                    for version_id in versions:
                        self._access.authorize(conn, doc, Action.ADMIN, str(version_id))
                elif row["state"] == State.REVOKED:
                    raise DomainError(ErrorCode.REVOKED, "版本已撤销")
                retiring = list(
                    conn.scalars(
                        text("""
                    UPDATE document_version SET state=:state
                    WHERE tenant_id=:tenant AND project_id=:project AND document_id=:doc
                    AND (id=:version OR :state='DELETED') RETURNING id
                """),
                        args,
                    )
                )
            conn.execute(
                text("""
                UPDATE document SET revision=revision+1,trace_id=:trace,
                  deleted_at=CASE WHEN :state='DELETED' THEN clock_timestamp() ELSE deleted_at END
                WHERE tenant_id=:tenant AND project_id=:project AND id=:doc
            """),
                args,
            )
            current = self._get(
                conn, doc, data.version_id, action, tombstone=target == State.DELETED
            )
            if current["expired"] and target in (State.READY, State.PUBLISHED):
                raise denied()
            cmd.save(doc, current["revision"], data.version_id)
            if target in (State.REVOKED, State.DELETED):
                # 原版、文档修订、命令回执和墓碑事件必须同事务提交。只按 UPDATE
                # 实际返回的原版登记，不能用最新版事件代替历史版本的清理依据。
                if len(retiring) != (row["latest"] if target == State.DELETED else 1):
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "终态原版集合不完整")
                record_retirements(
                    conn,
                    self._tenant,
                    self._project,
                    doc,
                    retiring,
                    current["revision"],
                    target,
                    self._actor,
                    self._access.trace_id,
                )
                for version_id in retiring:
                    self._access.authorize(conn, doc, Action.ADMIN, str(version_id))
            if target == State.PUBLISHED:
                # 显式激活和外部索引首发都须在事件写入后活检。单次回执
                # 不足以证明提交时的活动绑定和签核仍有效，失败则原子回滚。
                self._generation(conn, current)
                return self._recheck(conn, doc, data.version_id, action)
            return _view(current)

    def _scan(self, row: RowMapping) -> ScanReceipt:
        """隔离区复核格式，核验安全判定的输入绑定和密级。

        未知、超时、拒绝或引用不符都不释放文件。扫描器必须自行执行资源隔离和超时。
        """
        if row["state"] != State.QUARANTINED or row["expired"]:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "无法扫描此版本")
        if self._scanner is None:
            raise DomainError(ErrorCode.SCAN_REQUIRED, "未配置可信扫描")
        data = self._bytes(row)
        validate_upload(row["filename"], row["media_type"], data)
        original = self._original(row)
        return verified_scan(original, self._scanner(original, data))

    def ready_event(self, event_id: UUID) -> tuple[UUID, UUID]:
        """从真实的扫描完成命令定位待解析原版。

        消息只提供定位。工作进程还需按原主体重新取得受信凭据，不能把队列当授权。
        """
        with self._transaction("knowledge.parse.event", event_id, Action.READ) as conn:
            row = conn.execute(
                text("""
                SELECT resource_id,version_id FROM knowledge_command
                WHERE tenant_id=:tenant AND project_id=:project AND actor_id=:actor
                AND id=:event AND operation='knowledge.ready'
            """),
                {**self._scope, "event": event_id},
            ).first()
            if row is None:
                raise denied()
            self._get(conn, row.resource_id, row.version_id, Action.WRITE)
            return row.resource_id, row.version_id

    @contextmanager
    def processing_source(
        self, document_id: UUID, version_id: UUID, operation: str, access: "PgAccess"
    ) -> Iterator[tuple[Connection, Original, DocumentVersion, bytes]]:
        """向受信下游提供同一事务中的授权原件、来源和分类。

        获取原件和登记解析结果分别使用短事务，解析期间不持锁。对授权和保留
        的复核持续至结果写入之后，撤权或到期会使跨模块写入与成功审计一并回滚。
        """
        if access is not self._access or operation not in {
            "parse.prepare",
            "parse.commit",
            "parse.read",
            "clean.prepare",
            "clean.commit",
            "clean.read",
            "clean.review",
            "clean.compare",
            "chunk.prepare",
            "chunk.commit",
            "chunk.read",
            "index.prepare",
            "index.commit",
            "index.inspect",
            "index.read",
        }:
            raise denied()
        # 质量报告只需原件读取权。异常处置与原文对照还要验证项目、空间、
        # 文档和指定版本的复核权限，不能让清洗执行权隐含签核权。
        action = {
            "parse.read": Action.READ,
            "clean.read": Action.READ,
            "chunk.read": Action.READ,
            "index.read": Action.READ,
            "clean.review": Action.APPROVE,
            "clean.compare": Action.APPROVE,
        }.get(operation, Action.WRITE)
        with self._transaction(operation, version_id, Action.READ) as conn:
            row = self._get(conn, document_id, version_id, Action.READ)
            require_readable(State(row["state"]), row["classification"], row["generation_id"], None)
            if operation == "index.read" and row["state"] != State.PUBLISHED:
                raise DomainError(ErrorCode.INDEX_NOT_READY, "原版尚未发布")
            if action != Action.READ:
                self._access.authorize(conn, self._project, action, "1")
                self._get(conn, document_id, version_id, action)
            # 有权维护原件的所有者需要能够从失效投影恢复。只有写权入口可以
            # 不依赖旧索引可用性，读取仍须在操作前后核验当前代际和真实批准。
            maintenance = operation in {"index.prepare", "index.commit", "index.inspect"}
            if row["state"] == State.PUBLISHED and not maintenance:
                self._generation(conn, row)
            data = self._bytes(row)
            self._recheck(conn, document_id, version_id, Action.READ)
            yield conn, self._original(row), _view(row), data
            if row["state"] == State.PUBLISHED and not maintenance:
                self._generation(conn, row)
            if action != Action.READ:
                self._access.authorize(conn, self._project, action, "1")
                self._get(conn, document_id, version_id, action)
            self._recheck(conn, document_id, version_id, Action.READ)

    def progress(
        self,
        versions: tuple[UUID, ...],
        recorded: Callable[[Connection, UUID, UUID, tuple[UUID, ...]], set[UUID]],
    ) -> BatchProgress:
        """在同一授权事务查询指定原版的处理进度。

        原版编号由目录映射至文档。逐项执行与单版查询相同的实时权限检查，
        任一不可见就拒绝整批，避免部分返回暴露其他主体的资料是否存在。
        """
        if not 1 <= len(versions) <= 20 or len(set(versions)) != len(versions):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "批次长度或原版标识无效")
        with self._transaction("knowledge.progress", self._project, Action.READ) as conn:
            documents: dict[UUID, UUID] = dict(
                conn.execute(
                    text("""
                        SELECT id,document_id FROM document_version
                        WHERE tenant_id=:tenant AND project_id=:project AND id=ANY(:versions)
                    """),
                    {**self._scope, "versions": list(versions)},
                )
                .tuples()
                .all()
            )
            if len(documents) != len(versions):
                raise denied()
            # 在调用解析端口前锁定目录并校验可见性。只查询当前修订有无登记，
            # 不为统计读取原件、解析正文或触发重试。
            for version in versions:
                row = self._get(conn, documents[version], version, Action.READ)
                if row["state"] == State.PUBLISHED:
                    self._generation(conn, row)
            parsed = recorded(conn, self._tenant, self._project, versions)
            items = []
            for version in versions:
                doc = documents[version]
                row = self._get(conn, doc, version, Action.READ)
                if row["state"] == State.PUBLISHED:
                    self._generation(conn, row)
                    self._recheck(conn, doc, version, Action.READ)
                state = State(row["state"])
                items.append(
                    VersionProgress(
                        document_id=doc,
                        version_id=version,
                        state=state,
                        parsed=state != State.QUARANTINED and version in parsed,
                    )
                )
            return BatchProgress(
                items=tuple(items),
                scanned=sum(item.state != State.QUARANTINED for item in items),
                parsed=sum(item.parsed for item in items),
            )

    def describe(self, document_id: UUID, version_id: UUID) -> DocumentVersion:
        """按精确版本读取可见的原版元数据。

        已发布资料也必须重新核验当前代际和授权。
        """
        with self._transaction("knowledge.describe", document_id, Action.READ) as conn:
            row = self._get(conn, document_id, version_id, Action.READ)
            if row["state"] == State.PUBLISHED:
                self._generation(conn, row)
                return self._recheck(conn, document_id, version_id, Action.READ)
            return _view(row)

    def read(
        self, document_id: UUID, version_id: UUID, *, generation_id: UUID | None = None
    ) -> bytes:
        """原件下载及检索引用的共同读取边界。

        下载允许有写权的所有者读取已扫描原件，检索必须同时指定已发布的精确代际。
        返回前再次核对凭据、授权、保留期和发布有效性。
        """
        with self._transaction("knowledge.read", document_id, Action.READ) as conn:
            row = self._get(conn, document_id, version_id, Action.READ)
            require_readable(
                State(row["state"]), row["classification"], row["generation_id"], generation_id
            )
            data = self._bytes(row)
            if row["state"] == State.PUBLISHED:
                self._generation(conn, row)
            self._recheck(conn, document_id, version_id, Action.READ)
            return data
