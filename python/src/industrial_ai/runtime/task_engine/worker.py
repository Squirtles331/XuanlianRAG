"""M09 按授权范围领取首步、恢复过期租约及提交权威结果。

调度、领取、意图和结果各用独立短事务。网络调用只能在事务外经相应网关执行。
本模块不会执行模型、下载对象、自动重试未知外部动作或代替审核。
"""

import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import OutboxRelay
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.task_engine.contracts import (
    AttemptStatus,
    Checkpoint,
    RunStatus,
    StepStatus,
    check_attempt,
    check_step,
)
from industrial_ai.runtime.task_engine.effects import (
    commit_effect,
    has_intent,
    mark_unknown,
    record_intent,
)
from industrial_ai.runtime.task_engine.leases import (
    Effect,
    Lease,
    Output,
    check_fence,
    recovery_target,
    validate_lease,
)
from industrial_ai.runtime.task_engine.service import TaskService

type _Row = dict[str, Any]
type EffectAdmission = Callable[[Connection, UUID, Checkpoint, Effect], bool]


def _stale() -> DomainError:
    """旧租约不得提交，即使校验时只相差一次领取。

    不向旧进程披露新持有者标识或任何新的权限凭据。
    """
    return DomainError(ErrorCode.STALE_FENCE, "工作租约已失效")


def _now(conn: Connection) -> datetime:
    """以主库实际时钟判定租约，避免等待锁的时间被忽略。

    事务时间在开始时已固定，不能用于判断后续续租和过期。
    """
    return conn.execute(text("SELECT clock_timestamp()")).scalar_one()


class WorkerRuntime:
    """面向单智能体首步的授权工作进程入口。

    队列消息只作唤醒，调度权来自当前 PostgreSQL 记录。仅开放本地引用提交，
    涉及副作用时另需组合根提供实时预算及动作授权的准入端口。
    """

    def __init__(
        self, service: TaskService, *, admit: EffectAdmission | None = None, max_attempts: int = 3
    ) -> None:
        """绑定当前服务上下文，设置有限的纯计算重领次数。

        缺失准入端口时禁止登记外部动作，禁止将空预算等同为可用预算。
        """
        if type(max_attempts) is not int or not 1 <= max_attempts <= 100:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "尝试次数上限无效")
        self._svc = service
        self._scope = service._scope
        self._tenant = service._scope["tenant"]
        self._admit = admit
        self._max = max_attempts

    def _step(self, conn: Connection, run: _Row) -> _Row:
        """获取已授权单智能体运行的唯一执行步骤并持有行锁。

        新节点种类或多步骤流程必须由对应的计划器调度，不能误当作独立问答。
        """
        if run["run_kind"] != "agent" or run["parent_run_id"] is not None:
            raise DomainError(ErrorCode.NODE_DISABLED, "未支持的调度入口")
        row = (
            conn.execute(
                text(
                    "SELECT * FROM step_run WHERE tenant_id=:tenant AND run_id=:run "
                    "AND logical_node_id='agent' AND occurrence=1 FOR UPDATE"
                ),
                {**self._scope, "run": run["id"]},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "无法定位执行步骤")
        return dict(row)

    def _latest(self, conn: Connection, step: UUID) -> _Row | None:
        """锁定逻辑步骤的最后一次领取记录。

        尝试序号和栅栏单调递增，不因换机、退避或旧消息重投而回退。
        """
        row = (
            conn.execute(
                text(
                    "SELECT * FROM step_attempt WHERE tenant_id=:tenant "
                    "AND step_id=:step ORDER BY attempt_no DESC LIMIT 1 FOR UPDATE"
                ),
                {**self._scope, "step": step},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def _change(
        self,
        conn: Connection,
        run: _Row,
        step: _Row,
        target: StepStatus,
        attempt: UUID | None = None,
        output: UUID | None = None,
    ) -> None:
        """在同一事务更新步骤、记录其事件并保留尝试来源。

        只有有效提交可以写入输出引用，其他状态转换不会擦除已确认结果。
        """
        before = StepStatus(step["step_status"])
        check_step(before, target)
        result = conn.execute(
            text(
                "UPDATE step_run SET step_status=:status,updated_at=now(),"
                "output_ref=COALESCE(:output,output_ref) WHERE id=:id AND tenant_id=:tenant "
                "AND step_status=:before RETURNING id"
            ),
            {
                **self._scope,
                "id": step["id"],
                "output": str(output) if output else None,
                "status": target.value,
                "before": before.value,
            },
        )
        if result.first() is None:
            raise _stale()
        step["step_status"] = target.value
        self._svc._event(conn, run, step=step["id"], state=target, attempt=attempt)

    def _finish_attempt(self, conn: Connection, last: _Row, target: AttemptStatus) -> None:
        """按已锁定尝试及栅栏提交状态，成功和启动需在有效租期内。

        先前的权限校验可能等待其他事务，最后一次条件更新必须再次取主库时钟。
        """
        check_attempt(AttemptStatus(last["status"]), target)
        timely = target in {AttemptStatus.COMMITTED, AttemptStatus.RUNNING, AttemptStatus.FAILED}
        retry = target == AttemptStatus.EXPIRED
        changed = conn.execute(
            text(
                "UPDATE step_attempt SET status=:target,updated_at=now(),"
                "retry_at=CASE WHEN :retry THEN clock_timestamp() ELSE NULL END "
                "WHERE tenant_id=:tenant AND id=:attempt AND fence=:fence AND status=:before "
                "AND (NOT :timely OR lease_expires>clock_timestamp()) RETURNING id"
            ),
            {
                **self._scope,
                "target": target.value,
                "retry": retry,
                "timely": timely,
                "attempt": last["id"],
                "fence": last["fence"],
                "before": last["status"],
            },
        ).first()
        if not changed:
            raise _stale()

    def _claim(self, conn: Connection, run: _Row, owner: str, seconds: int) -> Lease | None:
        """仅领取 READY，工作权和运行状态、步骤状态、尝试记录一并提交。

        领取后即进入执行态。进程中断时可以凭真实过期记录判断是否允许重领。
        """
        if run["status"] not in {RunStatus.QUEUED, RunStatus.RUNNING}:
            return None
        step = self._step(conn, run)
        if step["step_status"] != StepStatus.READY:
            return None
        cp = self._svc._snapshot(conn, run)
        if step["input_ref"] != str(cp.input_ref) or step["input_digest"] != cp.input_digest:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "步骤输入与检查点不符")
        last = self._latest(conn, step["id"])
        if last and last["status"] != AttemptStatus.EXPIRED:
            raise _stale()
        if has_intent(conn, self._tenant, step["id"]):
            raise DomainError(ErrorCode.EFFECT_UNKNOWN, "动作有待对账")
        if run["deadline"] <= _now(conn):
            # 尚未领取的排队任务只有取消边。显式保留超时原因，防止后续扫描
            # 一直重读它，运行中已经过期的尝试由 recover 处理。
            self._change(conn, run, step, StepStatus.CANCELLED)
            target = RunStatus.CANCELLED if run["status"] == RunStatus.QUEUED else RunStatus.FAILED
            self._svc._move(conn, run, run["row_version"], target, ErrorCode.DEADLINE_EXCEEDED)
            return None
        attempt_no = last["attempt_no"] + 1 if last else 1
        fence = last["fence"] + 1 if last else 1
        if attempt_no > self._max:
            raise DomainError(ErrorCode.PLAN_LIMIT, "已达到重试上限")
        if run["status"] == RunStatus.QUEUED:
            self._svc._move(conn, run, run["row_version"], RunStatus.RUNNING)
        now = _now(conn)
        if now >= run["deadline"]:
            raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "运行已超时")
        lease = Lease(
            run_id=run["id"],
            step_id=step["id"],
            attempt_id=uuid4(),
            owner=owner,
            fence=fence,
            attempt_no=attempt_no,
            expires_at=min(now + timedelta(seconds=seconds), run["deadline"]),
        )
        self._change(conn, run, step, StepStatus.DISPATCHED, lease.attempt_id)
        claimed = (
            conn.execute(
                text(
                    "INSERT INTO step_attempt(id,tenant_id,step_id,attempt_no,"
                    "lease_owner,lease_expires,fence,status) VALUES (:attempt_id,:tenant,:step_id,"
                    ":attempt_no,:owner,:expires_at,:fence,'claimed') RETURNING *"
                ),
                {**self._scope, **lease.model_dump()},
            )
            .mappings()
            .one()
        )
        self._finish_attempt(conn, dict(claimed), AttemptStatus.RUNNING)
        self._change(conn, run, step, StepStatus.RUNNING, lease.attempt_id)
        return lease

    def claim(self, run_id: UUID, owner: str, seconds: int) -> Lease | None:
        """从主库扫描结果中领取工作，重复和已取消的任务返回空。

        只有事务提交后的返回值才代表当前工作权，不能在事务内调用任何模型。
        """
        validate_lease(owner, seconds)
        with self._svc._transaction("worker.claim", Action.EXECUTE, run_id) as conn:
            return self._claim(conn, self._svc._load(conn, run_id, write=True), owner, seconds)

    def claim_message(
        self, relay: OutboxRelay, message: _Row, owner: str, seconds: int
    ) -> Lease | None:
        """校验投递来源、版本与摘要，收件去重记录和实际领取共享事务。

        消息丢失或重复不改变运行真源。过旧通知不能领取恢复后的另一次尝试。
        """
        validate_lease(owner, seconds)
        event_id = message.get("event_id")
        digest = message.get("payload_hash")
        if (
            not isinstance(event_id, str)
            or not isinstance(digest, str)
            or message.get("target") != "Interactive"
            or not re.fullmatch(r"run:[0-9a-f-]{36}:[1-9][0-9]{0,18}", event_id)
        ):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "投递字段无效")
        _, ref, version = event_id.split(":")
        try:
            run_id = UUID(ref)
        except ValueError:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "运行标识无效") from None
        with self._svc._transaction("worker.consume", Action.EXECUTE, run_id) as conn:
            run = self._svc._load(conn, run_id, write=True)
            with Session(bind=conn, join_transaction_mode="rollback_only") as session:
                fresh = relay.consume_dedup(session, self._tenant, "Interactive", event_id, digest)
                session.commit()
            if not fresh or int(version) != run["row_version"] or run["status"] != RunStatus.QUEUED:
                return None
            return self._claim(conn, run, owner, seconds)

    def _locked(self, conn: Connection, lease: Lease) -> tuple[_Row, _Row, _Row, Checkpoint]:
        """每次准备动作、续约和提交均重新检查身份、发布、租期与栅栏。

        即使输出内容来自先前合法调用，撤权、取消或后续领取也能阻止写回。
        """
        run = self._svc._load(conn, lease.run_id, write=True)
        if run["status"] != RunStatus.RUNNING:
            raise _stale()
        step = self._step(conn, run)
        last = self._latest(conn, step["id"])
        if (
            not last
            or step["id"] != lease.step_id
            or step["step_status"] != StepStatus.RUNNING
            or last["status"] != AttemptStatus.RUNNING
            or last["attempt_no"] != lease.attempt_no
        ):
            raise _stale()
        cp = self._svc._snapshot(conn, run)
        check_fence(
            lease, last["id"], last["fence"], last["lease_owner"], last["lease_expires"], _now(conn)
        )
        return run, step, last, cp

    def is_current(self, lease: Lease) -> bool:
        """在长操作边界探测取消、过期和权限改变。

        检查期间不保留跨请求连接，依赖不可用时立即停止后续调用。
        """
        try:
            with self._svc._transaction("worker.check", Action.EXECUTE, lease.run_id) as conn:
                self._locked(conn, lease)
            return True
        except DomainError:
            return False

    def renew(self, lease: Lease, seconds: int) -> Lease:
        """延长尚未过期的租约，不能刷新运行原始截止时间。

        续约不产生新尝试，也不允许换客户端持有者。
        """
        validate_lease(lease.owner, seconds)
        with self._svc._transaction("worker.renew", Action.EXECUTE, lease.run_id) as conn:
            run, _, last, _ = self._locked(conn, lease)
            until = min(
                run["deadline"], max(last["lease_expires"], _now(conn) + timedelta(seconds=seconds))
            )
            renewed = conn.execute(
                text(
                    "UPDATE step_attempt SET lease_expires=:until,updated_at=now() "
                    "WHERE tenant_id=:tenant AND id=:attempt AND fence=:fence "
                    "AND lease_expires>clock_timestamp() RETURNING id"
                ),
                {**self._scope, "attempt": lease.attempt_id, "fence": lease.fence, "until": until},
            ).first()
            if not renewed:
                raise _stale()
            return lease.model_copy(update={"expires_at": until})

    def begin_effect(self, lease: Lease, effect: Effect) -> str:
        """在外部动作之前持久化唯一意图，返回可复用的外部幂等标识。

        调用方须经过受信预算和动作授权，再由具体网关另行检查外发权限。
        即使登记成功也不能凭本方法的返回值代替网关授权。
        """
        with self._svc._transaction("worker.intent", Action.EXECUTE, lease.run_id) as conn:
            run, step, last, cp = self._locked(conn, lease)
            effect = Effect.model_validate(effect)
            self._svc._access.authorize(conn, effect.intent_ref, Action.EXECUTE, effect.args_digest)
            if self._admit is None or self._admit(conn, run["id"], cp, effect) is not True:
                raise DomainError(ErrorCode.BUDGET_PENDING, "动作未获准入")
            key = record_intent(conn, self._tenant, run["root_run_id"], step["id"], effect)
            if last["lease_expires"] <= _now(conn):
                raise _stale()
            return key

    def complete(
        self,
        lease: Lease,
        output: Output,
        *,
        effect_key: str | None = None,
        record: Callable[[Connection, UUID, UUID, str], None] | None = None,
        partial: bool = False,
        budget_receipt_id: UUID | None = None,
    ) -> _Row:
        """以持有的尝试提交已验证的输出引用和恢复检查点。

        最后再用数据库时间校验租约。任何失败都撤销回执和终态，旧尝试不得覆盖。
        """
        with self._svc._transaction("worker.commit", Action.EXECUTE, lease.run_id) as conn:
            run, step, last, cp = self._locked(conn, lease)
            output = Output.model_validate(output)
            self._svc._access.authorize(conn, output.ref, Action.READ, output.digest)

            def check_intent(intent: Effect) -> None:
                """在写入回执前重新锁定原意图的当前授权。

                调用可能跨越权限撤销。不能重放预算准入或再次执行动作，
                也不能把已失权的候选标为成功。
                """
                self._svc._access.authorize(
                    conn, intent.intent_ref, Action.EXECUTE, intent.args_digest
                )

            commit_effect(
                conn, self._tenant, step["id"], effect_key, output, authorize=check_intent
            )
            if record is not None:
                # 领域详情与检查点共享最终栅栏。晚到、撤权或过期时二者均回滚。
                record(conn, run["id"], output.ref, output.digest)
            cp = Checkpoint.model_validate(
                {
                    **cp.model_dump(),
                    "output_ref": output.ref,
                    "output_digest": output.digest,
                    "budget_receipt_id": budget_receipt_id or cp.budget_receipt_id,
                }
            )
            conn.execute(
                text(
                    "INSERT INTO task_checkpoint(id,tenant_id,run_id,version,body,"
                    "digest,trace_id) SELECT :id,:tenant,:run,max(version)+1,CAST(:body AS jsonb),"
                    ":digest,:trace FROM task_checkpoint WHERE tenant_id=:tenant AND run_id=:run"
                ),
                {
                    **self._scope,
                    "id": uuid4(),
                    "run": run["id"],
                    "body": cp.model_dump_json(),
                    "digest": cp.digest(),
                },
            )
            self._change(conn, run, step, StepStatus.SUCCEEDED, lease.attempt_id, output.ref)
            target = RunStatus.PARTIAL_SUCCEEDED if partial else RunStatus.SUCCEEDED
            result = self._svc._move(conn, run, run["row_version"], target)
            self._finish_attempt(conn, last, AttemptStatus.COMMITTED)
            return result

    def fail(self, lease: Lease, code: ErrorCode) -> _Row:
        """确认本地失败。已登记动作但结果未持久化时必须进入对账。

        网关超时、写回失败或输出验证失败都不能推断外部动作未执行。
        """
        with self._svc._transaction("worker.fail", Action.EXECUTE, lease.run_id) as conn:
            run, step, last, _ = self._locked(conn, lease)
            if has_intent(conn, self._tenant, step["id"]):
                return self.hold_unknown(conn, run)
            self._change(conn, run, step, StepStatus.FAILED, lease.attempt_id)
            result = self._svc._move(conn, run, run["row_version"], RunStatus.FAILED, code)
            self._finish_attempt(conn, last, AttemptStatus.FAILED)
            return result

    def hold_unknown(self, conn: Connection, run: _Row) -> _Row:
        """在调用方持有运行锁时，将未决动作、尝试、步骤和运行一并转入对账。

        供超时、丢失回执、失去工作进程和执行中取消共用，禁止盲目重投。
        """
        step = self._step(conn, run)
        last = self._latest(conn, step["id"])
        if not last or last["status"] != AttemptStatus.RUNNING:
            raise _stale()
        mark_unknown(conn, self._tenant, step["id"])
        self._finish_attempt(conn, last, AttemptStatus.UNKNOWN)
        self._change(conn, run, step, StepStatus.WAITING_RECONCILIATION, last["id"])
        return self._svc._move(conn, run, run["row_version"], RunStatus.WAITING_RECONCILIATION)

    def unknown(self, lease: Lease) -> _Row:
        """执行器无法确定外部结果时显式等待对账。

        已过期的尝试没有提交权，改由扫描恢复路径核对已登记的意图。
        """
        with self._svc._transaction("worker.unknown", Action.EXECUTE, lease.run_id) as conn:
            run, _, _, _ = self._locked(conn, lease)
            return self.hold_unknown(conn, run)

    def recover(self, run_id: UUID) -> bool:
        """处理已申请取消或租约过期的首步，锁内复核真实状态。

        对账优先于取消，只有确认没有在途外部动作的任务才可重新就绪。
        任务状态仍为运行中，后续由主库扫描重新领取，不能复用原始排队消息。
        """
        with self._svc._transaction("worker.recover", Action.EXECUTE, run_id) as conn:
            run = self._svc._load(conn, run_id, write=True)
            cancel = run["status"] == RunStatus.CANCEL_REQUESTED
            if not cancel and run["status"] != RunStatus.RUNNING:
                return False
            step = self._step(conn, run)
            if step["step_status"] == StepStatus.READY and cancel:
                self._change(conn, run, step, StepStatus.CANCELLED)
                self._svc._move(conn, run, run["row_version"], RunStatus.CANCELLED)
                return True
            if step["step_status"] != StepStatus.RUNNING:
                return False
            last = self._latest(conn, step["id"])
            if not last or last["status"] != AttemptStatus.RUNNING:
                raise _stale()
            if not cancel and last["lease_expires"] > _now(conn):
                return False
            target = recovery_target(has_intent(conn, self._tenant, step["id"]), cancel)
            if target == StepStatus.WAITING_RECONCILIATION:
                self.hold_unknown(conn, run)
                return True
            if target == StepStatus.CANCELLED:
                self._finish_attempt(conn, last, AttemptStatus.CANCELLED)
                self._change(conn, run, step, target, last["id"])
                self._svc._move(conn, run, run["row_version"], RunStatus.CANCELLED)
                return True

            self._finish_attempt(conn, last, AttemptStatus.EXPIRED)
            expired = run["deadline"] <= _now(conn)
            if expired or last["attempt_no"] >= self._max:
                self._change(conn, run, step, StepStatus.FAILED, last["id"])
                reason = ErrorCode.DEADLINE_EXCEEDED if expired else ErrorCode.PLAN_LIMIT
                self._svc._move(conn, run, run["row_version"], RunStatus.FAILED, reason)
                return True
            self._svc._snapshot(conn, run)
            self._change(conn, run, step, target, last["id"])
            self._change(conn, run, step, StepStatus.READY)
            return True

    def schedule(
        self, owner: str, seconds: int, *, limit: int = 10, after: UUID | None = None
    ) -> list[Lease]:
        """从主库枚举可调度或待恢复项，每条单独加锁并在提交后交给工作进程。

        队列丢失不妨碍主库补偿。扫描只处理请求主体和项目，不能遍历其他租户。
        """
        validate_lease(owner, seconds)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "扫描大小无效")
        with self._svc._transaction("worker.scan", Action.EXECUTE) as conn:
            candidates = (
                conn.execute(
                    text("""SELECT r.id FROM task_run r
                JOIN task t ON t.tenant_id=r.tenant_id AND t.id=r.task_id
                JOIN step_run s ON s.run_id=r.id AND s.tenant_id=r.tenant_id
                WHERE r.tenant_id=:tenant AND t.project_id=:project AND t.owner=:actor
                AND r.run_kind='agent' AND r.parent_run_id IS NULL AND s.logical_node_id='agent'
                AND (CAST(:after AS uuid) IS NULL OR r.id>:after)
                AND (r.status='cancel_requested' OR
                  (r.status IN ('queued','running') AND s.step_status='ready') OR
                  (r.status='running' AND EXISTS (SELECT 1 FROM step_attempt a
                      WHERE a.step_id=s.id AND a.tenant_id=r.tenant_id
                      AND a.status='running' AND a.lease_expires<=clock_timestamp())))
                ORDER BY r.id LIMIT :limit"""),
                    {**self._scope, "after": after, "limit": limit},
                )
                .scalars()
                .all()
            )
        leases = []
        for ref in candidates:
            try:
                self.recover(ref)
                lease = self.claim(ref, owner, seconds)
                if lease:
                    leases.append(lease)
            except DomainError as exc:
                # 单个对象失效不能让已经领取的其他任务丢失。各事务已持久化原因；
                # 存储故障或凭据失效时停止扫描，已提交未返回的租约由下轮回收。
                if exc.code in {ErrorCode.DEPENDENCY_UNAVAILABLE, ErrorCode.AUTH_INVALID}:
                    raise
        return leases
