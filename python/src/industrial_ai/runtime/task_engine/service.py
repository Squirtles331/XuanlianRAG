"""M09 的任务创建、状态投影与控制命令。

Task 只记录请求。运行版本只由 task_run 提供，事件是该事务的历史记录。
本服务不执行网络任务，写入持久调度请求后立即返回。
"""

import hashlib
import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import OutboxRelay, payload_hash_of
from industrial_ai.infrastructure.persistence.models import RunStatus, StepStatus
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.task_engine.contracts import (
    TERMINAL,
    Checkpoint,
    ControlRun,
    CreateTask,
    check_run,
    check_step,
)

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


type _Data = dict[str, Any]

_RUN = """SELECT r.*, t.agent_id, t.purpose FROM task_run r
          JOIN task t ON t.id=r.task_id AND t.tenant_id=r.tenant_id
          WHERE t.tenant_id=:tenant AND t.owner=:actor AND t.project_id=:project """
_FIELDS = (
    "task_id",
    "id",
    "root_run_id",
    "parent_run_id",
    "release_id",
    "status",
    "row_version",
    "trace_id",
    "deadline",
    "terminal_at",
    "error_code",
    "retry_of",
)


class RunRegistration(Protocol):
    """上游登记与重放授权共用的任务事务端口。

    指纹绑定初始范围。回执重放只做权限复核，不重复写入详情或分配资源。
    """

    digest: str

    def __call__(self, conn: Connection, access: "PgAccess", run: UUID, task: CreateTask) -> None:
        """首次创建时登记上游范围。

        登记失败必须随主事务撤回任务及投递记录。
        """
        ...

    def authorize_replay(
        self, conn: Connection, access: "PgAccess", run: UUID, task: CreateTask
    ) -> None:
        """重放前验证原始运行与上游授权。

        历史幂等命令不能充当持久权限凭证。
        """
        ...


class TaskRegistry(Protocol):
    """向 M05 请求同一事务内的固定版本校验。

    创建时及之后每次执行前都必须重新检查实时授权及发布状态。
    """

    def resolve_for_task(
        self, conn: Connection, access: "PgAccess", agent_id: UUID, purpose: str, release_id: UUID
    ) -> _Data:
        """使用调用方的授权和事务重新解析清单。

        版本不可见、失效、被禁用或已撤权时必须拒绝。
        """
        ...


def _view(run: _Data) -> _Data:
    """投影白名单字段，隐藏输入、正文、审批、幂等键以及其他内部上下文。

    时间统一用 UTC，幂等回执和首次响应使用相同的 JSON 格式。
    """
    result = {}
    for key in _FIELDS:
        value = run[key]
        if isinstance(value, datetime):
            value = value.astimezone(UTC).isoformat().replace("+00:00", "Z")
        elif isinstance(value, UUID):
            value = str(value)
        result["run_id" if key == "id" else key] = value
    return result


def _accepted(task: UUID, run: UUID) -> _Data:
    """返回任务和运行标识，控制操作只针对具体运行。

    同一任务重试产生新运行，不改写旧运行的状态或历史。
    """
    url = f"/api/v1/runs/{run}"
    return dict(task_id=str(task), run_id=str(run), status_url=url, events_url=url + "/events")


def _conflict() -> DomainError:
    """统一返回运行版本或状态冲突。

    不附带历史状态，客户端重新授权查询后再决定操作。
    """
    return DomainError(ErrorCode.VERSION_CONFLICT, "任务版本或状态冲突")


class TaskService:
    """按请求装配的任务应用服务。

    仅操作本租户、本项目且由当前主体发起的运行，权限来自实时查询。
    """

    def __init__(
        self,
        engine: Engine,
        access: "PgAccess",
        *,
        registry: TaskRegistry,
        retry_registration: Callable[[Connection, "PgAccess", UUID, UUID], None] | None = None,
    ) -> None:
        """固定服务端传递的主体、项目和注册表端口。

        禁止从任务正文补充缺失的授权范围。
        """
        if access.project_id is None:
            raise DomainError(ErrorCode.ACL_DENIED, "任务缺少项目")
        self._db = engine
        self._access = access
        self._project = access.project_id
        self._registry = registry
        self._retry_registration = retry_registration
        self._scope = {
            "tenant": access.principal.tenant_id,
            "actor": access.principal.principal_id,
            "project": access.project_id,
            "trace": access.trace_id,
        }

    @contextmanager
    def _transaction(
        self, operation: str, action: Action, ref: UUID | None = None
    ) -> Iterator[Connection]:
        """项目授权与业务变更、成功审计共用主库事务，失败审计在回滚后另写。

        数据库或连接中断禁止伪造成功。调用者以原键恢复提交结果。
        """
        resource = ref or self._project
        try:
            with self._db.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                self._access.authorize(conn, self._project, action, "1")
                yield conn
                self._access.assert_live(conn)
                self._access.audit(conn, operation, resource, allowed=True, reason="ALLOW")
            return
        except DomainError as exc:
            code = exc.code
        except (SQLAlchemyError, OSError):
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except (TypeError, ValueError, KeyError):
            code = ErrorCode.RECOVERY_REQUIRED
        self._access.reject(self._db, operation, resource, code)
        raise DomainError(code, "任务操作未完成") from None

    def _load(self, conn: Connection, ref: UUID, *, write: bool = False) -> _Data:
        """仅从当前授权项目查找本人运行，拒绝通过对象标识探测其他范围。

        写操作先行加锁，后续仍须用行版本校验客户端实际见到的状态。
        """
        lock = " FOR UPDATE OF r" if write else " FOR SHARE OF r"
        row = (
            conn.execute(text(_RUN + " AND r.id=:run" + lock), {**self._scope, "run": ref})
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(ErrorCode.ACL_DENIED, "无权访问该运行")
        return dict(row)

    def _verify(self, conn: Connection, req: CreateTask) -> str:
        """复核输入的授权版本和智能体发布，禁止自动选择当前别名。

        输入使用受控引用，内容摘要同时用作资源授权的对象版本。
        """
        self._access.authorize(conn, req.input_ref, Action.READ, req.input_digest)
        item = self._registry.resolve_for_task(
            conn, self._access, req.agent_id, req.purpose, req.release_id
        )
        return str(item["digest"])

    def _snapshot(self, conn: Connection, run: _Data, *, authorize: bool = True) -> Checkpoint:
        """从最新不可变检查点恢复固定版本及输入，损坏的记录不能继续运行。

        仅在停止调度时允许跳过原执行权限，防止已撤权的任务无法止损。
        """
        row = (
            conn.execute(
                text(
                    "SELECT body,digest FROM task_checkpoint WHERE tenant_id=:tenant "
                    "AND run_id=:run ORDER BY version DESC LIMIT 1"
                ),
                {**self._scope, "run": run["id"]},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "缺少检查点")
        cp = Checkpoint.model_validate(row["body"])
        if cp.digest() != row["digest"] or cp.release_id != run["release_id"]:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "检查点与运行不一致")
        if authorize:
            req = CreateTask(
                agent_id=run["agent_id"],
                purpose=run["purpose"],
                release_id=cp.release_id,
                input_ref=cp.input_ref,
                input_digest=cp.input_digest,
                deadline=run["deadline"],
            )
            if cp.ir_digest != self._verify(conn, req):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "发布摘要已变化")
            if cp.output_ref is not None:
                self._access.authorize(conn, cp.output_ref, Action.READ, str(cp.output_digest))
        return cp

    def checkpoint(self, run_id: UUID) -> Checkpoint:
        """返回可恢复的检查点，供受信进程调度前重验。

        只包含引用和摘要，没有可由客户端重写的运行状态。
        """
        with self._transaction("task.checkpoint", Action.EXECUTE, run_id) as conn:
            return self._snapshot(conn, self._load(conn, run_id))

    def _command(
        self,
        conn: Connection,
        operation: str,
        key: str,
        payload: _Data,
        apply: Callable[[str, str], _Data],
        replay: Callable[[UUID], None] | None = None,
    ) -> _Data:
        """按项目、操作和主体串行化幂等键，历史结果在实时授权通过后才能重放。

        同一原始键在不同项目使用不同落库摘要，兼容早期 Task 唯一约束。
        """
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,128}", key):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "幂等键无效")
        fingerprint = payload_hash_of(payload)
        token = hashlib.sha256(f"{self._project}/{key}".encode()).hexdigest()
        args = {**self._scope, "op": operation, "key": token, "hash": fingerprint}
        conn.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:scope,1))"),
            {"scope": f"{self._scope['tenant']}/{self._scope['actor']}/{operation}/{token}"},
        )
        old = (
            conn.execute(
                text(
                    "SELECT request_hash,response,run_id FROM task_command WHERE "
                    "tenant_id=:tenant AND project_id=:project AND actor_id=:actor "
                    "AND operation=:op AND key_hash=:key"
                ),
                args,
            )
            .mappings()
            .first()
        )
        if old is not None:
            if old["request_hash"] != fingerprint:
                raise _conflict()
            if not isinstance(old["response"], dict) or old["response"].get("run_id") != str(
                old["run_id"]
            ):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "命令回执与运行不一致")
            if replay is not None:
                replay(old["run_id"])
            return dict(old["response"])
        result = apply(token, fingerprint)
        conn.execute(
            text(
                "INSERT INTO task_command(tenant_id,project_id,actor_id,operation,"
                "key_hash,request_hash,run_id,response) VALUES "
                "(:tenant,:project,:actor,:op,:key,:hash,:run,CAST(:response AS jsonb))"
            ),
            {**args, "run": UUID(result["run_id"]), "response": json.dumps(result)},
        )
        return result

    def _event(
        self,
        conn: Connection,
        run: _Data,
        *,
        step: UUID | None = None,
        state: StepStatus | None = None,
        attempt: UUID | None = None,
        action_id: UUID | None = None,
        decision: str | None = None,
    ) -> None:
        """根运行锁串行化事件序号，事件与本次状态处于同一个提交边界。

        仅保存前端可展示的标识和枚举，不包含输入、授权凭据或异常原文。
        """
        args = {**self._scope, "root": run["root_run_id"], "run": run["id"]}
        conn.execute(
            text("SELECT id FROM task_run WHERE tenant_id=:tenant AND id=:root FOR UPDATE"), args
        ).scalar_one()
        data = {
            "task_id": run["task_id"],
            "parent_run_id": run["parent_run_id"],
            "agent_release_id": run["release_id"],
            "step_id": step,
            "attempt_id": attempt,
            "status": state or run["status"],
            "row_version": run["row_version"],
            "error_code": run["error_code"],
        }
        kind = "step.state" if step else "run.state"
        if action_id is not None:
            if decision not in {None, "approve", "reject", "expired"}:
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "人工操作类型无效")
            kind = "human.waiting" if decision is None else "human.decision"
            data.update(action_id=action_id, decision=decision)
        conn.execute(
            text(
                "INSERT INTO task_event(tenant_id,root_run_id,seq,event_type,"
                "event_version,run_id,trace_id,sanitized_data) SELECT :tenant,:root,"
                "COALESCE(max(seq),0)+1,:kind,'1',:run,:trace,:data FROM task_event "
                "WHERE tenant_id=:tenant AND root_run_id=:root"
            ),
            {
                **args,
                "trace": str(self._access.trace_id),
                "kind": kind,
                "data": json.dumps(data, default=str),
            },
        )

    def _move(
        self,
        conn: Connection,
        run: _Data,
        version: int,
        target: RunStatus,
        error: ErrorCode | None = None,
    ) -> _Data:
        """只使用既有运行状态机，在一个 CAS 内推进状态、版本、错误和终态时间。

        创建和恢复排队时产生唯一调度通知，网络投递在本事务提交之后独立运行。
        """
        current = RunStatus(run["status"])
        check_run(current, target)
        if target == RunStatus.WAITING_RECONCILIATION:
            error = ErrorCode.EFFECT_UNKNOWN
        requires_error = target in {RunStatus.FAILED, RunStatus.WAITING_RECONCILIATION}
        if target == RunStatus.CANCELLED and error == ErrorCode.DEADLINE_EXCEEDED:
            requires_error = True
        if run["row_version"] != version or requires_error != (error is not None):
            raise _conflict()
        if target in {RunStatus.QUEUED, RunStatus.RUNNING} and run["deadline"] <= datetime.now(UTC):
            raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "任务已超时")
        updated = (
            conn.execute(
                text(
                    "UPDATE task_run SET status=:target,row_version=row_version+1,"
                    "updated_at=now(),terminal_at=CASE WHEN :terminal THEN now() ELSE NULL END,"
                    "error_code=:error WHERE tenant_id=:tenant AND id=:run AND status=:current "
                    "AND row_version=:version RETURNING *"
                ),
                {
                    **self._scope,
                    "target": target.value,
                    "run": run["id"],
                    "terminal": target in TERMINAL,
                    "current": current.value,
                    "version": version,
                    "error": error.value if error else None,
                },
            )
            .mappings()
            .first()
        )
        if updated is None:
            raise _conflict()
        run.update(updated)
        self._event(conn, run)
        if target == RunStatus.QUEUED:
            # 会话只借用当前连接，不能独立提交 PG；投递失败时整条运行状态也回滚。
            with Session(bind=conn, join_transaction_mode="rollback_only") as session:
                OutboxRelay.enqueue(
                    session,
                    self._scope["tenant"],
                    f"run:{run['id']}:{version + 1}",
                    "task_run",
                    run["id"],
                    version + 1,
                    "schedule",
                    _view(run),
                    "Interactive",
                )
                session.commit()
        return _view(run)

    def _start(
        self,
        conn: Connection,
        task: UUID,
        deadline: datetime,
        cp: Checkpoint,
        retry: UUID | None = None,
    ) -> _Data:
        """准备一条全新根运行和首个可领取步骤，同时落库检查点及调度事件。

        重试只保留输入、发布版本和先前运行关联，不沿用旧输出或对账凭据。
        """
        run_id, step = uuid4(), uuid4()
        args = {
            **self._scope,
            "run": run_id,
            "task": task,
            "release": cp.release_id,
            "retry": retry,
            "deadline": deadline,
            "step": step,
            "input": str(cp.input_ref),
            "digest": cp.input_digest,
        }
        row = (
            conn.execute(
                text(
                    "INSERT INTO task_run(id,tenant_id,task_id,root_run_id,run_kind,"
                    "release_id,status,deadline,trace_id,retry_of) VALUES (:run,:tenant,:task,:run,"
                    "'agent',:release,'created',:deadline,:trace,:retry) RETURNING *"
                ),
                args,
            )
            .mappings()
            .one()
        )
        run = dict(row)
        self._event(conn, run)
        check_step(StepStatus.PENDING, StepStatus.READY)
        conn.execute(
            text(
                "INSERT INTO step_run(id,tenant_id,run_id,logical_node_id,occurrence,"
                "step_status,input_ref,input_digest,effect_policy) VALUES "
                "(:step,:tenant,:run,'agent',1,'ready',:input,:digest,'unknown')"
            ),
            args,
        )
        self._event(conn, run, step=step, state=StepStatus.READY)
        conn.execute(
            text(
                "INSERT INTO task_checkpoint(id,tenant_id,run_id,version,body,digest,"
                "trace_id) VALUES (:id,:tenant,:run,1,CAST(:body AS jsonb),:checksum,:trace)"
            ),
            {**args, "id": uuid4(), "body": cp.model_dump_json(), "checksum": cp.digest()},
        )
        self._move(conn, run, 1, RunStatus.QUEUED)
        return _accepted(task, run_id)

    def create(
        self,
        data: CreateTask,
        key: str,
        *,
        registration: RunRegistration | None = None,
        registration_digest: str | None = None,
    ) -> _Data:
        """供已通过上游输入检查的服务创建任务，不直接开放给 HTTP 调用方。

        对象内容留在受控存储，任务只保存输入引用和摘要。
        """
        with self._transaction("task.create", Action.EXECUTE) as conn:
            data = CreateTask.model_validate(data)
            digest = self._verify(conn, data)
            payload = data.model_dump(mode="json")
            if registration is not None:
                if (
                    not registration_digest
                    or not re.fullmatch(r"[0-9a-f]{64}", registration_digest)
                    or registration.digest != registration_digest
                ):
                    raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "登记范围摘要无效")
                payload["registration_digest"] = registration_digest
            elif registration_digest is not None:
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "缺少运行登记端口")

            def _replay(run: UUID) -> None:
                """同键请求在命令锁内复核实时授权。

                首次登记回调含写入逻辑，不可直接用于重放检查。
                """
                if registration is not None:
                    registration.authorize_replay(conn, self._access, run, data)

            def _insert(token: str, fingerprint: str) -> _Data:
                """只在本键没有成功回执时执行一次创建。

                截止时间在真正进入队列时检查，禁止重试刷新时限。
                """
                task = uuid4()
                conn.execute(
                    text(
                        "INSERT INTO task(id,tenant_id,project_id,agent_id,purpose,"
                        "idempotency_key,payload_hash,owner,request_type,status) VALUES "
                        "(:task,:tenant,:project,:agent,:purpose,:key,:hash,:actor,'agent','open')"
                    ),
                    {
                        **self._scope,
                        "task": task,
                        "agent": data.agent_id,
                        "purpose": data.purpose,
                        "key": token,
                        "hash": fingerprint,
                    },
                )
                cp = Checkpoint(
                    release_id=data.release_id,
                    ir_digest=digest,
                    input_ref=data.input_ref,
                    input_digest=data.input_digest,
                )
                accepted = self._start(conn, task, data.deadline, cp)
                # 下游登记使用同一事务，失败时不得留下可投递却没有运行范围的任务。
                if registration is not None:
                    registration(conn, self._access, UUID(accepted["run_id"]), data)
                return accepted

            return self._command(conn, "create", key, payload, _insert, _replay)

    def get_run(self, run_id: UUID) -> _Data:
        """返回当前可见运行的权威状态。

        旧任务标识不能用于绕过后续的输入撤权或清单停用。
        """
        with self._transaction("task.get", Action.READ, run_id) as conn:
            run = self._load(conn, run_id)
            self._snapshot(conn, run)
            return _view(run)

    def _page(
        self, conn: Connection, cursor: UUID | None, limit: int, parent: UUID | None
    ) -> _Data:
        """分页读取根任务的最新运行或指定运行的直接子运行。

        分页游标只引用可见对象，不使用被过滤对象作为下一页标识。
        """
        if type(limit) is not int or not 1 <= limit <= 100:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "分页参数无效")
        constraint = (
            "AND r.parent_run_id=:parent "
            if parent is not None
            else "AND r.parent_run_id IS NULL AND NOT EXISTS (SELECT 1 FROM task_run newer "
            "WHERE newer.tenant_id=r.tenant_id AND newer.task_id=r.task_id "
            "AND newer.parent_run_id IS NULL AND newer.retry_of=r.id) "
        )
        items: list[_Data] = []
        while True:
            rows = (
                conn.execute(
                    text(
                        _RUN + constraint + "AND (CAST(:cursor AS uuid) IS NULL OR "
                        "r.id>:cursor) ORDER BY r.id LIMIT 100"
                    ),
                    {**self._scope, "parent": parent, "cursor": cursor},
                )
                .mappings()
                .all()
            )
            for row in rows:
                run = dict(row)
                cursor = run["id"]
                try:
                    self._snapshot(conn, run)
                except DomainError as exc:
                    if exc.code not in {
                        ErrorCode.ACL_DENIED,
                        ErrorCode.REVOKED,
                        ErrorCode.APPROVAL_REQUIRED,
                        ErrorCode.NODE_DISABLED,
                    }:
                        raise
                    self._access.audit(
                        conn, "task.filter", run["id"], allowed=False, reason=exc.code.value
                    )
                    continue
                if len(items) == limit:
                    return {"items": items, "next_cursor": items[-1]["run_id"]}
                items.append(_view(run))
            if len(rows) < 100:
                return {"items": items, "next_cursor": None}

    def list_tasks(self, cursor: UUID | None, limit: int) -> _Data:
        """按当前主体和项目查询任务并投影最新根运行状态。

        重试后旧运行仍可按标识独立查询，不把历史终态当成最新状态。
        """
        with self._transaction("task.list", Action.READ) as conn:
            return self._page(conn, cursor, limit, None)

    def list_children(self, run_id: UUID, cursor: UUID | None, limit: int) -> _Data:
        """先授权父运行再查询子运行，子运行各自复核发布和输入。

        不向查询方披露未获授权的子任务数量。
        """
        with self._transaction("task.children", Action.READ, run_id) as conn:
            self._snapshot(conn, self._load(conn, run_id))
            return self._page(conn, cursor, limit, run_id)

    def list_steps(self, run_id: UUID, cursor: UUID | None, limit: int) -> _Data:
        """读取步骤及尝试和回执计数，隐藏所有外部动作参数及凭据。

        计数与当前步骤来自同一个数据库快照。
        """
        with self._transaction("task.steps", Action.READ, run_id) as conn:
            cp = self._snapshot(conn, self._load(conn, run_id))
            if type(limit) is not int or not 1 <= limit <= 100:
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "分页参数无效")
            rows = (
                conn.execute(
                    text(
                        "SELECT CAST(s.id AS text) AS step_id,s.logical_node_id AS node_id,"
                        "CASE WHEN s.input_ref=:input AND s.input_digest=:digest THEN "
                        "s.input_ref END AS input_ref,CASE WHEN s.output_ref=:output THEN "
                        "s.output_ref END AS output_ref,"
                        "s.occurrence,s.step_status AS status,(SELECT count(*) FROM step_attempt a "
                        "WHERE a.step_id=s.id AND a.tenant_id=:tenant) AS attempts,"
                        "(SELECT count(*) FROM execution_receipt e WHERE e.step_id=s.id "
                        "AND e.tenant_id=:tenant) AS receipts FROM step_run s WHERE s.run_id=:run "
                        "AND s.tenant_id=:tenant AND "
                        "(CAST(:cursor AS uuid) IS NULL OR s.id>:cursor) "
                        "ORDER BY s.id LIMIT :limit"
                    ),
                    # 历史行不能注入未授权的其他对象，只投影刚刚复核过的检查点引用。
                    {
                        **self._scope,
                        "cursor": cursor,
                        "limit": limit + 1,
                        "run": run_id,
                        "input": str(cp.input_ref),
                        "digest": cp.input_digest,
                        "output": str(cp.output_ref) if cp.output_ref else None,
                    },
                )
                .mappings()
                .all()
            )
            return {
                "items": [dict(row) for row in rows[:limit]],
                "next_cursor": rows[limit - 1]["step_id"] if len(rows) > limit else None,
            }

    def _idle(self, conn: Connection, run: _Data) -> bool:
        """确认运行没有在途动作、未完成的子任务或不明副作用。

        暂停和重试只能以一个已知安全的检查点为界，未对账时宁可拒绝。
        """
        unsafe = conn.execute(
            text("""SELECT EXISTS(
            SELECT 1 FROM step_run s WHERE s.tenant_id=:tenant AND s.run_id=:run
            AND (s.step_status NOT IN ('ready','failed','cancelled','succeeded','skipped')
                OR EXISTS (SELECT 1 FROM step_attempt a WHERE a.step_id=s.id
                         AND a.status NOT IN ('expired','committed','cancelled','failed'))
                OR EXISTS (SELECT 1 FROM execution_receipt e WHERE e.step_id=s.id
                         AND e.effect_status NOT IN ('committed','failed','cancelled')))
            UNION ALL SELECT 1 FROM task_run c WHERE c.tenant_id=:tenant AND c.parent_run_id=:run
              AND c.status NOT IN ('cancelled','failed','succeeded','partial_succeeded'))"""),
            {**self._scope, "run": run["id"]},
        ).scalar_one()
        return not unsafe

    def transition(
        self,
        run_id: UUID,
        expected_revision: int,
        target: RunStatus,
        *,
        error_code: ErrorCode | None = None,
    ) -> _Data:
        """内部调度入口，外部用户不能直接指定运行状态。

        处理任务准入与有依据的状态转换。控制动作、产出提交和对账均有独立前置，
        不能通过直接写终态、跳过尝试或伪造成功取代这些步骤。
        """
        with self._transaction("task.transition", Action.ADMIN, run_id) as conn:
            run = self._load(conn, run_id, write=True)
            self._snapshot(conn, run)
            if (
                type(expected_revision) is not int
                or target != RunStatus.RUNNING
                or run["status"] != RunStatus.QUEUED
                or error_code is not None
            ):
                raise _conflict()
            return self._move(conn, run, expected_revision, target)

    def control(self, run_id: UUID, operation: str, data: ControlRun, key: str) -> _Data:
        """执行暂停、恢复、取消或创建关联重试运行，逐次复核权限。

        请求重放只读取已提交的原回执。取消是止损动作，无需再次获得模型执行权。
        """
        if operation not in {"pause", "resume", "cancel", "retry"}:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "运行操作无效")
        with self._transaction("task." + operation, Action.WRITE, run_id) as conn:
            run = self._load(conn, run_id, write=True)
            cp = self._snapshot(conn, run, authorize=operation != "cancel")
            if operation in {"resume", "retry"}:
                self._access.authorize(conn, self._project, Action.EXECUTE, "1")

            def _apply(_token: str, _fingerprint: str) -> _Data:
                """校验当前版本后选择唯一动作，不信任客户端传入的状态。

                运行中取消先记录请求，后续完成对账与栅栏校验后才能确认取消。
                """
                version = data.expected_revision
                if run["row_version"] != version:
                    raise _conflict()
                current = RunStatus(run["status"])
                if operation == "retry":
                    return self._retry(conn, run, cp)
                if operation == "pause":
                    if (
                        current != RunStatus.RUNNING
                        or not self._idle(conn, run)
                        or cp.pending_children
                    ):
                        raise _conflict()
                    target = RunStatus.PAUSED
                elif operation == "resume":
                    if current != RunStatus.PAUSED:
                        raise _conflict()
                    target = RunStatus.QUEUED
                elif (
                    current == RunStatus.RUNNING
                    and conn.execute(
                        text(
                            "SELECT 1 FROM execution_receipt e JOIN step_run s ON e.step_id=s.id "
                            "AND s.tenant_id=e.tenant_id WHERE s.run_id=:run "
                            "AND s.tenant_id=:tenant "
                            "AND e.effect_status IN ('intent','unknown') LIMIT 1"
                        ),
                        {**self._scope, "run": run_id},
                    ).first()
                ):
                    # 一旦进入 CANCEL_REQUESTED 就没有通往对账的合法边。先在运行锁内
                    # 止住在途尝试，保留真实未知结果，不能把取消当作外部操作已撤回。
                    from industrial_ai.runtime.task_engine.worker import WorkerRuntime

                    return WorkerRuntime(self).hold_unknown(conn, run)
                elif current == RunStatus.QUEUED and self._idle(conn, run):
                    # 仅尚未领取的排队任务允许直接取消，已发出的动作不能假定已撤回。
                    check_step(StepStatus.READY, StepStatus.CANCELLED)
                    steps = (
                        conn.execute(
                            text(
                                "UPDATE step_run SET step_status='cancelled',"
                                "updated_at=now() WHERE tenant_id=:tenant AND run_id=:run "
                                "AND step_status='ready' RETURNING id"
                            ),
                            {**self._scope, "run": run_id},
                        )
                        .scalars()
                        .all()
                    )
                    for step in steps:
                        self._event(conn, run, step=step, state=StepStatus.CANCELLED)
                    target = RunStatus.CANCELLED
                else:
                    target = RunStatus.CANCEL_REQUESTED
                    if current == RunStatus.WAITING_HUMAN:
                        # 运行锁与决定入口共用。取消时原待办的 nonce 同步失效，
                        # 后续任何迟到的审批都不得唤醒已经停止的工作。
                        conn.execute(
                            text(
                                "UPDATE human_action_request SET state='cancelled',"
                                "updated_at=now() WHERE tenant_id=:tenant AND run_id=:run "
                                "AND state='pending'"
                            ),
                            {**self._scope, "run": run_id},
                        )
                return self._move(conn, run, version, target)

            return self._command(
                conn, operation, key, {"id": str(run_id), **data.model_dump()}, _apply
            )

    def _retry(self, conn: Connection, run: _Data, cp: Checkpoint) -> _Data:
        """只对未留下外部效果的已取消或失败运行创建一个新根运行。

        锁住来源行后确认没有其他重试，复用原截止时间、输入及固定发布。
        """
        if (
            run["status"] not in {RunStatus.FAILED, RunStatus.CANCELLED}
            or run["parent_run_id"] is not None
            or not self._idle(conn, run)
        ):
            raise _conflict()
        exists = conn.execute(
            text(
                "SELECT 1 FROM task_run WHERE tenant_id=:tenant "
                "AND retry_of=:run UNION ALL SELECT 1 FROM execution_receipt e JOIN step_run s "
                "ON s.id=e.step_id WHERE s.run_id=:run AND s.tenant_id=:tenant LIMIT 1"
            ),
            {**self._scope, "run": run["id"]},
        ).first()
        if exists is not None:
            raise _conflict()
        initial = Checkpoint(
            release_id=cp.release_id,
            ir_digest=cp.ir_digest,
            input_ref=cp.input_ref,
            input_digest=cp.input_digest,
        )
        accepted = self._start(conn, run["task_id"], run["deadline"], initial, run["id"])
        if self._retry_registration is not None:
            self._retry_registration(conn, self._access, run["id"], UUID(accepted["run_id"]))
        return accepted
