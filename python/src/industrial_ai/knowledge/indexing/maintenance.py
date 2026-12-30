"""基于主库版本的双向对账、异步修复和撤销清理。

运行时从事件中取得工作定位，每页重新打开权威范围。网络投递位于事务外，
按代际串行，修复前后都要核验当前版本、主体、批准和租约。
"""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import payload_hash_of
from industrial_ai.knowledge.indexing import inventory, repair_store, repairs, repository
from industrial_ai.knowledge.indexing.contracts import (
    EmbeddingSpace,
    IndexGeneration,
    IndexOrigin,
    PointPage,
)
from industrial_ai.knowledge.indexing.qdrant import QdrantProjection
from industrial_ai.knowledge.indexing.repair_store import Difference, Scan
from industrial_ai.knowledge.indexing.service import Check, Policy, Scope, Source, require_policy
from industrial_ai.knowledge.indexing.writer import serial


@dataclass(frozen=True, slots=True)
class RetiredScope:
    """由目录在锁定终态后提供的最小授权范围。

    不传递任何已撤销正文、对象路径或外发凭据。
    """

    tombstone_id: UUID
    tenant_id: UUID
    project_id: UUID
    knowledge_space_id: UUID
    document_id: UUID
    version_id: UUID
    revision: int
    state: str

    def covers(self, origin: IndexOrigin) -> bool:
        """核对已授权墓碑与精确代际的原版身份。

        已有删除墓碑也不能扩大到同文档的其他原版。
        """
        return (
            self.tenant_id,
            self.project_id,
            self.knowledge_space_id,
            self.document_id,
            self.version_id,
        ) == (
            origin.tenant_id,
            origin.project_id,
            origin.knowledge_space_id,
            origin.document_id,
            origin.version_id,
        )


type Retired = Callable[[UUID], AbstractContextManager[tuple[Connection, RetiredScope, UUID, UUID]]]
type Approval = Callable[
    [Connection, Scan, IndexGeneration, EmbeddingSpace, tuple[Difference, ...]], UUID | None
]


@dataclass(frozen=True, slots=True)
class _Page:
    """持有目录和代际授权的一次短事务。

    退出上下文后仅可使用值对象，不能向外部传递数据库连接。
    """

    conn: Connection
    generation: IndexGeneration
    space: EmbeddingSpace
    scan: Scan
    trace: UUID


def _revision(conn: Connection, origin: IndexOrigin) -> int:
    """精确检查版本、保留期、知识空间和最新墓碑，冻结文档修订。

    主库目录已持有文档锁。不能把迟到的修复当作被撤销原版的恢复操作。
    """
    revision = conn.scalar(
        text("""
        SELECT d.revision FROM document d JOIN document_version v
          ON (v.tenant_id,v.project_id,v.document_id)=(d.tenant_id,d.project_id,d.id)
        WHERE d.id=:document_id AND d.tenant_id=:tenant_id AND d.project_id=:project_id
          AND d.space_id=:knowledge_space_id AND v.id=:version_id AND d.deleted_at IS NULL
          AND v.classification=:classification AND v.state IN ('READY','PUBLISHED')
          AND v.retain_until>clock_timestamp()
          AND NOT EXISTS(SELECT 1 FROM projection_tombstone t WHERE t.version_id=v.id)
        FOR SHARE OF d
    """),
        origin.model_dump(),
    )
    if revision is None:
        raise DomainError(ErrorCode.REVOKED, "资料已失效，拒绝恢复投影")
    return int(revision)


class IndexMaintenance:
    """仅由受信工作进程装配的索引维护入口。

    初扫仅产生报告和待修复的事务发件箱事件。扫描、事件消费和原件处置
    分开授权，调用方不能通过传入正文、向量或任意点号直接删除。
    """

    def __init__(
        self,
        *,
        engine: Engine,
        source: Source,
        scope: Scope,
        retired: Retired,
        resolve: Callable[[UUID], Scan],
        target: QdrantProjection,
        policy: Policy,
        approve: Approval,
        orphan_delay: timedelta,
    ) -> None:
        """绑定受信目录、目标端口、部署方批准的孤儿观察时长和处置审批。

        延迟必须是正值。已撤销或删除的原件按独立的墓碑授权清理。
        """
        if orphan_delay <= timedelta(0):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "孤儿观察期必须为正")
        self._engine = engine
        self._source = source
        self._scope = scope
        self._retired = retired
        self._resolve = resolve
        self._target = target
        self._policy = policy
        self._approve = approve
        self._delay = orphan_delay

    def scan(
        self,
        document_id: UUID,
        version_id: UUID,
        chunk_set_id: UUID,
        generation_id: UUID,
        *,
        request_id: UUID,
        checkpoint: Check,
    ) -> Scan:
        """按精确集合启动或续扫在用代际，报告待处理事件或最终结果。

        首次及恢复时经目录、解析、清洗和整份切片集合核对。
        尚在构建的代际必须由原构建请求处理未决回执。
        """
        checkpoint()
        with self._source(document_id, version_id, chunk_set_id, "index.inspect") as (
            conn,
            source,
            actor,
            trace,
        ):
            origin = source.origin()
            if (origin.document_id, origin.version_id, origin.chunk_set_id) != (
                document_id,
                version_id,
                chunk_set_id,
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "对账来源不匹配")
            generation, space = repository.fetch(conn, origin, generation_id, lock=True)
            require_policy(self._policy, conn, origin, actor, space, "verify")
            if generation.state == "BUILDING" or generation.expected_count != len(source.chunks):
                raise DomainError(ErrorCode.INDEX_NOT_READY, "代际未完成投递")
            scan = repair_store.begin(
                conn, generation, request_id, actor, trace, _revision(conn, origin), None
            )
        return self._walk(scan, checkpoint)

    def scan_retired(
        self, tombstone_id: UUID, *, checkpoint: Check, request_id: UUID | None = None
    ) -> Iterator[Scan]:
        """按墓碑枚举该原版全部代际，包括未发布或投递中断的候选。

        用事务发件箱的墓碑编号可恢复旧任务。周期清扫另给新的稳定请求号，
        用于发现目标侧延迟落地的写入。枚举不读取已撤销的正文或原件字节。
        """
        after = 0
        while True:
            checkpoint()
            with self._retired(tombstone_id) as (conn, scope, actor, trace):
                if scope.tombstone_id != tombstone_id:
                    raise DomainError(ErrorCode.ACL_DENIED, "清理墓碑不匹配")
                if after == 0 and request_id is None:
                    self._retirement_event(conn, scope)
                # 终态禁止新增代际。构建顺序由主库分配，始终从同一版的
                # 上一项继续，重投已完成项时只返回原扫描结果。
                row = conn.execute(
                    text("""
                    SELECT id,chunk_set_id,classification FROM index_generation
                    WHERE version_id=:version AND document_id=:doc AND tenant_id=:tenant
                      AND project_id=:project AND knowledge_space_id=:space AND build_order>:after
                    ORDER BY build_order LIMIT 1
                """),
                    dict(
                        tenant=scope.tenant_id,
                        project=scope.project_id,
                        doc=scope.document_id,
                        version=scope.version_id,
                        space=scope.knowledge_space_id,
                        after=after,
                    ),
                ).first()
                if row is None:
                    return
                origin = IndexOrigin(
                    tenant_id=scope.tenant_id,
                    project_id=scope.project_id,
                    document_id=scope.document_id,
                    version_id=scope.version_id,
                    knowledge_space_id=scope.knowledge_space_id,
                    chunk_set_id=row.chunk_set_id,
                    classification=row.classification,
                )
                generation, _ = repository.fetch(conn, origin, row.id, lock=True)
                scan = repair_store.begin(
                    conn,
                    generation,
                    request_id or tombstone_id,
                    actor,
                    trace,
                    scope.revision,
                    tombstone_id,
                )
                after = generation.build_order
            yield self._walk(scan, checkpoint)

    @staticmethod
    def _retirement_event(conn: Connection, scope: RetiredScope) -> None:
        """只有与墓碑完全相符的真实投递可以触发事件路径。

        迁移前的终态没有伪造的发件箱消息，须通过指定请求号的周期清扫进入。
        """
        signature = conn.scalar(
            text("""
            SELECT e.payload_hash FROM outbox_event e JOIN outbox_delivery d
              ON e.tenant_id=d.tenant_id AND e.event_id=d.event_id
            WHERE e.tenant_id=:tenant AND e.event_id=:event AND d.target='knowledge'
              AND e.aggregate_type='projection_tombstone' AND e.aggregate_id=:version
              AND e.aggregate_version=:revision AND e.operation='knowledge.retired'
        """),
            dict(
                tenant=scope.tenant_id,
                event=str(scope.tombstone_id),
                version=scope.version_id,
                revision=scope.revision,
            ),
        )
        if signature != payload_hash_of(
            dict(
                tombstone_id=str(scope.tombstone_id),
                version_id=str(scope.version_id),
                revision=scope.revision,
                state=scope.state,
            )
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "墓碑事件与原版修订不一致")

    def sweep(
        self,
        document_id: UUID,
        version_id: UUID,
        chunk_set_id: UUID,
        *,
        request_id: UUID,
        checkpoint: Check,
    ) -> Iterator[Scan]:
        """按本轮起始构建序号上界，逐页清扫受权集合内各个已完成的代际。

        定时触发由运行时负责。一轮复用同一请求号，已经完成的代际不重复投递。
        新建及仍在构建的代际留给以后各轮，禁止触碰未确认的模型调用。
        """
        after = 0
        ceiling = None
        while True:
            checkpoint()
            with self._scope(document_id, version_id, chunk_set_id, "index.inspect") as (
                conn,
                _,
                _,
            ):
                args = dict(doc=document_id, version=version_id, chunk_set=chunk_set_id)
                if ceiling is None:
                    ceiling = conn.scalar(
                        text("""
                        SELECT coalesce(max(build_order),0) FROM index_generation
                        WHERE document_id=:doc AND version_id=:version AND chunk_set_id=:chunk_set
                    """),
                        args,
                    )
                rows = conn.execute(
                    text("""
                    SELECT id,build_order FROM index_generation WHERE document_id=:doc
                      AND version_id=:version AND chunk_set_id=:chunk_set AND state<>'BUILDING'
                      AND build_order>:after AND build_order<=:ceiling ORDER BY build_order LIMIT 64
                """),
                    dict(**args, after=after, ceiling=ceiling),
                ).all()
            if not rows:
                return
            for row in rows:
                yield self.scan(
                    document_id,
                    version_id,
                    chunk_set_id,
                    row.id,
                    request_id=request_id,
                    checkpoint=checkpoint,
                )
                after = row.build_order

    @contextmanager
    def _context(self, scan: Scan) -> Iterator[tuple[Connection, int, UUID, UUID]]:
        """按原有入口重新授权，撤销清理不能回退到普通读取端口。

        主库锁顺序始终为文档、代际、游标，退出前目录再次核实主体权限。
        """
        origin = scan.origin()
        if scan.tombstone_id is None:
            with self._scope(
                scan.document_id, scan.version_id, scan.chunk_set_id, "index.commit"
            ) as (conn, actor, trace):
                yield conn, _revision(conn, origin), actor, trace
        else:
            with self._retired(scan.tombstone_id) as (conn, retired, actor, trace):
                if retired.tombstone_id != scan.tombstone_id or not retired.covers(origin):
                    raise DomainError(ErrorCode.ACL_DENIED, "清理范围不一致")
                yield conn, retired.revision, actor, trace

    @contextmanager
    def _page(self, ref: Scan) -> Iterator[_Page]:
        """按稳定定位重读代际和游标，禁止旧任务跨文档或代际修订继续。

        报告已封存的终态只允许读取历史结果，不能成为下一轮的修复授权。
        """
        with self._context(ref) as (conn, revision, actor, trace):
            origin = ref.origin()
            generation, space = repository.fetch(conn, origin, ref.generation_id, lock=True)
            scan = repair_store.load(conn, ref.id)
            if (
                scan.actor_id != actor
                or scan.tombstone_id != ref.tombstone_id
                or scan.generation_id != ref.generation_id
                or scan.origin() != origin
            ):
                raise DomainError(ErrorCode.ACL_DENIED, "对账工作身份不一致")
            if scan.phase not in ("DONE", "BLOCKED") and (
                scan.document_revision != revision
                or scan.generation_revision != generation.revision
            ):
                raise DomainError(ErrorCode.STALE_FENCE, "版本已更新，请在下一轮重新扫描")
            if scan.tombstone_id is None:
                require_policy(self._policy, conn, origin, actor, space, "verify")
            yield _Page(conn, generation, space, scan, trace)

    def _read_target(
        self,
        scan: Scan,
        space: EmbeddingSpace,
        generation: IndexGeneration,
        sample: set[UUID],
        check: Check,
    ) -> tuple[PointPage, dict[UUID, bool]]:
        """仅在首次目标页允许将明确丢失的集合视为待重建。

        翻页中消失不能用空尾页封存。按真实点号抽查首中尾，撤销清理无需
        为已撤销资料发起可见性查询。
        """
        check()
        if scan.target_after is None and not self._target.exists(space):
            return PointPage(points=(), next_cursor=None), {}
        page = self._target.scroll(
            space, scan.generation_id, scan.target_after, min(97, 1048576 // space.dimensions)
        )
        probes = {}
        if scan.tombstone_id is None:
            for point in page.points:
                inventory.in_scope(generation, space, point.payload)
                if point.point_id in sample:
                    check()
                    probes[point.point_id] = self._target.probe(space, point)
        return page, probes

    def _walk(self, ref: Scan, checkpoint: Check) -> Scan:
        """每次提交一个完整页面，故障后以同一请求恢复。

        主库与目标端的往返分开，各次翻页之间允许撤销和版本切换。
        网络等待不占用目录行锁，回写前必须重新打开目录并核对修订。
        """
        while True:
            checkpoint()
            with serial(self._engine, ref.generation_id) as held:
                with self._page(ref) as page:
                    scan = page.scan
                    if scan.phase not in ("SOURCE", "TARGET"):
                        return scan
                    if scan.phase == "SOURCE":
                        after = inventory.source_page(
                            page.conn,
                            page.generation,
                            page.space,
                            scan.id,
                            scan.cycle,
                            scan.source_after,
                            scan.tombstone_id is not None,
                        )
                        repair_store.advance_source(
                            page.conn, scan, after, page.generation.expected_count
                        )
                        continue
                    # 抽查对象必须来自可信全量清单，远端伪造或重复序号不能
                    # 改变抽查范围，也不能迫使工作进程对每个孤儿执行向量搜索。
                    total = page.generation.expected_count
                    sample = set(
                        page.conn.scalars(
                            text("""
                        SELECT point_id FROM reconcile_item WHERE scan_id=:scan AND cycle=:cycle
                            AND ordinal IN (1,:middle,:last)
                    """),
                            dict(
                                scan=scan.id, cycle=scan.cycle, middle=(total + 1) // 2, last=total
                            ),
                        )
                    )
                    if len(sample) != min(3, total):
                        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "抽查来源不完整")

                def check() -> None:
                    """目标翻页和抽查前复核租约与主库会话。

                    任何一方失效都禁止写入本页结论。
                    """
                    checkpoint()
                    held()

                target, probes = self._read_target(scan, page.space, page.generation, sample, check)
                check()
                with self._page(scan) as current:
                    if current.scan.revision != scan.revision:
                        raise DomainError(ErrorCode.STALE_FENCE, "对账页已失效")
                    inventory.observe(
                        current.conn,
                        current.generation,
                        current.space,
                        scan.id,
                        scan.cycle,
                        target.points,
                        probes,
                        scan.tombstone_id is not None,
                    )
                    repair_store.advance_target(
                        current.conn,
                        current.generation,
                        scan,
                        target.next_cursor,
                        len(target.points),
                        self._delay,
                    )

    def _allowed(self, page: _Page, items: tuple[Difference, ...]) -> UUID:
        """处置批准需覆盖实际差异、当前主体、用途、依赖及保留要求。

        已验证的索引或已登记的墓碑不自动授予实际写入和清理权限。
        """
        scan = page.scan
        if scan.phase != "PENDING" or not scan.due:
            raise DomainError(ErrorCode.STALE_FENCE, "修复计划尚未生效或已结束")
        if scan.tombstone_id is None:
            require_policy(
                self._policy, page.conn, scan.origin(), scan.actor_id, page.space, "project"
            )
        try:
            approval = self._approve(page.conn, scan, page.generation, page.space, items)
        except DomainError:
            raise
        except Exception:
            # 审批依赖不可用时既不能执行，也不能把外部响应内容写入审计。
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "无法复核索引处置批准") from None
        if not isinstance(approval, UUID) or not approval.int:
            raise DomainError(ErrorCode.APPROVAL_REQUIRED, "缺少有效索引处置批准")
        return approval

    def _batch(self, ref: Scan, check: Check) -> Scan:
        """以冻结动作和两次回源执行一批，完成后提交明确回执。

        目标回读、外部写入、最终回读都在短事务之间。中途撤销会使
        本批无法登记完成，墓碑清扫会独立回收可能迟到的投影。
        """
        check()
        with self._page(ref) as page:
            scan = page.scan
            if scan.phase != "PENDING":
                return scan
            if not scan.due:
                raise DomainError(ErrorCode.INDEX_NOT_READY, "未到孤儿复核时间", retryable=True)
            items = repair_store.pending_items(
                page.conn, scan, min(64, 1048576 // page.space.dimensions)
            )
            if not items:
                repair_store.rescan(page.conn, scan)
                return repair_store.load(page.conn, scan.id)
            approval = self._allowed(page, items)
        check()
        keys = tuple(item.point_id for item in items)
        observed = self._target.lookup(page.space, keys) if self._target.exists(page.space) else {}
        check()
        with self._page(scan) as current:
            if self._allowed(current, items) != approval:
                raise DomainError(ErrorCode.APPROVAL_REQUIRED, "处置批准发生变化")
            changes = repairs.prepare(
                current.conn, current.generation, current.space, scan, items, observed
            )

        def revalidate() -> None:
            """在实际投递和分批删除之前重新确认操作权限。

            目标查询可能跨过撤权或墓碑提交时刻，不能只依赖开始时的检查。
            """
            check()
            with self._page(scan) as latest:
                if (
                    latest.scan.revision != scan.revision
                    or self._allowed(latest, items) != approval
                ):
                    raise DomainError(ErrorCode.STALE_FENCE, "索引处置依据已失效")
            check()

        repairs.apply_changes(self._target, scan.generation_id, page.space, changes, revalidate)
        with self._page(scan) as final:
            if self._allowed(final, items) != approval:
                raise DomainError(ErrorCode.APPROVAL_REQUIRED, "未能确认处置批准")
            repair_store.complete(final.conn, scan, items, approval, final.trace)
        return scan

    def consume(self, event_id: UUID, *, checkpoint: Check) -> Scan:
        """消费真实修复事件并进行一次独立复查。重复事件返回同一已封存结果。

        审批、租约、文档或主库修订发生变化时停止。复查仍有差异返回 BLOCKED，
        新的处置须由后续清扫产生，不能递归派生修复事件。
        """
        checkpoint()
        ref = self._resolve(event_id)
        while True:
            checkpoint()
            with serial(self._engine, ref.generation_id) as held:

                def check() -> None:
                    """每次外部副作用前确认租约和代际写入权。

                    主库会话失效时不继续派发后续动作。
                    """
                    checkpoint()
                    held()

                result = self._batch(ref, check)
            if result.phase != "PENDING":
                return self._walk(result, checkpoint)
