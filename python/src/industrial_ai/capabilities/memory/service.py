"""记忆主库命令与查询，在同一事务核对授权、版本及投影事件。

候选没有投影资格。确认后才生成可查询版本，删除和停用也必须提高版本号。
"""

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, RowMapping, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from industrial_ai.capabilities.memory.contracts import (
    Correction,
    Decision,
    MemoryCandidate,
    MemoryReceipt,
    MemoryRecord,
    MemoryRevision,
    MemoryScope,
    MemoryState,
    MemoryValue,
    Page,
    Proposal,
)
from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.infrastructure.outbox import OutboxRelay
from industrial_ai.platform.security.contracts import Action

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


class MemoryPolicy(Protocol):
    """受信装配端复核会话、智能体、当前用途、委派范围和来源。

    对有内容请求逐字段检查提取规则、来源摘要、保留期限、数据分级与凭据
    扫描结果，拒绝调试输出及未授权客户原文。人工操作还要核对真实操作人。
    """

    def __call__(
        self,
        conn: Connection,
        access: "PgAccess",
        scope: MemoryScope,
        operation: str,
        field_id: UUID | None,
        value: MemoryValue | None,
    ) -> bool:
        """当前事务内锁定实时授权依据，禁止自行提交、推理或外发。

        字段为空时核准整个列表的访问范围，随后对每个可见对象单独授权。
        """
        ...


def digest(data: dict[str, Any]) -> str:
    """将业务指纹规范化为与 JSONB 键顺序无关的摘要。

    调用者必须先将时间和标识转换为 JSON 字段。
    """
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()


def scope_hash(tenant: UUID, project: UUID, owner: UUID, scope: MemoryScope) -> str:
    """共同绑定身份、项目、智能体、会话及用途，防止跨域同键覆盖。

    读取时还会比对主库实际归属。哈希不是持有人凭证。
    """
    return digest(
        {
            "tenant": str(tenant),
            "project": str(project),
            "owner": str(owner),
            **scope.model_dump(mode="json"),
        }
    )


def _now(conn: Connection) -> datetime:
    """由主库实时时钟决定过期和记录时刻。

    不采用事务开始时间，避免等待并发锁时越过有效期。
    """
    return conn.execute(text("SELECT clock_timestamp()")).scalar_one().astimezone(UTC)


def _deny() -> DomainError:
    """隐藏不可见对象的存在性和拒绝细节。

    真实业务标识仅由审计端处理。
    """
    return DomainError(ErrorCode.ACL_DENIED, "记忆不可访问")


_OWNER = "s.tenant_id=:tenant AND s.project_id=:project AND s.owner_id=:owner"
_OPEN = """
    c.decision IS NULL AND c.valid_to>clock_timestamp()
    AND NOT EXISTS (SELECT 1 FROM memory_revision fence
                    WHERE fence.memory_id=c.memory_id AND fence.state<>'active'
                      AND fence.revision>c.base_revision)
"""
_PEER = f"""
    SELECT c.candidate_id FROM memory_candidate c
    WHERE c.memory_id=:memory AND c.candidate_id<>:candidate AND {_OPEN}
    ORDER BY c.candidate_id LIMIT 1
"""
_ACTIVE = "v.state='active' AND v.valid_from<=clock_timestamp() AND v.valid_to>clock_timestamp()"


class MemoryService:
    """当前请求主体的 M18 服务，所有对象都通过同一项目与属主过滤。

    不提供跨智能体隐式查询。任何委派或来源校验不可用都拒绝交付。
    """

    def __init__(self, engine: Engine, access: "PgAccess", policy: MemoryPolicy) -> None:
        """只接受已经认证且选定项目的访问上下文。

        原文读取和提取策略须由受信进程明确注入。
        """
        if engine.dialect.name != "postgresql" or not callable(policy):
            raise DomainError(ErrorCode.NODE_DISABLED, "记忆服务缺少受信端口")
        if not isinstance(access.project_id, UUID):
            raise _deny()
        self.engine = engine
        self.access = access
        self.policy = policy
        self._project = access.project_id
        self._tenant = access.principal.tenant_id
        self._owner = access.principal.principal_id

    @property
    def _identity(self) -> dict[str, UUID]:
        """只绑定请求级认证结果，不从用户请求体拼接主体字段。

        即使客户端持有其他项目的对象号，也只能在当前项目读取。
        """
        return dict(
            tenant=self._tenant,
            project=self._project,
            owner=self._owner,
            trace=self.access.trace_id,
        )

    @contextmanager
    def _tx(self, operation: str, resource: UUID, action: Action) -> Iterator[Connection]:
        """锁住项目授权直至命令完成，授权失败在业务回滚后另行审计。

        不向竞争方暴露语义键、对象摘要、数据库异常参数或业务原文。
        """
        op = "memory." + operation
        try:
            with self.engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                self.access.authorize(conn, self._project, action, "1")
                yield conn
                # 旧 ACL 行即使持有共享锁，也不能阻止新策略以更高修订插入。
                # 事务结束前按原动作重新授权，失败时命令、修订和投影事件一起撤销。
                self.access.authorize(conn, self._project, action, "1")
                self.access.audit(conn, op, resource, allowed=True, reason="ALLOW")
            return
        except DomainError as exc:
            code, retryable = exc.code, exc.retryable
        except (SQLAlchemyError, OSError):
            code, retryable = ErrorCode.DEPENDENCY_UNAVAILABLE, True
        except (ValueError, TypeError, KeyError, OverflowError):
            code, retryable = ErrorCode.RECOVERY_REQUIRED, False
        except Exception:
            code, retryable = ErrorCode.DEPENDENCY_UNAVAILABLE, False
        self.access.reject(self.engine, op, resource, code)
        detail = ErrorDetail(type="correlation_id", message=str(self.access.trace_id))
        raise DomainError(code, "记忆操作未完成", [detail], retryable=retryable) from None

    def _authorize_value(self, conn: Connection, scope: MemoryScope, value: MemoryValue) -> None:
        """逐版核对来源和内容读取权，并按数据库时钟判断是否仍有效。

        检查策略端口前不能向其传递不可读引用，端口返回后也不能沿用过时的对象授权。
        """
        self.access.authorize(conn, value.source_ref, Action.READ, value.source_hash)
        self.access.authorize(conn, value.value_ref, Action.READ, value.value_hash)
        value.require_live(scope, _now(conn))

    def _check(
        self,
        conn: Connection,
        scope: MemoryScope,
        operation: str,
        field: UUID | None = None,
        value: MemoryValue | None = None,
        *,
        recheck_at_delivery: bool = False,
    ) -> None:
        """先按对象版本复核读权，再复核来源、用途、人工审批及期限。

        删除或撤回不能因为原文已过期而强制重新读取原件。列表和涉及命令锁的
        请求在交付前统一执行第二次核验，其他请求在受信策略返回后立即复核。
        """
        if value is not None:
            self._authorize_value(conn, scope, value)
        if self.policy(conn, self.access, scope, operation, field, value) is not True:
            raise _deny()
        if value is not None and not recheck_at_delivery:
            self._authorize_value(conn, scope, value)

    def _command(
        self,
        conn: Connection,
        key: str,
        op: str,
        data: dict[str, Any],
        perform: Callable[[UUID], MemoryReceipt],
    ) -> MemoryReceipt:
        """顺序化同主体同键命令，禁止更换操作或请求内容重放。

        调用前已完成当前权限检查。回执只含标识及当时操作，没有历史正文。
        """
        if not re.fullmatch(r"[!-~]{1,128}", key):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "幂等键无效")
        params = {
            **self._identity,
            "key": sha256(key.encode()).hexdigest(),
            "op": op,
            "request": digest({"op": op, "data": data}),
        }
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock,0))"),
            {"lock": f"memory:{self._tenant}:{self._project}:{self._owner}:{params['key']}"},
        )
        prior = (
            conn.execute(
                text("""
            SELECT request_hash,result FROM memory_command
            WHERE tenant_id=:tenant AND project_id=:project AND owner_id=:owner AND key_hash=:key
        """),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if prior:
            if prior["request_hash"] != params["request"]:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "幂等键绑定了其他记忆命令")
            return MemoryReceipt.model_validate(prior["result"])
        receipt = perform(uuid4())
        conn.execute(
            text("""
            INSERT INTO memory_command
                (tenant_id,owner_id,project_id,key_hash,request_hash,
                    command_id,operation,result,trace_id)
            VALUES (:tenant,:owner,:project,:key,:request,:id,:op,CAST(:result AS jsonb),:trace)
        """),
            {**params, "id": receipt.command_id, "result": receipt.model_dump_json()},
        )
        return receipt

    def extract(self, data: Proposal, key: str) -> MemoryReceipt:
        """把已登记的事实字段、偏好或经验提取为候选，不对外暴露写入入口。

        不对未审核的值建立向量投影。来源规则与字段的真实对应关系由策略端确认。
        """
        proposal = Proposal.model_validate(data)
        with self._tx("extract", proposal.field_id, Action.WRITE) as conn:
            self._check(
                conn,
                proposal.scope,
                "extract",
                proposal.field_id,
                proposal.value,
                recheck_at_delivery=True,
            )
            receipt = self._command(
                conn,
                key,
                "extract",
                proposal.model_dump(mode="json"),
                lambda command: self._offer(conn, proposal, command),
            )
            # 命令锁可能迟于初次策略检查才取得，重放也须复核最新授权。
            self._authorize_value(conn, proposal.scope, proposal.value)
            return receipt

    def _offer(self, conn: Connection, data: Proposal, command: UUID) -> MemoryReceipt:
        """同一范围及语义键只建立一条主记录，候选永远单独保存。

        锁定记录后再读取其现版和待决竞争项，避免两个首次提取都认为没有冲突。
        """
        scope = data.scope
        params: dict[str, Any] = {
            **self._identity,
            **scope.model_dump(),
            "field": data.field_id,
            "scope": scope_hash(self._tenant, self._project, self._owner, scope),
            "candidate": uuid4(),
            "memory": uuid4(),
        }
        conn.execute(
            text("""
            INSERT INTO memory_scope_binding
                (scope_hash,tenant_id,project_id,owner_id,agent_id,purpose,kind,session_id,trace_id)
            VALUES (:scope,:tenant,:project,:owner,:agent_id,:purpose,:kind,:session_id,:trace)
            ON CONFLICT (scope_hash) DO NOTHING
        """),
            params,
        )
        conn.execute(
            text("""
            INSERT INTO memory_record (memory_id,scope_hash,field_id,trace_id)
            VALUES (:memory,:scope,:field,:trace) ON CONFLICT (scope_hash,field_id) DO NOTHING
        """),
            params,
        )
        locked = (
            conn.execute(
                text(f"""
            SELECT r.memory_id,r.revision FROM memory_record r
            JOIN memory_scope_binding s USING(scope_hash)
            WHERE {_OWNER} AND r.scope_hash=:scope AND r.field_id=:field
              AND s.agent_id=:agent_id AND s.purpose=:purpose AND s.kind=:kind
              AND s.session_id IS NOT DISTINCT FROM :session_id
            FOR UPDATE OF r
        """),
                params,
            )
            .mappings()
            .one()
        )
        params.update(locked)
        params["memory"] = locked["memory_id"]
        now = _now(conn)
        data.value.require_live(scope, now)
        params.update(now=now, expires=data.value.valid_to, binding=data.value.model_dump_json())
        competing = conn.execute(text(_PEER), params).scalar_one_or_none()
        conn.execute(
            text("""
            INSERT INTO memory_candidate
                (candidate_id,memory_id,base_revision,binding,extracted_at,valid_to,trace_id)
            VALUES (:candidate,:memory,:revision,CAST(:binding AS jsonb),:now,:expires,:trace)
        """),
            params,
        )
        if competing or locked["revision"]:
            conn.execute(
                text("""
                INSERT INTO memory_conflict
                    (memory_id,candidate_id,competing_id,competing_revision,trace_id)
                VALUES (:memory,:candidate,:peer,NULLIF(:revision,0),:trace)
            """),
                {**params, "peer": competing},
            )
        return MemoryReceipt(
            command_id=command,
            memory_id=params["memory"],
            action="extract",
            revision=locked["revision"],
            candidate_id=params["candidate"],
        )

    def _lock(
        self, conn: Connection, target: UUID, *, candidate: bool
    ) -> tuple[MemoryScope, RowMapping]:
        """所有决策和版本更新均先锁定私有主记录。

        事务等待结束后再读取候选状态，避免并发删除或审批后使用旧快照。
        """
        match = (
            "r.memory_id=(SELECT memory_id FROM memory_candidate WHERE candidate_id=:target)"
            if candidate
            else "r.memory_id=:target"
        )
        row = (
            conn.execute(
                text(f"""
            SELECT r.memory_id,r.field_id,r.revision,r.scope_hash,s.agent_id,s.purpose,
                   s.kind,s.session_id FROM memory_record r
            JOIN memory_scope_binding s USING(scope_hash)
            WHERE {_OWNER} AND {match} FOR UPDATE OF r
        """),
                {**self._identity, "target": target},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise _deny()
        scope = MemoryScope.model_validate({k: row[k] for k in MemoryScope.model_fields})
        if row["scope_hash"] != scope_hash(self._tenant, self._project, self._owner, scope):
            raise _deny()
        return scope, row

    def decide(self, candidate_id: UUID, decision: Decision, key: str) -> MemoryReceipt:
        """审查候选，确认或明确合并才会生成可读版本。

        拒绝与撤回只结束本候选，不替代其他候选或正在生效的版本。
        """
        choice = Decision.model_validate(decision)
        action = Action.WRITE if choice.action == "withdraw" else Action.APPROVE
        with self._tx(choice.action, candidate_id, action) as conn:
            scope, row = self._lock(conn, candidate_id, candidate=True)
            self._check(conn, scope, choice.action, row["field_id"])
            return self._command(
                conn,
                key,
                choice.action,
                {"candidate": str(candidate_id), **choice.model_dump(mode="json")},
                lambda command: self._resolve(conn, scope, row, candidate_id, choice, command),
            )

    def _resolve(
        self,
        conn: Connection,
        scope: MemoryScope,
        row: RowMapping,
        candidate: UUID,
        decision: Decision,
        command: UUID,
    ) -> MemoryReceipt:
        """在主记录锁内重读未过期候选，撤销前提取的旧候选不能复活。

        先锁住用户看到的版本，审批时逐项核验被采纳的来源。冲突值保留历史版本。
        """
        params = {"memory": row["memory_id"], "candidate": candidate}
        pending = (
            conn.execute(
                text(f"""
            SELECT c.binding,c.valid_to FROM memory_candidate c
            WHERE c.memory_id=:memory AND c.candidate_id=:candidate AND {_OPEN}
            FOR UPDATE
        """),
                params,
            )
            .mappings()
            .one_or_none()
        )
        if pending is None:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "候选已处理或过期")
        current = row["revision"]
        conflict = current > 0 or conn.execute(text(_PEER), params).scalar_one_or_none() is not None
        decision.require_current(current, conflict)
        if decision.action in {"confirm", "merge"}:
            value = self._value(pending)
            self._check(conn, scope, decision.action, row["field_id"], value)
            self._append(conn, row, command, "active", value, candidate)
            current += 1
        updated = conn.execute(
            text("""
            UPDATE memory_candidate
                SET decision=:action,decision_id=:cmd,decided_at=clock_timestamp()
            WHERE candidate_id=:candidate AND decision IS NULL AND valid_to>clock_timestamp()
            RETURNING candidate_id
        """),
            {**params, "action": decision.action, "cmd": command},
        ).scalar_one_or_none()
        if not updated:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "候选已失效")
        return MemoryReceipt(
            command_id=command,
            memory_id=row["memory_id"],
            revision=current,
            candidate_id=candidate,
            action=decision.action,
        )

    def change(self, memory_id: UUID, change: Correction, key: str) -> MemoryReceipt:
        """人工更正须有新内容及来源，停用仅增加版本栅栏。

        不允许使用过期的页面提交覆盖更新后的记忆。
        """
        data = Correction.model_validate(change)
        with self._tx(data.action, memory_id, Action.WRITE) as conn:
            scope, row = self._lock(conn, memory_id, candidate=False)
            self._check(
                conn, scope, data.action, row["field_id"], data.value, recheck_at_delivery=True
            )
            receipt = self._command(
                conn,
                key,
                data.action,
                {"memory": str(memory_id), **data.model_dump(mode="json")},
                lambda command: self._replace(conn, row, data.expected_revision, command, data),
            )
            if data.value is not None:
                self._authorize_value(conn, scope, data.value)
            return receipt

    def delete(self, memory_id: UUID, expected_revision: int, key: str) -> MemoryReceipt:
        """按期望版本写入删除墓碑，立即阻止普通读取及旧候选确认。

        旧版本的物理清理交给批准的保留策略，不能在此删除审计记录。
        """
        if type(expected_revision) is not int or not 1 <= expected_revision < 2**63:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "删除版本无效")
        with self._tx("delete", memory_id, Action.WRITE) as conn:
            scope, row = self._lock(conn, memory_id, candidate=False)
            self._check(conn, scope, "delete", row["field_id"])
            return self._command(
                conn,
                key,
                "delete",
                {"memory": str(memory_id), "revision": expected_revision},
                lambda command: self._replace(conn, row, expected_revision, command, None),
            )

    def _replace(
        self,
        conn: Connection,
        row: RowMapping,
        expected: int,
        command: UUID,
        change: Correction | None,
    ) -> MemoryReceipt:
        """直接更正只能针对有效版本，停用及删除保留失效语义。

        删除后须另行提取并人工处理新候选，禁止用普通更正恢复墓碑。
        """
        if row["revision"] != expected:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "记忆版本已变化")
        prior = (
            conn.execute(
                text("""
            SELECT state,valid_to FROM memory_revision WHERE memory_id=:id AND revision=:rev
        """),
                {"id": row["memory_id"], "rev": expected},
            )
            .mappings()
            .one()
        )
        if prior["state"] == "deleted" or (
            change
            and (
                prior["state"] != "active"
                or (change.action == "correct" and prior["valid_to"] <= _now(conn))
            )
        ):
            raise DomainError(ErrorCode.REVOKED, "记忆已失效")
        value = change.value if change else None
        state: MemoryState = "active" if value else ("disabled" if change else "deleted")
        self._append(conn, row, command, state, value, None)
        return MemoryReceipt(
            command_id=command,
            memory_id=row["memory_id"],
            revision=expected + 1,
            action=change.action if change else "delete",
        )

    def _append(
        self,
        conn: Connection,
        row: RowMapping,
        command: UUID,
        state: MemoryState,
        value: MemoryValue | None,
        candidate: UUID | None,
    ) -> None:
        """追加不可变版本并同步登记同一主库事务内的投影事件。

        队列只引用记忆标识、版本和摘要，不含正文。确认后即使消息投递失败，
        读取仍以主库现版为准，停用和删除无需等待向量库响应。
        """
        now = _now(conn)
        if value and value.valid_to <= now:
            raise DomainError(ErrorCode.REVOKED, "记忆已过期")
        version = MemoryRevision(
            memory_id=row["memory_id"],
            revision=row["revision"] + 1,
            state=state,
            value=value,
            valid_from=now,
            decision_id=command,
            candidate_id=candidate,
        )
        checksum = digest(version.model_dump(mode="json"))
        params = {
            "memory": version.memory_id,
            "rev": version.revision,
            "state": state,
            "binding": value.model_dump_json() if value else None,
            "now": now,
            "expires": value.valid_to if value else None,
            "command": command,
            "candidate": candidate,
            "hash": checksum,
            "trace": self.access.trace_id,
        }
        conn.execute(
            text("""
            INSERT INTO memory_revision
                (memory_id,revision,state,binding,valid_from,valid_to,decision_id,
                 candidate_id,revision_hash,trace_id)
            VALUES (:memory,:rev,:state,CAST(:binding AS jsonb),:now,:expires,:command,
                    :candidate,:hash,:trace)
        """),
            params,
        )
        advanced = conn.execute(
            text("""
            UPDATE memory_record SET revision=:rev,trace_id=:trace
            WHERE memory_id=:memory AND revision=:rev-1 RETURNING memory_id
        """),
            params,
        ).scalar_one_or_none()
        if advanced is None:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "记忆版本并发冲突")
        # 只借用当前事务，外层失败时一并回滚 Outbox 和版本。
        with Session(bind=conn, join_transaction_mode="rollback_only") as session:
            OutboxRelay.enqueue(
                session,
                self._tenant,
                str(command),
                "memory",
                version.memory_id,
                version.revision,
                "memory." + state,
                {
                    "memory_id": str(version.memory_id),
                    "revision": version.revision,
                    "state": state,
                    "hash": checksum,
                },
                "memory",
            )
            session.commit()

    @staticmethod
    def _value(row: RowMapping) -> MemoryValue:
        """索引列与不可变对象的期限必须一致。

        不能依赖单独延长的索引列重新交付失效内容。
        """
        value = MemoryValue.model_validate(row["binding"])
        if value.valid_to != row["valid_to"]:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "记忆期限不一致")
        return value

    def _page(
        self, conn: Connection, scope: MemoryScope, pending: bool, cursor: UUID | None, limit: int
    ) -> list[RowMapping]:
        """范围过滤和生命周期条件必须在分页之前执行。

        以唯一标识作排他游标，无效游标没有赋权作用。锁定主记录直至本页核准。
        """
        if type(limit) is not int or not 1 <= limit <= 50:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "每页数量无效")
        params = {
            **self._identity,
            **scope.model_dump(),
            "limit": limit + 1,
            "cursor": cursor,
            "scope": scope_hash(self._tenant, self._project, self._owner, scope),
        }
        if pending:
            source = "JOIN memory_candidate c USING(memory_id)"
            fields = f"""c.candidate_id,c.binding,c.valid_to,c.extracted_at,c.base_revision,
                (r.revision>0 OR EXISTS (
                    SELECT 1 FROM memory_candidate peer
                    WHERE peer.memory_id=r.memory_id AND peer.candidate_id<>c.candidate_id
                      AND {_OPEN.replace("c.", "peer.")}
                )) AS conflict"""
            visible, key = _OPEN, "c.candidate_id"
        else:
            source = "JOIN memory_revision v USING(memory_id,revision)"
            fields = (
                "v.state,v.binding,v.valid_from,v.valid_to,v.revision_hash,"
                "v.decision_id,v.candidate_id"
            )
            visible, key = _ACTIVE, "r.memory_id"
        after = f"AND {key}>:cursor" if cursor is not None else ""
        # 动态部分只由内部固定片段组成。所有客户端输入均绑定参数。
        rows = conn.execute(
            text(f"""
            SELECT r.memory_id,r.field_id,r.revision,{fields}
            FROM memory_record r JOIN memory_scope_binding s USING(scope_hash)
            {source}
            WHERE {_OWNER} AND r.scope_hash=:scope AND s.agent_id=:agent_id
              AND s.kind=:kind AND s.purpose=:purpose
              AND s.session_id IS NOT DISTINCT FROM :session_id AND {visible} {after}
            ORDER BY {key} LIMIT :limit FOR SHARE OF r
        """),
            params,
        ).mappings()
        return list(rows)

    def candidates(
        self, scope: MemoryScope, cursor: UUID | None = None, limit: int = 20
    ) -> Page[MemoryCandidate]:
        """返回仍可审查的候选及竞争提示，不交付旧版和已处理项。

        逐项检查来源和内容，整页不可见时不会留下未经授权的游标。
        """
        scope = MemoryScope.model_validate(scope)
        with self._tx("candidates", scope.agent_id, Action.READ) as conn:
            self._check(conn, scope, "candidates")
            rows = self._page(conn, scope, True, cursor, limit)
            candidates = []
            for row in rows[:limit]:
                value = self._value(row)
                self._check(
                    conn, scope, "candidates", row["field_id"], value, recheck_at_delivery=True
                )
                candidates.append(
                    MemoryCandidate(
                        candidate_id=row["candidate_id"],
                        memory_id=row["memory_id"],
                        field_id=row["field_id"],
                        base_revision=row["base_revision"],
                        current_revision=row["revision"],
                        conflict=row["conflict"],
                        extracted_at=row["extracted_at"],
                        value=value,
                    )
                )
            # 同页后续策略检查可能使前一项失去读取权，提交响应前按整页再核对。
            for item in candidates:
                self._authorize_value(conn, scope, item.value)
            now = _now(conn)
            for item in candidates:
                item.value.require_live(scope, now)
            return Page[MemoryCandidate](
                items=tuple(candidates),
                next_cursor=candidates[-1].candidate_id if len(rows) > limit else None,
            )

    def records(
        self, scope: MemoryScope, cursor: UUID | None = None, limit: int = 20
    ) -> Page[MemoryRecord]:
        """只读取当前主体、项目、智能体和用途内已确认且未过期的现版。

        主体权限被撤销或任一来源无法检查时拒绝整页，禁止降级读取旧投影。
        """
        scope = MemoryScope.model_validate(scope)
        with self._tx("records", scope.agent_id, Action.READ) as conn:
            self._check(conn, scope, "records")
            rows = self._page(conn, scope, False, cursor, limit)
            records = []
            for row in rows[:limit]:
                value = self._value(row)
                revision = MemoryRevision(
                    memory_id=row["memory_id"],
                    revision=row["revision"],
                    state="active",
                    valid_from=row["valid_from"].astimezone(UTC),
                    value=value,
                    decision_id=row["decision_id"],
                    candidate_id=row["candidate_id"],
                )
                if digest(revision.model_dump(mode="json")) != row["revision_hash"]:
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "记忆版本摘要不符")
                self._check(
                    conn, scope, "records", row["field_id"], value, recheck_at_delivery=True
                )
                records.append(
                    MemoryRecord(
                        memory_id=row["memory_id"],
                        field_id=row["field_id"],
                        revision=row["revision"],
                        valid_from=revision.valid_from,
                        value=value,
                    )
                )
            for item in records:
                self._authorize_value(conn, scope, item.value)
            now = _now(conn)
            for item in records:
                item.value.require_live(scope, now)
            return Page[MemoryRecord](
                items=tuple(records),
                next_cursor=records[-1].memory_id if len(rows) > limit else None,
            )
