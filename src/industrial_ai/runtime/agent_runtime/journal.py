"""M06 受控会话与运行详情的 PostgreSQL 实现。

会话属于主体、项目和智能体，登记和结果写入借用 M09 的主库事务。
不复制运行状态或保存输入和输出原文。
"""

import hashlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.agent_runtime.contracts import AgentRunDetail, AgentSession, RunContext
from industrial_ai.runtime.task_engine.contracts import CreateTask

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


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
