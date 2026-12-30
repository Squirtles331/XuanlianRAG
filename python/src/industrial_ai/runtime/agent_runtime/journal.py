"""M06 受控会话与运行详情的 PostgreSQL 实现。

会话属于主体、项目和智能体，登记和结果写入借用 M09 的主库事务。
不复制运行状态或保存输入和输出原文。
"""

import hashlib
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, RowMapping, text
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.agent_runtime.contracts import AgentRunDetail, AgentSession, RunContext
from industrial_ai.runtime.task_engine.contracts import Checkpoint, CreateTask

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


@dataclass(frozen=True, slots=True, repr=False)
class SessionTurn:
    """一次已完整提交的问答输入和结果引用。

    仅供当前请求的受信读取端口使用。返回正文前仍须回查对象字节和证据权限。
    """

    run_id: UUID
    input_ref: UUID
    input_digest: str
    result_ref: UUID
    result_digest: str
    created_at: datetime
    revision: int


_QA_OPEN = "qa.session.open"
_RECEIPT = """
    SELECT agent_id,request_hash,response FROM agent_command
    WHERE tenant_id=:tenant AND actor_id=:actor AND project_id=:project
      AND operation=:operation
"""
# 游标和历史页共用全部隔离条件。主库运行终态与登记结果同时有效时才允许回读，
# 不能从未提交的候选对象、部分成功的回答或其他会话取得历史引用。
_TURNS = """
    SELECT d.tenant_id,d.run_id,d.input_ref,d.input_digest,d.result_ref,d.result_digest,
           r.created_at,r.row_version AS revision
    FROM agent_run_detail d
    JOIN task_run r ON r.tenant_id=d.tenant_id AND r.id=d.run_id AND r.release_id=d.release_id
    JOIN task t ON t.tenant_id=r.tenant_id AND t.id=r.task_id AND t.owner=d.principal_id
      AND t.agent_id=d.agent_id AND t.project_id=d.project_id AND t.purpose=d.purpose
    WHERE d.tenant_id=:tenant AND d.project_id=:project AND d.principal_id=:actor
      AND d.session_id=:session AND d.session_version=:version AND d.agent_id=:agent
      AND d.release_id=:release AND d.purpose=:purpose
      AND r.status='succeeded' AND r.terminal_at IS NOT NULL AND r.error_code IS NULL
      AND d.result_ref IS NOT NULL AND d.result_digest IS NOT NULL
"""


def _history_rows(conn: Connection, params: dict[str, Any], *, anchor: bool) -> list[RowMapping]:
    """使用同一组条件读取指定游标或其后的有限一页。

    先按运行时间和编号限量，再读取相应的最终检查点。缺失检查点仍保留该行，
    交给调用方报告恢复错误，不能静默跳过损坏的问答。
    """
    if anchor:
        selection = " AND r.id=:before"
    else:
        selection = " AND (r.created_at,r.id)<(:created,:before)" if "before" in params else ""
        selection += " ORDER BY r.created_at DESC,r.id DESC LIMIT :limit"
    query = (
        "WITH page AS MATERIALIZED ("
        + _TURNS
        + selection
        + """
        )
        SELECT p.*,cp.body,cp.digest
        FROM page p LEFT JOIN LATERAL (
            SELECT body,digest FROM task_checkpoint
            WHERE tenant_id=p.tenant_id AND run_id=p.run_id ORDER BY version DESC LIMIT 1
        ) cp ON true
        ORDER BY p.created_at DESC,p.run_id DESC
    """
    )
    return list(conn.execute(text(query), params).mappings())


def _fingerprint(agent: UUID, purpose: str, release: UUID, expires_at: datetime) -> str:
    """把固定发布、用途与绝对到期时刻纳入创建指纹。

    不同时间偏移表示的同一时刻可以重放；同一命令不能延长会话寿命。
    """
    if (
        not isinstance(agent, UUID)
        or not isinstance(release, UUID)
        or not isinstance(purpose, str)
        or not 1 <= len(purpose) <= 64
        or purpose != purpose.strip()
        or not purpose.isprintable()
        or not isinstance(expires_at, datetime)
        or expires_at.utcoffset() is None
    ):
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "问答会话范围或有效期无效")
    fields = (str(agent), purpose, str(release), expires_at.astimezone(UTC).isoformat())
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


class JournalRegistry(Protocol):
    """固定发布查询端口，仅在已认证的事务中使用。

    明确要求引用当前主体和清单标识，禁止使用别名。
    """

    def resolve_for_task(
        self, conn: Connection, access: "PgAccess", agent_id: UUID, purpose: str, release_id: UUID
    ) -> dict[str, Any]:
        """检查本次动作的实际授权。

        归属错误、撤权和停用时直接拒绝。
        """
        ...


class AgentJournal:
    """当前请求的智能体登记与恢复端口。

    实例绑定同一位经 M01 验证的主体，不能共享给其他项目或其他用户。
    """

    def __init__(self, engine: Engine, access: "PgAccess", registry: JournalRegistry) -> None:
        """限定本次请求的项目与数据源。

        仅提供主体信息不足以进行会话访问。
        """
        if access.project_id is None:
            raise DomainError(ErrorCode.ACL_DENIED, "缺少会话项目")
        self._engine = engine
        self._access = access
        self._registry = registry
        self._params = {
            "tenant": access.principal.tenant_id,
            "actor": access.principal.principal_id,
            "project": access.project_id,
            "trace": access.trace_id,
        }

    def open_session(
        self, agent: UUID, purpose: str, release: UUID, expires_at: datetime
    ) -> AgentSession:
        """独立创建由可信上游指定保留期的会话。

        会话标识只用于定位，持有该标识不能代替下次鉴权。
        """
        try:
            with self._engine.begin() as conn:
                self._access.authorize(conn, self._params["project"], Action.EXECUTE, "1")
                self._registry.resolve_for_task(conn, self._access, agent, purpose, release)
                if expires_at.tzinfo is None or expires_at <= datetime.now(UTC):
                    raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "会话有效期无效")
                session = AgentSession(
                    session_id=uuid4(),
                    tenant_id=self._params["tenant"],
                    principal_id=self._params["actor"],
                    project_id=self._params["project"],
                    agent_id=agent,
                    version=1,
                    expires_at=expires_at,
                )
                conn.execute(
                    text(
                        "INSERT INTO agent_session(session_id,tenant_id,principal_id,"
                        "project_id,agent_id,trace_id,expires_at) VALUES "
                        "(:session_id,:tenant_id,:principal_id,:project_id,:agent_id,:trace,:expires_at)"
                    ),
                    {**session.model_dump(), "trace": self._access.trace_id},
                )
                self._access.audit(
                    conn, "session.open", session.session_id, allowed=True, reason="ALLOW"
                )
                return session
        except SQLAlchemyError:
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except DomainError as exc:
            code = exc.code
        self._access.reject(self._engine, "session.open", agent, code)
        raise DomainError(code, "无法创建会话") from None

    def _session(self, conn: Connection, session_id: UUID, agent_id: UUID) -> AgentSession:
        """根据请求真实上下文锁定会话，过期和越权使用同一错误。

        只选取合同字段，不把表内审计元数据返回业务方。
        """
        row = (
            conn.execute(
                text(
                    "SELECT session_id,tenant_id,project_id,principal_id,agent_id,"
                    "version,expires_at FROM agent_session WHERE tenant_id=:tenant AND "
                    "project_id=:project AND principal_id=:actor AND agent_id=:agent "
                    "AND session_id=:session AND expires_at>clock_timestamp() FOR SHARE"
                ),
                {**self._params, "agent": agent_id, "session": session_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(ErrorCode.ACL_DENIED, "会话不可见或已失效")
        return AgentSession.model_validate(dict(row))

    @contextmanager
    def _qa_transaction(
        self, operation: str, resource: UUID, action: Action
    ) -> Iterator[Connection]:
        """把授权、会话和命令回执置于同一短事务。

        不在主库事务中读取对象正文或等待模型。拒绝审计在回滚后单独提交，
        对外只保留受控错误码，不回显键、SQL 参数或不可见的资源信息。
        """
        try:
            if not isinstance(resource, UUID):
                resource = self._params["project"]
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "问答对象编号无效")
            with self._engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                self._access.authorize(conn, self._params["project"], action, "1")
                yield conn
                self._access.assert_live(conn)
            return
        except DomainError as exc:
            code = exc.code
        except (SQLAlchemyError, OSError):
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except (TypeError, KeyError, ValueError, AttributeError, OverflowError):
            code = ErrorCode.RECOVERY_REQUIRED
        self._access.reject(self._engine, operation, resource, code)
        raise DomainError(code, "问答会话操作未完成") from None

    def _qa_audit(self, conn: Connection, operation: str, session: AgentSession) -> None:
        """交付前用主库时钟复核会话仍有效。

        逐项授权可能等待其他事务，不能只依赖最初读到的有效期。
        """
        if session.expires_at <= conn.execute(text("SELECT clock_timestamp()")).scalar_one():
            raise DomainError(ErrorCode.ACL_DENIED, "会话不可见或已失效")
        self._access.audit(
            conn,
            operation,
            session.session_id,
            allowed=True,
            reason="ALLOW",
            version=str(session.version),
        )

    def open_qa_session(
        self, agent: UUID, purpose: str, release: UUID, expires_at: datetime, key: str
    ) -> AgentSession:
        """幂等创建固定智能体发布及用途的问答会话。

        回执沿用智能体命令表的独立操作名。同一租户、项目和主体的同键请求
        必须完全相同，重放前仍需复核固定发布、主体授权和真实会话有效期。
        """
        with self._qa_transaction(_QA_OPEN, agent, Action.EXECUTE) as conn:
            if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,128}", key):
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "问答会话幂等键无效")
            request = _fingerprint(agent, purpose, release, expires_at)
            token = hashlib.sha256(key.encode()).hexdigest()
            params = {**self._params, "operation": _QA_OPEN, "key": token}
            # 事务锁只负责同键串行。即使锁散列碰撞也只会额外等待，判断重放时
            # 仍按完整主键读取原回执，且从不保存原始幂等键。
            scope = f"{params['tenant']}/{params['project']}/{params['actor']}/{_QA_OPEN}/{token}"
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))"), {"scope": scope}
            )
            self._registry.resolve_for_task(conn, self._access, agent, purpose, release)
            previous = conn.execute(
                text(_RECEIPT + " AND key_hash=:key FOR SHARE"), params
            ).one_or_none()
            if previous is not None:
                if previous.agent_id != agent or previous.request_hash != request:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "幂等键已绑定其他会话参数")
                saved = previous.response
                session = self._session(conn, UUID(saved["session_id"]), agent)
                if (
                    saved["purpose"] != purpose
                    or saved["release_id"] != str(release)
                    or session.expires_at != expires_at.astimezone(UTC)
                ):
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "问答回执与会话不一致")
            else:
                if expires_at <= conn.execute(text("SELECT clock_timestamp()")).scalar_one():
                    raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "会话有效期无效")
                session_id = uuid4()
                conn.execute(
                    text("""
                        INSERT INTO agent_session(session_id,tenant_id,principal_id,
                            project_id,agent_id,trace_id,expires_at)
                        VALUES (:session,:tenant,:actor,:project,:agent,:trace,:expires)
                    """),
                    {**self._params, "session": session_id, "agent": agent, "expires": expires_at},
                )
                saved = dict(session_id=str(session_id), release_id=str(release), purpose=purpose)
                conn.execute(
                    text("""
                        INSERT INTO agent_command(tenant_id,project_id,actor_id,operation,
                            key_hash,request_hash,agent_id,response)
                        VALUES (:tenant,:project,:actor,:operation,:key,:request,:agent,
                            CAST(:response AS jsonb))
                    """),
                    {**params, "agent": agent, "request": request, "response": json.dumps(saved)},
                )
                session = self._session(conn, session_id, agent)
            self._qa_audit(conn, _QA_OPEN, session)
            return session

    def _qa_binding(
        self,
        conn: Connection,
        session: AgentSession,
        purpose: str | None,
        release: UUID | None,
        *,
        optional: bool = False,
    ) -> tuple[str, UUID] | None:
        """回查创建时固定的发布和用途，拒绝跨用途使用同一会话。

        通用运行登记允许原有非问答会话。问答入口必须存在唯一匹配回执，
        不允许调用者通过填写发布或用途把既有会话转换成问答会话。
        """
        rows = conn.execute(
            text(
                _RECEIPT
                + """
                AND agent_id=:agent AND response->>'session_id'=:session LIMIT 2 FOR SHARE
            """
            ),
            {
                **self._params,
                "operation": _QA_OPEN,
                "agent": session.agent_id,
                "session": str(session.session_id),
            },
        ).all()
        if optional and not rows:
            return None
        if len(rows) != 1:
            raise DomainError(ErrorCode.ACL_DENIED, "问答会话不可见或已失效")
        stored = rows[0].response
        fixed: tuple[str, UUID] = stored["purpose"], UUID(stored["release_id"])
        if (purpose is not None or release is not None) and (purpose, release) != fixed:
            raise DomainError(ErrorCode.ACL_DENIED, "问答会话不可见或已失效")
        expected = _fingerprint(session.agent_id, fixed[0], fixed[1], session.expires_at)
        if expected != rows[0].request_hash:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "问答会话登记不完整")
        return fixed

    def list_qa_sessions(
        self,
        agent: UUID,
        purpose: str,
        release: UUID,
        *,
        before: UUID | None = None,
        limit: int = 20,
    ) -> tuple[tuple[AgentSession, ...], UUID | None]:
        """按创建时间列出本人在固定发布下仍有效的会话。

        游标也必须与当前主体、项目、用途和发布完全一致，过期后需从首页重取。
        仅返回会话定位信息，不回读历史正文或生成新会话。
        """
        operation = "qa.session.list"
        with self._qa_transaction(operation, agent, Action.READ) as conn:
            if (
                type(limit) is not int
                or not 1 <= limit <= 50
                or (before is not None and not isinstance(before, UUID))
            ):
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "会话分页参数无效")
            self._registry.resolve_for_task(conn, self._access, agent, purpose, release)
            # 仅承认已登记的问答创建回执。通用会话即使共用同一智能体也不应返回。
            # 创建时间可能相同，使用会话编号作第二排序键，避免并发新建时翻页重复。
            query = """
                SELECT s.session_id,s.tenant_id,s.project_id,s.principal_id,s.agent_id,
                    s.version,s.expires_at,c.created_at
                FROM agent_session s JOIN agent_command c
                  ON c.tenant_id=s.tenant_id AND c.project_id=s.project_id
                 AND c.actor_id=s.principal_id AND c.agent_id=s.agent_id
                 AND c.response->>'session_id'=CAST(s.session_id AS text)
                WHERE s.tenant_id=:tenant AND s.project_id=:project AND s.principal_id=:actor
                  AND s.agent_id=:agent AND s.expires_at>clock_timestamp()
                  AND c.operation=:operation
                  AND c.response->>'purpose'=:purpose AND c.response->>'release_id'=:release
            """
            params: dict[str, Any] = {
                **self._params,
                "agent": agent,
                "operation": _QA_OPEN,
                "purpose": purpose,
                "release": str(release),
                "size": limit + 1,
            }
            if before is not None:
                params["before"] = before
                anchor = conn.execute(
                    text(query + " AND s.session_id=:before FOR SHARE OF s,c"), params
                ).first()
                if anchor is None:
                    raise DomainError(ErrorCode.ACL_DENIED, "会话游标不可用")
                self._qa_binding(conn, self._session(conn, before, agent), purpose, release)
                params["created"] = anchor.created_at
                query += " AND (c.created_at,s.session_id)<(:created,:before)"
            rows = (
                conn.execute(
                    text(
                        query + " ORDER BY c.created_at DESC,s.session_id DESC"
                        " LIMIT :size FOR SHARE OF s,c"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            sessions = []
            for row in rows[:limit]:
                item = AgentSession.model_validate(
                    {k: v for k, v in row.items() if k != "created_at"}
                )
                self._qa_binding(conn, item, purpose, release)
                sessions.append(item)
            self._access.audit(conn, operation, agent, allowed=True, reason="ALLOW")
            return tuple(sessions), sessions[-1].session_id if len(rows) > limit else None

    def require_session(
        self,
        session_id: UUID,
        agent: UUID,
        *,
        purpose: str | None = None,
        release: UUID | None = None,
    ) -> AgentSession:
        """以当前可信身份读取问答会话版本，复核其固定发布仍可用。

        消息提交端可同时指定本次任务的用途和发布，两者须与创建回执一致。
        """
        operation = "qa.session.read"
        with self._qa_transaction(operation, session_id, Action.READ) as conn:
            session = self._session(conn, session_id, agent)
            fixed = self._qa_binding(conn, session, purpose, release)
            if fixed is None:
                raise DomainError(ErrorCode.ACL_DENIED, "缺少问答会话登记")
            self._registry.resolve_for_task(conn, self._access, agent, *fixed)
            self._qa_audit(conn, operation, session)
            return session

    def _turn(self, conn: Connection, row: RowMapping, release: UUID, digest: str) -> SessionTurn:
        """核对最后一次提交检查点和输入、输出对象的实时读取授权。

        已完成的历史不复用当次运行截止时间或预算，凭据及对象版本必须当前有效。
        """
        cp = Checkpoint.model_validate(row["body"])
        if (
            cp.digest() != row["digest"]
            or cp.release_id != release
            or cp.ir_digest != digest
            or cp.input_ref != row["input_ref"]
            or cp.input_digest != row["input_digest"]
            or cp.output_ref is None
            or cp.output_digest is None
            or cp.output_ref != row["result_ref"]
            or cp.output_digest != row["result_digest"]
        ):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "问答记录与提交检查点不符")
        self._access.authorize(conn, cp.input_ref, Action.READ, cp.input_digest)
        self._access.authorize(conn, cp.output_ref, Action.READ, cp.output_digest)
        return SessionTurn(
            row["run_id"],
            cp.input_ref,
            cp.input_digest,
            cp.output_ref,
            cp.output_digest,
            row["created_at"],
            row["revision"],
        )

    def submitted_answer(
        self, conn: Connection, access: "PgAccess", run: UUID, result: UUID, revision: int
    ) -> SessionTurn:
        """在反馈事务内回查本人当前会话中已完整提交的指定回答。

        反馈的版本取自成功运行行，输入输出绑定取自检查点。普通任务的结果、
        未完成的回答和历史会话旧版均不能用于评分或提议经验。
        """
        if access is not self._access or not conn.in_transaction() or type(revision) is not int:
            raise DomainError(ErrorCode.ACL_DENIED, "无法访问该回答")
        item, session = self._detail(conn, run)
        if session is None:
            raise DomainError(ErrorCode.ACL_DENIED, "无法访问该回答")
        access.authorize(conn, session.project_id, Action.READ, "1")
        agent, purpose, release = item["agent_id"], item["purpose"], item["release_id"]
        self._qa_binding(conn, session, purpose, release)
        spec = self._registry.resolve_for_task(conn, access, agent, purpose, release)
        # 与历史页使用完全相同的成功终态约束和最后一个检查点。不能从本次
        # 提交的结果编号反向猜测任务归属，也不能接受仍未提交的候选对象。
        rows = _history_rows(
            conn,
            {
                **self._params,
                "session": session.session_id,
                "version": session.version,
                "agent": agent,
                "purpose": purpose,
                "release": release,
                "before": run,
            },
            anchor=True,
        )
        if len(rows) != 1 or rows[0]["result_ref"] != result or rows[0]["revision"] != revision:
            raise DomainError(ErrorCode.ACL_DENIED, "无法访问该回答")
        return self._turn(conn, rows[0], release, spec["digest"])

    def qa_history(
        self,
        session_id: UUID,
        agent: UUID,
        purpose: str,
        release: UUID,
        *,
        before: UUID | None = None,
        limit: int = 20,
    ) -> tuple[tuple[SessionTurn, ...], UUID | None]:
        """分页读取当前会话版本下已完整成功提交的问答引用，最近的运行在前。

        游标只能来自同一授权范围内的已完成运行。主库时间相同时按运行编号
        稳定排序，返回最后一项作为下一页的排他游标，不传出探测行的身份。
        """
        operation = "qa.session.history"
        with self._qa_transaction(operation, session_id, Action.READ) as conn:
            if (
                type(limit) is not int
                or not 1 <= limit <= 100
                or (before is not None and not isinstance(before, UUID))
            ):
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "问答分页参数无效")
            session = self._session(conn, session_id, agent)
            self._qa_binding(conn, session, purpose, release)
            spec = self._registry.resolve_for_task(conn, self._access, agent, purpose, release)
            params: dict[str, Any] = {
                **self._params,
                "session": session_id,
                "agent": agent,
                "version": session.version,
                "purpose": purpose,
                "release": release,
                "limit": limit + 1,
            }
            if before is not None:
                params["before"] = before
                cursor = _history_rows(conn, params, anchor=True)
                if len(cursor) != 1:
                    raise DomainError(ErrorCode.ACL_DENIED, "问答游标不可用")
                anchor = self._turn(conn, cursor[0], release, spec["digest"])
                params["created"] = anchor.created_at
            rows = _history_rows(conn, params, anchor=False)
            turns = tuple(self._turn(conn, row, release, spec["digest"]) for row in rows[:limit])
            self._qa_audit(conn, operation, session)
            return turns, turns[-1].run_id if len(rows) > limit else None

    def _find(
        self, conn: Connection, run: UUID
    ) -> tuple[dict[str, Any], AgentSession | None] | None:
        """仅锁定当前主体和项目登记的运行，并核对原会话版本。

        纯 M09 任务可能没有智能体登记。只允许重试回调把缺失当作无需复制，
        读取、恢复和完成操作都必须由下方的详情入口拒绝缺失。
        """
        row = (
            conn.execute(
                text(
                    "SELECT * FROM agent_run_detail WHERE tenant_id=:tenant "
                    "AND project_id=:project AND principal_id=:actor AND run_id=:run FOR SHARE"
                ),
                {**self._params, "run": run},
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        session = None
        if row["session_id"]:
            session = self._session(conn, row["session_id"], row["agent_id"])
            if session.version != row["session_version"]:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "会话版本已经变更")
        return dict(row), session

    def _detail(self, conn: Connection, run: UUID) -> tuple[dict[str, Any], AgentSession | None]:
        """在已授权的运行范围中取回固定登记和可选会话。

        跨主体请求和未知运行对外保持相同错误。
        """
        detail = self._find(conn, run)
        if detail is None:
            raise DomainError(ErrorCode.ACL_DENIED, "无权访问运行详情")
        return detail

    def _authorize(self, conn: Connection, item: dict[str, Any]) -> None:
        """以登记的固定发布、用途和对象摘要复查所有资源。

        预算引用不产生新的可消费额度，剩余额度仍由 M02 在实际调用时核对。
        """
        self._registry.resolve_for_task(
            conn, self._access, item["agent_id"], item["purpose"], item["release_id"]
        )
        self._access.authorize(conn, item["budget_ref"], Action.EXECUTE, "1")
        self._access.authorize(conn, item["input_ref"], Action.READ, item["input_digest"])
        if item["result_ref"] is not None:
            self._access.authorize(conn, item["result_ref"], Action.READ, item["result_digest"])

    def retry(self, conn: Connection, access: "PgAccess", prior: UUID, new_run: UUID) -> None:
        """在 M09 的手动重试事务内为新根运行登记原有的固定调用范围。

        仅对已有智能体详情的运行生效。不继承已提交结果，不重新分配预算，
        任一授权或写入失败都交由 M09 回滚整次重试与投递。
        """
        if access is not self._access:
            raise DomainError(ErrorCode.ACL_DENIED, "重试登记上下文不匹配")
        access.assert_live(conn)
        detail = self._find(conn, prior)
        if detail is None:
            return
        item, _ = detail
        access.authorize(conn, self._params["project"], Action.EXECUTE, "1")
        self._authorize(conn, item)
        if prior == new_run or item["result_ref"] is not None:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "不能重复登记或复制已有输出")
        # 旧行及会话由同一连接持有共享锁。只替换运行标识和本次请求的追踪标识，
        # 不使用原始调用方重新提供的参数，也不把结果或费用余额写到新运行。
        conn.execute(
            text(
                "INSERT INTO agent_run_detail(tenant_id,project_id,principal_id,run_id,"
                "agent_id,release_id,input_ref,input_digest,trace_id,budget_ref,"
                "session_id,session_version,purpose) "
                "SELECT tenant_id,project_id,principal_id,:new_run,agent_id,release_id,"
                "input_ref,input_digest,:trace,budget_ref,session_id,session_version,purpose "
                "FROM agent_run_detail WHERE tenant_id=:tenant AND project_id=:project "
                "AND principal_id=:actor AND run_id=:prior AND result_ref IS NULL RETURNING run_id"
            ),
            {**self._params, "prior": prior, "new_run": new_run},
        ).scalar_one()
        access.audit(conn, "agent.retry", new_run, allowed=True, reason="ALLOW")

    def context(self, run_id: UUID, deadline: datetime, trace_id: UUID) -> RunContext:
        """从登记记录恢复已授权的单智能体根运行，不能用于构造子任务。

        M09 传入实际截止时间和运行追踪标识。这里核对追踪标识及时间有效性，
        不复制截止时间，不以恢复请求自身的追踪标识替换原运行标识。
        """
        try:
            with self._engine.begin() as conn:
                if (
                    not isinstance(run_id, UUID)
                    or not isinstance(trace_id, UUID)
                    or not isinstance(deadline, datetime)
                    or deadline.utcoffset() is None
                ):
                    raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "缺少有效的运行参数")
                self._access.authorize(conn, self._params["project"], Action.EXECUTE, "1")
                self._access.authorize(conn, self._params["project"], Action.READ, "1")
                item, _ = self._detail(conn, run_id)
                if trace_id != item["trace_id"]:
                    raise DomainError(ErrorCode.ACL_DENIED, "运行追踪标识不一致")
                self._authorize(conn, item)
                ctx = RunContext(
                    principal=self._access.principal,
                    project_id=item["project_id"],
                    agent_id=item["agent_id"],
                    root_run_id=run_id,
                    parent_run_id=None,
                    run_id=run_id,
                    release_id=item["release_id"],
                    trace_id=trace_id,
                    budget_ref=item["budget_ref"],
                    deadline=deadline,
                    purpose=item["purpose"],
                    session_id=item["session_id"],
                )
                # 会话、资源或发布检查可能等待数据库锁，返回上下文前再次核对时效。
                if ctx.deadline <= datetime.now(UTC):
                    raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "运行已超过截止时间")
                self._access.assert_live(conn)
                self._access.audit(conn, "agent.context", run_id, allowed=True, reason="ALLOW")
                return ctx
        except SQLAlchemyError:
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except DomainError as exc:
            code = exc.code
        except (ValueError, TypeError, OverflowError):
            code = ErrorCode.MODEL_SCHEMA_INVALID
        resource = run_id if isinstance(run_id, UUID) else self._params["project"]
        self._access.reject(self._engine, "agent.context", resource, code)
        raise DomainError(code, "无法恢复智能体运行上下文") from None

    def load(self, ctx: RunContext) -> tuple[AgentRunDetail, AgentSession | None]:
        """恢复经 M09 传递的受控上下文，避免旧版本或他人的会话串入运行。

        每次重新检查发布、主体、项目、输入和预算引用，运行取消由 M09 单独核对。
        """
        try:
            with self._engine.begin() as conn:
                if (
                    ctx.project_id != self._params["project"]
                    or ctx.principal != self._access.principal
                ):
                    raise DomainError(ErrorCode.ACL_DENIED, "主体或项目不一致")
                self._access.authorize(conn, ctx.project_id, Action.READ, "1")
                item, session = self._detail(conn, ctx.run_id)
                if (
                    item["agent_id"] != ctx.agent_id
                    or item["release_id"] != ctx.release_id
                    or item["budget_ref"] != ctx.budget_ref
                    or item["session_id"] != ctx.session_id
                    or item["principal_id"] != ctx.principal.principal_id
                    or item["project_id"] != ctx.project_id
                    or item["purpose"] != ctx.purpose
                    or item["trace_id"] != ctx.trace_id
                ):
                    raise DomainError(ErrorCode.ACL_DENIED, "运行登记范围不一致")
                self._authorize(conn, item)
                self._access.audit(conn, "agent.detail", ctx.run_id, allowed=True, reason="ALLOW")
                return AgentRunDetail(
                    run_id=ctx.run_id,
                    release_id=ctx.release_id,
                    session_id=ctx.session_id,
                    input_ref=item["input_ref"],
                    result_ref=item["result_ref"],
                ), session
        except SQLAlchemyError:
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except DomainError as exc:
            code = exc.code
        self._access.reject(self._engine, "agent.detail", ctx.run_id, code)
        raise DomainError(code, "无法恢复运行详情") from None

    def registration(self, budget_ref: UUID, session: AgentSession | None = None) -> "Registration":
        """为服务端的任务创建命令固定预算及可选会话范围。

        返回的登记器只允许与本次请求一起提交，禁止用客户端替换。
        """
        return Registration(self, budget_ref, session)

    def complete(self, conn: Connection, run: UUID, result: UUID, digest: str) -> None:
        """在 M09 成功事务内仅写入已验证输出的引用。

        同一结果不能由第二个尝试改写，最终栅栏失败时变更一并回滚。
        """
        self._access.assert_live(conn)
        item, _ = self._detail(conn, run)
        self._access.authorize(conn, item["budget_ref"], Action.EXECUTE, "1")
        changed = conn.execute(
            text(
                "UPDATE agent_run_detail SET result_ref=:result,result_digest=:digest WHERE "
                "tenant_id=:tenant AND project_id=:project AND principal_id=:actor "
                "AND run_id=:run AND result_ref IS NULL RETURNING run_id"
            ),
            {**self._params, "run": run, "result": result, "digest": digest},
        ).first()
        if not changed:
            raise DomainError(ErrorCode.STALE_FENCE, "结果已提交或执行范围不一致")


class Registration:
    """只在创建任务事务中登记固定调用范围。

    业务调用方不能从外部传入可信主体、运行标识或自报预算结算结果。
    """

    def __init__(self, journal: AgentJournal, budget: UUID, session: AgentSession | None) -> None:
        """记录调用方持有的会话版本，实际写入时重新查库。

        幂等指纹同时绑定可选会话和已分配预算，禁止同键替换调用范围。
        """
        self._journal = journal
        self._budget = budget
        self._session = session
        identity = (
            f"{budget}/{session.session_id if session else ''}/{session.version if session else 0}"
        )
        self.digest = hashlib.sha256(identity.encode()).hexdigest()

    def authorize_replay(
        self, conn: Connection, access: "PgAccess", run: UUID, task: CreateTask
    ) -> None:
        """使用锁定的原始登记核对回执，拒绝会话换版和已撤销的预算。

        任务服务已经核对请求指纹和当前输入授权，但会话和预算属运行登记范围，
        不得通过相同的幂等键跳过。只读复核不向额度账发起新预占。
        """
        journal = self._journal
        if access is not journal._access:
            raise DomainError(ErrorCode.ACL_DENIED, "重放上下文不匹配")
        item, session = journal._detail(conn, run)
        if (
            item["budget_ref"] != self._budget
            or session != self._session
            or item["agent_id"] != task.agent_id
            or item["release_id"] != task.release_id
            or item["purpose"] != task.purpose
            or item["input_ref"] != task.input_ref
            or item["input_digest"] != task.input_digest
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "原始登记与请求范围不一致")
        access.authorize(conn, self._budget, Action.EXECUTE, "1")
        if session:
            journal._qa_binding(conn, session, task.purpose, task.release_id, optional=True)

    def __call__(self, conn: Connection, access: "PgAccess", run: UUID, task: CreateTask) -> None:
        """把运行关联写入任务事务，失败时拒绝整笔新任务。

        会话按租户、项目、主体和智能体求交，预算引用仍需 M02 实际校验额度。
        """
        journal = self._journal
        if access is not journal._access:
            raise DomainError(ErrorCode.ACL_DENIED, "登记上下文不匹配")
        access.authorize(conn, self._budget, Action.EXECUTE, "1")
        session = self._session
        if session and journal._session(conn, session.session_id, task.agent_id) != session:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "会话已改变")
        if session:
            # 运行登记不能绕过问答入口，借用另一个发布或用途的会话。
            journal._qa_binding(conn, session, task.purpose, task.release_id, optional=True)
        conn.execute(
            text(
                "INSERT INTO agent_run_detail(tenant_id,project_id,principal_id,run_id,"
                "agent_id,release_id,input_ref,input_digest,trace_id,budget_ref,"
                "session_id,session_version,purpose) VALUES (:tenant,:project,:actor,:run,"
                ":agent,:release,:input,:digest,:trace,:budget,:session,:version,:purpose)"
            ),
            {
                **journal._params,
                "run": run,
                "agent": task.agent_id,
                "release": task.release_id,
                "input": task.input_ref,
                "digest": task.input_digest,
                "budget": self._budget,
                "purpose": task.purpose,
                "session": session.session_id if session else None,
                "version": session.version if session else None,
            },
        )
