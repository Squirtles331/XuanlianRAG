"""M18 私有召回、版本化投影及可恢复对账。

只消费主库中已登记的授权引用和已完成的向量结果。所有外部调用在 M09
另行调度，本模块的事务端口只能从同库读取，禁止在事务锁内发起网络请求。
"""

from collections.abc import Callable
from datetime import UTC, timedelta
from hashlib import sha256
from typing import TYPE_CHECKING, NamedTuple
from uuid import UUID

from pydantic import Field
from sqlalchemy import Connection, RowMapping, text

from industrial_ai.capabilities.memory.contracts import (
    MemoryRevision,
    MemoryScope,
    MemoryValue,
    _Data,
)
from industrial_ai.capabilities.memory.ranking import (
    Embedding,
    Match,
    Recall,
    RecallProfile,
    rank,
)
from industrial_ai.capabilities.memory.service import MemoryService, _deny, _now, digest, scope_hash
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import payload_hash_of
from industrial_ai.knowledge.context.contracts import ContextSlot, Level
from industrial_ai.knowledge.indexing.contracts import Vector
from industrial_ai.platform.security.contracts import Action

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


type ProfileCheck = Callable[[Connection, "PgAccess", MemoryScope, RecallProfile, str], bool]
type VectorReader = Callable[
    [Connection, "PgAccess", MemoryScope, RecallProfile, UUID | None, str], Embedding | None
]
type ContentReader = Callable[[Connection, "PgAccess", MemoryScope, MemoryValue], tuple[str, Level]]


class Sweep(_Data):
    """持久扫描的累计分母和修复计数。

    同版本异摘要及目标超前只记冲突，禁止自动覆盖。未完成页不推进游标。
    """

    pages: int = Field(default=0, ge=0)
    sources: int = Field(default=0, ge=0)
    targets: int = Field(default=0, ge=0)
    missing: int = Field(default=0, ge=0)
    outdated: int = Field(default=0, ge=0)
    orphaned: int = Field(default=0, ge=0)
    purged: int = Field(default=0, ge=0)
    conflicts: int = Field(default=0, ge=0)
    done: bool = False


class _Target(NamedTuple):
    """派生投影的不可变对比集合。

    只有已经核准的有效版本才可能携带向量。
    """

    state: str
    space: UUID | None
    vector: Vector | None
    checksum: str | None


def _revision(row: RowMapping) -> MemoryRevision:
    """从权威表重建版本并核对全部字段的原登记摘要。

    删除和停用应为无内容记录，不能切回上一个活动版。
    """
    value = MemoryService._value(row) if row["binding"] is not None else None
    rev = MemoryRevision(
        memory_id=row["memory_id"],
        revision=row["revision"],
        state=row["state"],
        valid_from=row["valid_from"].astimezone(UTC),
        value=value,
        decision_id=row["decision_id"],
        candidate_id=row["candidate_id"],
    )
    if digest(rev.model_dump(mode="json")) != row["revision_hash"]:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "记忆版本摘要异常")
    return rev


def _checksum(vector: Vector) -> str:
    """以向量分量规范编码计算摘要。

    按数据库可逆的双精度浮点编码复核，不在日志中暴露向量。
    """
    return digest({"components": vector})


class MemoryRetrieval:
    """绑定固定画像、当前权限及只读端口的召回与投影服务。

    词法模式无需向量读取端。启用语义画像必须提供已批准向量的只读端口，
    该端口以对象号和原字面摘要定位结果，查询向量的对象号为空。
    """

    def __init__(
        self,
        service: MemoryService,
        profile: RecallProfile,
        guard: ProfileCheck,
        content: ContentReader,
        vectors: VectorReader | None = None,
    ) -> None:
        """以受信发布的画像装配，不接受请求覆盖画像。

        缺少必要授权或读取能力时不允许启用。
        """
        self.service = service
        self.profile = RecallProfile.model_validate(profile)
        self.guard = guard
        self.content = content
        self.vectors = vectors
        if (
            not callable(guard)
            or not callable(content)
            or (self.profile.space_id is not None and not callable(vectors))
        ):
            raise DomainError(ErrorCode.NODE_DISABLED, "缺少记忆召回端口")

    def _bind(self, conn: Connection, scope: MemoryScope, operation: str) -> str:
        """逐次复核画像版本、会话、目的、项目及其使用或维护权限。

        无须访问正文的空范围也必须经过权限核验。
        """
        svc = self.service
        self.profile.bind(scope)
        svc._check(conn, scope, operation)
        if self.guard(conn, svc.access, scope, self.profile, operation) is not True:
            raise _deny()
        action = Action.READ if operation == "recall" else Action.WRITE
        svc.access.authorize(conn, svc._project, action, "1")
        return scope_hash(svc._tenant, svc._project, svc._owner, scope)

    def _vector(
        self, conn: Connection, scope: MemoryScope, ref: UUID | None, expected: str
    ) -> Vector | None:
        """读取受控的已完成向量结果，不启动外发或隐式推理。

        缺失与错误分开处理。错空间、垃圾数据和撤权都不能被当作缺失降级。
        """
        if self.vectors is None or self.profile.space_id is None:
            return None
        item = self.vectors(conn, self.service.access, scope, self.profile, ref, expected)
        if item is None:
            return None
        return Embedding.model_validate(item).require(self.profile, expected)

    def _projected(
        self,
        conn: Connection,
        bound: str,
        memory_id: UUID,
        revision: int,
        revision_hash: str,
        value: MemoryValue,
    ) -> Vector | None:
        """只有现版、未隔离、精确匹配画像的向量可以参加语义排名。

        派生目标从不决定召回候选或正文可见性。摘要异常时直接阻断。
        """
        if self.profile.space_id is None:
            return None
        row = (
            conn.execute(
                text("""
            SELECT revision_hash,vector,vector_hash FROM memory_projection
            WHERE scope_hash=:scope AND memory_id=:memory AND revision=:revision
              AND space_id=:space AND state='active' AND orphaned_at IS NULL
        """),
                {
                    "scope": bound,
                    "memory": memory_id,
                    "revision": revision,
                    "space": self.profile.space_id,
                },
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None
        vector = tuple(row["vector"])
        if row["revision_hash"] != revision_hash or _checksum(vector) != row["vector_hash"]:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "记忆向量投影摘要冲突")
        return Embedding(
            space_id=self.profile.space_id, input_hash=value.value_hash, vector=vector
        ).require(self.profile, value.value_hash)

    def recall(self, scope: MemoryScope, query: str) -> Recall:
        """独立受控读取入口，每次重新获取主库状态。

        外发场景须通过 for_context 同事务重新装配，禁止发送缓存的旧记忆槽。
        """
        scope = MemoryScope.model_validate(scope)
        with self.service._tx("recall", scope.agent_id, Action.READ) as conn:
            return self.for_context(conn, scope, query)

    def for_context(self, conn: Connection, scope: MemoryScope, query: str) -> Recall:
        """为 M17 装配器返回记忆槽。查询及发送前均需调用此方法。

        先核准范围，再逐条核准现版及其来源。预占正文的字节数有界，
        过期、撤销、正文变化或模型画像失效时拒绝整批交付。
        """
        svc = self.service
        scope = MemoryScope.model_validate(scope)
        if type(query) is not str or not query.strip() or len(query) > 2048 or "\x00" in query:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "记忆召回问题无效")
        if conn.engine is not svc.engine or not conn.in_transaction():
            raise _deny()
        svc.access.authorize(conn, svc._project, Action.READ, "1")
        bound = self._bind(conn, scope, "recall")
        # 分页读取只使用现有受权记录查询。容量不足报告规划问题，不按首屏偏序截断。
        matches: list[Match] = []
        values: list[tuple[UUID, MemoryValue]] = []
        cursor = None
        total = 0
        while True:
            rows = svc._page(conn, scope, False, cursor, 50)
            if len(matches) + len(rows) > self.profile.max_candidates:
                raise DomainError(ErrorCode.PLAN_LIMIT, "记忆候选超出画像容量")
            for row in rows[:50]:
                rev = _revision(row)
                value = rev.value
                if value is None:
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "记忆内容缺失")
                svc._check(conn, scope, "recall", row["field_id"], value)
                body, level = self.content(conn, svc.access, scope, value)
                if type(body) is not str or sha256(body.encode()).hexdigest() != value.value_hash:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "记忆原文字面不符")
                total += len(body.encode())
                if total > 16 * 1024 * 1024:
                    raise DomainError(ErrorCode.PLAN_LIMIT, "记忆正文容量超限")
                slot = ContextSlot(
                    slot_id=value.value_ref,
                    source_version=value.value_hash,
                    kind="memory",
                    priority="relevant",
                    text=body,
                    classification=level,
                )
                vector = self._projected(
                    conn, bound, rev.memory_id, rev.revision, row["revision_hash"], value
                )
                matches.append(Match(rev.memory_id, slot, vector))
                values.append((row["field_id"], value))
            if len(rows) <= 50:
                break
            cursor = rows[49]["memory_id"]
        query_vector = (
            self._vector(conn, scope, None, sha256(query.encode()).hexdigest()) if matches else None
        )
        result = rank(self.profile, query, query_vector, tuple(matches))
        # 排名完成后重新确认全部入选依据。不能只复查正文，已撤权的候选
        # 也可能通过分数、顺序和剩余预算影响本次交付。
        self._bind(conn, scope, "recall")
        for field, value in values:
            svc._check(conn, scope, "recall", field, value, recheck_at_delivery=True)
        # 后一条策略调用可能令前一条授权失效。外层 Context 事务不经过
        # MemoryService._tx 的提交检查，因此需要在这里复核项目和全部来源。
        self._bind(conn, scope, "recall")
        for _, value in values:
            svc._authorize_value(conn, scope, value)
        now = _now(conn)
        for _, value in values:
            value.require_live(scope, now)
        return result

    def _source(self, conn: Connection, bound: str, key: UUID) -> RowMapping | None:
        """锁定同一主记录再读当前版本，不能从投影反推出权威归属。

        版本行独立查询以便等待更新锁后获得最新快照。
        """
        record = (
            conn.execute(
                text("""
            SELECT memory_id,revision,field_id FROM memory_record
            WHERE scope_hash=:scope AND memory_id=:key FOR UPDATE
        """),
                {"scope": bound, "key": key},
            )
            .mappings()
            .one_or_none()
        )
        if not record or not record["revision"]:
            return None
        return (
            conn.execute(
                text("""
            SELECT v.*,r.field_id FROM memory_revision v
            JOIN memory_record r USING(memory_id,revision)
            WHERE r.scope_hash=:scope AND r.memory_id=:key
        """),
                {"scope": bound, "key": key},
            )
            .mappings()
            .one()
        )

    def _desired(self, conn: Connection, scope: MemoryScope, row: RowMapping) -> _Target:
        """只对仍有效且被授权的版本读取向量。

        删除、过期与停用不依赖原文读取，避免旧内容失权反而阻塞清理。
        """
        rev = _revision(row)
        if rev.value is None:
            return _Target(rev.state, None, None, None)
        if rev.value.valid_to <= _now(conn):
            return _Target("expired", None, None, None)
        self.service._check(conn, scope, "project", row["field_id"], rev.value)
        vector = self._vector(conn, scope, rev.value.value_ref, rev.value.value_hash)
        # 读取向量期间可能发生画像撤回或来源换权。在写投影及消费回执的
        # 同一事务复查，使拒绝操作与回执同时回滚。墓碑不走正文授权。
        self._bind(conn, scope, "project")
        self.service._check(conn, scope, "project", row["field_id"], rev.value)
        if vector is None:
            if self.profile.space_id and not self.profile.allow_lexical_fallback:
                raise DomainError(ErrorCode.INDEX_NOT_READY, "批准的记忆向量尚未登记")
            return _Target("active", None, None, None)
        return _Target("active", self.profile.space_id, vector, _checksum(vector))

    def _sync(self, conn: Connection, scope: MemoryScope, bound: str, row: RowMapping) -> str:
        """比较主记录与目标，按版本栅栏修复缺失或过旧的投影。

        高版本、同版本异摘要、同空间向量被替换都标记冲突。相同版本只能补齐
        缺失向量、切换已批准的空间、解除误隔离或执行到期清理。
        """
        params = {"scope": bound, "key": row["memory_id"]}
        target = (
            conn.execute(
                text("""
            SELECT * FROM memory_projection
            WHERE scope_hash=:scope AND memory_id=:key FOR UPDATE
        """),
                params,
            )
            .mappings()
            .one_or_none()
        )
        expected = self._desired(conn, scope, row)
        if target and target["revision"] > row["revision"]:
            return "conflicts"
        if target and target["revision"] == row["revision"]:
            if target["revision_hash"] != row["revision_hash"] or (
                target["state"] != expected.state
                and not (expected.state == "expired" and target["state"] == "active")
            ):
                return "conflicts"
            if target["state"] == expected.state and target["space_id"] == expected.space:
                if expected.checksum != target["vector_hash"] or (
                    target["vector"] is not None
                    and _checksum(tuple(target["vector"])) != expected.checksum
                ):
                    return "conflicts"
                if target["orphaned_at"] is None:
                    return "unchanged"
        # 主记录行锁串行化同一记忆的消费者和修复器。数据库再拒绝旧版写入，
        # 防止维护任务在到达目标前被重新发布的旧快照覆盖。
        changed = conn.execute(
            text("""
            INSERT INTO memory_projection
                (scope_hash,memory_id,revision,revision_hash,state,space_id,vector,
                 vector_hash,trace_id)
            VALUES (:scope,:key,:rev,:hash,:state,:space,:vector,:vector_hash,:trace)
            ON CONFLICT (scope_hash,memory_id) DO UPDATE
            SET revision=EXCLUDED.revision,revision_hash=EXCLUDED.revision_hash,
                state=EXCLUDED.state,space_id=EXCLUDED.space_id,vector=EXCLUDED.vector,
                vector_hash=EXCLUDED.vector_hash,trace_id=EXCLUDED.trace_id,orphaned_at=NULL
            WHERE memory_projection.revision<EXCLUDED.revision
               OR (memory_projection.revision=EXCLUDED.revision AND
                   memory_projection.revision_hash=EXCLUDED.revision_hash)
            RETURNING memory_id
        """),
            {
                **params,
                "rev": row["revision"],
                "hash": row["revision_hash"],
                "state": expected.state,
                "space": expected.space,
                "vector": list(expected.vector) if expected.vector else None,
                "vector_hash": expected.checksum,
                "trace": self.service.access.trace_id,
            },
        ).scalar_one_or_none()
        if changed is None:
            return "conflicts"
        return "outdated" if target else "missing"

    def consume(self, scope: MemoryScope, event_id: UUID, payload_hash: str) -> bool:
        """消费 M18 Outbox，在版本检查和目标写入的同一个事务内去重。

        迟到消息仅登记回执，不能让已删除的记忆复活。失败时回滚回执并保留原事件。
        """
        scope = MemoryScope.model_validate(scope)
        svc = self.service
        with svc._tx("project", event_id, Action.WRITE) as conn:
            bound = self._bind(conn, scope, "project")
            params = {"tenant": svc._tenant, "event": str(event_id), "hash": payload_hash}
            event = (
                conn.execute(
                    text("""
                SELECT e.aggregate_id,e.aggregate_version,e.operation,e.payload_hash
                FROM outbox_event e JOIN outbox_delivery d USING(event_id,tenant_id)
                WHERE e.tenant_id=:tenant AND e.aggregate_type='memory'
                  AND e.event_id=:event AND d.target='memory'
            """),
                    params,
                )
                .mappings()
                .one_or_none()
            )
            if not event:
                raise _deny()
            if event["payload_hash"] != payload_hash:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "投影事件摘要不符")
            row = self._source(conn, bound, event["aggregate_id"])
            if row is None:
                raise _deny()
            version = event["aggregate_version"]
            if version > row["revision"]:
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "记忆版本落后于事件")
            inserted = conn.execute(
                text("""
                INSERT INTO inbox_receipt(tenant_id,target,event_id,payload_hash)
                VALUES (:tenant,'memory',:event,:hash)
                ON CONFLICT (tenant_id,target,event_id) DO NOTHING RETURNING id
            """),
                params,
            ).scalar_one_or_none()
            if inserted is None:
                saved = conn.execute(
                    text("""
                    SELECT payload_hash FROM inbox_receipt
                    WHERE tenant_id=:tenant AND target='memory' AND event_id=:event
                """),
                    params,
                ).scalar_one()
                if saved != payload_hash:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "投影回执摘要异常")
                return False
            if version < row["revision"]:
                return False
            expected = payload_hash_of(
                {
                    "memory_id": str(row["memory_id"]),
                    "revision": version,
                    "state": row["state"],
                    "hash": row["revision_hash"],
                }
            )
            if (
                expected != payload_hash
                or row["decision_id"] != event_id
                or event["operation"] != "memory." + row["state"]
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "投影事件与当前记录不符")
            state = self._sync(conn, scope, bound, row)
            if state == "conflicts":
                raise DomainError(ErrorCode.VERSION_CONFLICT, "记忆投影发生版本冲突")
            return state != "unchanged"

    def _orphan(self, conn: Connection, bound: str, key: UUID, delay: timedelta) -> tuple[str, int]:
        """二次查询无对应主记录的投影，先隔离，经延迟和授权后才删除。

        目标和主库游标分开推进，绝不按某一页的差集判断孤儿。
        """
        params = {"scope": bound, "key": key}
        target = (
            conn.execute(
                text("""
            SELECT revision,orphaned_at FROM memory_projection
            WHERE scope_hash=:scope AND memory_id=:key FOR UPDATE
        """),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if not target:
            return "unchanged", 0
        if conn.execute(
            text("""
            SELECT 1 FROM memory_record WHERE memory_id=:key
        """),
            params,
        ).scalar_one_or_none():
            return "conflicts", target["revision"]
        if target["orphaned_at"] is None:
            conn.execute(
                text("""
                UPDATE memory_projection SET orphaned_at=clock_timestamp(),trace_id=:trace
                WHERE scope_hash=:scope AND memory_id=:key
            """),
                {**params, "trace": self.service.access.trace_id},
            )
        elif target["orphaned_at"] + delay <= _now(conn):
            deleted = conn.execute(
                text("""
                DELETE FROM memory_projection p WHERE scope_hash=:scope AND memory_id=:key
                  AND NOT EXISTS (SELECT 1 FROM memory_record r WHERE r.memory_id=p.memory_id)
                RETURNING memory_id
            """),
                params,
            ).scalar_one_or_none()
            if deleted:
                return "purged", target["revision"]
        return "orphaned", target["revision"]

    def reconcile(
        self, scope: MemoryScope, scan_id: UUID, *, orphan_delay: timedelta, page_size: int = 50
    ) -> Sweep:
        """每次单事务处理一页，在主库持久化两端高水位和当前游标。

        新扫描使用新编号。恢复时保持原画像和经批准的隔离期限，已完成扫描只读。
        由调度器周期性启动新扫描捕获旧游标之前的新写入。
        """
        if (
            type(page_size) is not int
            or not 1 <= page_size <= 200
            or not timedelta(0) < orphan_delay <= timedelta(days=36500)
        ):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "对账分页或隔离时间无效")
        scope = MemoryScope.model_validate(scope)
        svc = self.service
        with svc._tx("reconcile", scan_id, Action.WRITE) as conn:
            bound = self._bind(conn, scope, "reconcile")
            # 尚无提取的智能体没有作用域记录和投影。维护操作不能创建业务绑定，
            # 也不能为此分配悬空游标。
            registered = conn.execute(
                text("SELECT 1 FROM memory_scope_binding WHERE scope_hash=:scope"),
                {"scope": bound},
            ).scalar_one_or_none()
            if not registered:
                return Sweep(done=True)
            fingerprint = digest(
                {"profile": self.profile.model_dump(mode="json"), "delay": str(orphan_delay)}
            )
            params = {
                "scope": bound,
                "scan": scan_id,
                "profile": fingerprint,
                "trace": svc.access.trace_id,
                "counts": Sweep().model_dump_json(),
            }
            conn.execute(
                text("""
                INSERT INTO memory_reconciliation
                    (scan_id,scope_hash,profile_hash,source_high,target_high,phase,counts,trace_id)
                VALUES (:scan,CAST(:scope AS varchar(64)),:profile,
                    (SELECT memory_id FROM memory_record WHERE scope_hash=:scope AND revision>0
                     ORDER BY memory_id DESC LIMIT 1),
                    (SELECT memory_id FROM memory_projection WHERE scope_hash=:scope
                     ORDER BY memory_id DESC LIMIT 1),'source',CAST(:counts AS jsonb),:trace)
                ON CONFLICT (scan_id) DO NOTHING
            """),
                params,
            )
            scan = (
                conn.execute(
                    text("""
                SELECT * FROM memory_reconciliation
                WHERE scan_id=:scan AND scope_hash=:scope FOR UPDATE
            """),
                    params,
                )
                .mappings()
                .one_or_none()
            )
            if not scan:
                raise _deny()
            if scan["profile_hash"] != fingerprint:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "对账画像或隔离期限已变化")
            counters = Sweep.model_validate(scan["counts"])
            if counters.done:
                return counters
            counts = counters.model_dump()
            phase = scan["phase"]
            source = phase == "source"
            table = "memory_record" if source else "memory_projection"
            after = "AND memory_id>:cursor" if scan["cursor_id"] else ""
            page = (
                conn.execute(
                    text(f"""
                SELECT memory_id FROM {table}
                WHERE scope_hash=:scope AND revision>0 AND memory_id<=:high {after}
                ORDER BY memory_id LIMIT :limit
            """),
                    {
                        **params,
                        "cursor": scan["cursor_id"],
                        "high": scan[phase + "_high"],
                        "limit": page_size + 1,
                    },
                )
                .scalars()
                .all()
            )
            counts["pages"] += 1
            counts["sources" if source else "targets"] += min(page_size, len(page))
            for key in page[:page_size]:
                row = self._source(conn, bound, key)
                if row is not None:
                    if not source:
                        continue
                    cause = self._sync(conn, scope, bound, row)
                    revision = row["revision"]
                elif not source:
                    cause, revision = self._orphan(conn, bound, key, orphan_delay)
                else:
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "记忆主记录缺失")
                if cause == "unchanged":
                    continue
                counts[cause] += 1
                # 投影修正和修复回执同库原子写入，失败不会跳过本页其余记录。
                conn.execute(
                    text("""
                    INSERT INTO memory_projection_repair
                        (scan_id,memory_id,revision,cause,trace_id)
                    VALUES (:scan,:key,:rev,:cause,:trace)
                    ON CONFLICT DO NOTHING
                """),
                    {**params, "key": key, "cause": cause, "rev": revision},
                )
            cursor = page[page_size - 1] if len(page) > page_size else None
            if cursor is None:
                phase = "target" if source else "done"
            counts["done"] = phase == "done"
            result = Sweep.model_validate(counts)
            conn.execute(
                text("""
                UPDATE memory_reconciliation
                SET phase=:phase,cursor_id=:cursor,counts=CAST(:counts AS jsonb),trace_id=:trace
                WHERE scan_id=:scan AND scope_hash=:scope
            """),
                {**params, "cursor": cursor, "phase": phase, "counts": result.model_dump_json()},
            )
            return result
