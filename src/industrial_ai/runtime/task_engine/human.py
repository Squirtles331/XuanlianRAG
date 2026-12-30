"""M09 运行级人工待办和决策回执。

只处理安全检查点上的暂停与继续。正式成果审核、签核及发布仍由各自模块裁定。
待办保存一次性凭证的摘要，凭证明文只在发起时交给可信调用方一次。
"""

import hashlib
import json
import secrets
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from pydantic import Field, field_validator
from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import payload_hash_of
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.task_engine.contracts import (
    RunStatus,
    StepStatus,
    _Digest,
    _TaskData,
    _Time,
    check_step,
)
from industrial_ai.runtime.task_engine.service import TaskService, _conflict

type _Row = dict[str, Any]
_Choice = Literal["approve", "reject"]
_Version = Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
_JOIN = """ FROM human_action_request h
            JOIN task_run r ON r.tenant_id=h.tenant_id AND r.id=h.run_id
            JOIN task t ON t.tenant_id=r.tenant_id AND t.id=r.task_id
            WHERE h.tenant_id=:tenant AND t.project_id=:project """


def _denied() -> DomainError:
    """将不可见对象和权限不足归并为同一错误。

    不向未授权调用者披露待办是否存在或已被谁处理。
    """
    return DomainError(ErrorCode.ACL_DENIED, "无权处理该待办")


def _expired() -> DomainError:
    """返回不可自动重试的待办过期错误。

    重新申请需由业务流程决定，旧凭证不能续期。
    """
    return DomainError(ErrorCode.HUMAN_EXPIRED, "人工待办已过期")


def _clock(conn: Connection) -> datetime:
    """以主库当前时间判断到期。

    事务开始时间不包含等待锁所耗的时间。
    """
    return conn.execute(text("SELECT clock_timestamp()")).scalar_one()


class HumanRequest(_TaskData):
    """内部发起时固定对象、角色、允许动作和有效期。

    不允许把任意业务指令或正式签核作为运行决定提交。
    """

    subject_ref: UUID
    subject_version: _Version
    subject_digest: _Digest
    required_role: str = Field(strict=True, pattern=r"^[\w.:-]{1,64}$")
    allowed_actions: tuple[_Choice, ...] = Field(min_length=1, max_length=2)
    expires_at: _Time

    @field_validator("allowed_actions")
    @classmethod
    def unique_actions(cls, values: tuple[_Choice, ...]) -> tuple[_Choice, ...]:
        """禁止动作重复，保证显示与执行使用同一份明确的集合。

        存储和恢复时保留指定顺序，变化会使原发起摘要失效。
        """
        if len(set(values)) != len(values):
            raise ValueError("允许动作不能重复")
        return values


class HumanDecision(_TaskData):
    """客户端只提交看到的对象版本、摘要、动作和一次性凭证。

    真实主体及决定时间由 M01 和主库提供。幂等指纹只使用凭证摘要。
    """

    expected_revision: _Version
    subject_digest: _Digest
    decision: _Choice
    nonce: _Digest = Field(repr=False, exclude=True)

    def nonce_hash(self) -> str:
        """对完整的一次性随机凭证取摘要。

        明文不进入幂等记录、数据库、审计和事件。
        """
        return hashlib.sha256(self.nonce.encode("ascii")).hexdigest()

    def verify(self, item: HumanRequest, nonce_hash: str, now: datetime) -> None:
        """核对待办与用户看到的精确版本及允许动作。

        仅核对内容一致性，不能替代身份授权和数据库内的单次消费。
        """
        if not secrets.compare_digest(self.nonce_hash(), nonce_hash):
            raise _denied()
        if self.decision not in item.allowed_actions:
            raise _denied()
        if (
            self.expected_revision != item.subject_version
            or self.subject_digest != item.subject_digest
        ):
            raise _conflict()
        if now >= item.expires_at:
            raise _expired()


class HumanActions:
    """复用同一任务服务的授权、事务、状态机、事件序号和幂等回执。

    待办处理者可以不同于任务发起者，仍须通过相同项目、输入、清单及对象权限检查。
    """

    def __init__(self, service: TaskService) -> None:
        """固定已验签请求的任务服务。

        不接收调用方另行指定的租户或审批人。
        """
        self._svc = service
        self._scope = service._scope
        self._access = service._access

    def _binding(self, item: HumanRequest, row: _Row) -> str:
        """将发起内容与租户、项目、待办、运行和凭证一起固定。

        复核时不依赖当前审批人或本次请求的追踪号，防止跨运行错配。
        """
        return payload_hash_of(
            {
                **item.model_dump(mode="json"),
                "tenant_id": str(self._scope["tenant"]),
                "project_id": str(self._scope["project"]),
                "action_id": str(row["id"]),
                "run_id": str(row["run_id"]),
                "trace_id": str(row["trace_id"]),
                "nonce_hash": row["nonce_hash"],
            }
        )

    def _safe(self, conn: Connection, run: _Row) -> None:
        """仅允许没有运行中尝试、子任务或未知副作用的检查点。

        持有运行锁时重验，防止决定操作把未对账的外部动作重新排队。
        """
        if not self._svc._idle(conn, run):
            raise DomainError(ErrorCode.EFFECT_UNKNOWN, "仍有未结束动作")
        if self._svc._snapshot(conn, run).pending_children:
            raise _conflict()

    def request(self, run_id: UUID, expected_revision: int, data: HumanRequest) -> _Row:
        """内部调度者在已运行的安全检查点发起待办。

        返回的一次性凭证应通过受保护渠道交付处理者，丢失后不能从列表找回。
        重复发起因运行版本和状态改变而失败。
        """
        with self._svc._transaction("human.request", Action.ADMIN, run_id) as conn:
            item = HumanRequest.model_validate(data)
            run = self._svc._load(conn, run_id, write=True)
            if (
                run["status"] != RunStatus.RUNNING
                or type(expected_revision) is not int
                or run["row_version"] != expected_revision
            ):
                raise _conflict()
            self._safe(conn, run)
            self._access.authorize(conn, item.subject_ref, Action.READ, str(item.subject_version))
            if item.expires_at > run["deadline"]:
                raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "待办不能延长运行时限")
            if item.expires_at <= _clock(conn):
                raise _expired()
            nonce = secrets.token_hex(32)
            action_id = uuid4()
            args = {
                **self._scope,
                **item.model_dump(),
                "id": action_id,
                "run_id": run_id,
                "trace_id": self._access.trace_id,
                "subject_ref": str(item.subject_ref),
                "allowed_actions": json.dumps(item.allowed_actions),
                "nonce_hash": hashlib.sha256(nonce.encode("ascii")).hexdigest(),
            }
            conn.execute(
                text(
                    "INSERT INTO human_action_request (id,tenant_id,run_id,subject_ref,"
                    "subject_version,subject_digest,required_role,allowed_actions,nonce_hash,"
                    "expires_at,state,command_hash,trace_id) VALUES (:id,:tenant,:run_id,"
                    ":subject_ref,:subject_version,:subject_digest,:required_role,"
                    "CAST(:allowed_actions AS jsonb),:nonce_hash,:expires_at,'pending',"
                    ":command_hash,:trace_id)"
                ),
                {**args, "command_hash": self._binding(item, args)},
            )
            self._svc._move(conn, run, expected_revision, RunStatus.WAITING_HUMAN)
            self._svc._event(conn, run, action_id=action_id)
            return {"action_id": str(action_id), "run_id": str(run_id), "nonce": nonce}

    def _load(
        self, conn: Connection, action_id: UUID, *, write: bool
    ) -> tuple[_Row, _Row, HumanRequest]:
        """与任务取消保持同一锁顺序，先锁运行，再读取对应待办。

        审批人不必是任务所有者。不能借此通道跨项目、绕过对象 ACL 或读取旧空列。
        """
        args = {**self._scope, "id": action_id}
        lock = " FOR UPDATE" if write else " FOR SHARE"
        record = (
            conn.execute(
                text("SELECT r.*,t.agent_id,t.purpose" + _JOIN + "AND h.id=:id" + lock + " OF r"),
                args,
            )
            .mappings()
            .first()
        )
        if record is None:
            raise _denied()
        run = dict(record)
        record = (
            conn.execute(
                text(
                    "SELECT * FROM human_action_request WHERE tenant_id=:tenant AND id=:id "
                    "AND run_id=:run" + lock
                ),
                {**args, "run": run["id"]},
            )
            .mappings()
            .first()
        )
        if record is None or record["required_role"] not in self._access.principal.roles:
            raise _denied()
        row = dict(record)
        try:
            item = HumanRequest.model_validate({k: row[k] for k in HumanRequest.model_fields})
        except ValueError:
            raise _denied() from None
        if row["trace_id"] is None or row["command_hash"] != self._binding(item, row):
            raise _denied()
        self._access.authorize(conn, item.subject_ref, Action.APPROVE, str(item.subject_version))
        self._svc._snapshot(conn, run)
        return run, row, item

    def list_pending(self, cursor: UUID | None = None, limit: int = 20) -> _Row:
        """分页查询当前授权且尚可处理的待办。

        不因权限过滤或历史待办缺字段泄漏隐藏总数、凭证或其他审批人的信息。
        """
        with self._svc._transaction("human.list", Action.APPROVE) as conn:
            if type(limit) is not int or not 1 <= limit <= 100:
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "分页参数无效")
            items: list[_Row] = []
            while True:
                ids = (
                    conn.execute(
                        text(
                            "SELECT h.id"
                            + _JOIN
                            + "AND h.state='pending' AND r.status='waiting_human' "
                            "AND h.expires_at>clock_timestamp() AND r.deadline>clock_timestamp() "
                            "AND (CAST(:cursor AS uuid) IS NULL OR h.id>:cursor) "
                            "ORDER BY h.id LIMIT 100"
                        ),
                        {**self._scope, "cursor": cursor},
                    )
                    .scalars()
                    .all()
                )
                for action_id in ids:
                    cursor = action_id
                    try:
                        run, row, item = self._load(conn, action_id, write=False)
                    except DomainError as exc:
                        if exc.code not in {
                            ErrorCode.ACL_DENIED,
                            ErrorCode.REVOKED,
                            ErrorCode.APPROVAL_REQUIRED,
                            ErrorCode.NODE_DISABLED,
                        }:
                            raise
                        self._access.audit(
                            conn, "human.filter", action_id, allowed=False, reason=exc.code.value
                        )
                        continue
                    if (
                        row["state"] != "pending"
                        or run["status"] != RunStatus.WAITING_HUMAN
                        or min(item.expires_at, run["deadline"]) <= _clock(conn)
                    ):
                        continue
                    if len(items) == limit:
                        return {"items": items, "next_cursor": items[-1]["action_id"]}
                    items.append(
                        {
                            "action_id": str(action_id),
                            "run_id": str(run["id"]),
                            "subject_type": "runtime",
                            "state": "pending",
                            **item.model_dump(mode="json"),
                        }
                    )
                if len(ids) < 100:
                    return {"items": items, "next_cursor": None}

    def _finish(self, conn: Connection, run: _Row, action_id: UUID, decision: str) -> None:
        """用已有运行状态机完成一次确认，事件与回执共用事务。

        拒绝和到期先停止调度，再终止安全检查点处尚未执行的步骤，不声称撤回外部动作。
        """
        if decision == "approve":
            self._svc._move(conn, run, run["row_version"], RunStatus.QUEUED)
        else:
            self._svc._move(conn, run, run["row_version"], RunStatus.CANCEL_REQUESTED)
            check_step(StepStatus.READY, StepStatus.CANCELLED)
            steps = (
                conn.execute(
                    text(
                        "UPDATE step_run SET step_status='cancelled',updated_at=now() "
                        "WHERE tenant_id=:tenant AND run_id=:run AND step_status='ready' "
                        "RETURNING id"
                    ),
                    {**self._scope, "run": run["id"]},
                )
                .scalars()
                .all()
            )
            for step in steps:
                self._svc._event(conn, run, step=step, state=StepStatus.CANCELLED)
            code = ErrorCode.HUMAN_EXPIRED if decision == "expired" else ErrorCode.REVIEW_BLOCKED
            self._svc._move(conn, run, run["row_version"], RunStatus.FAILED, code)
        self._svc._event(conn, run, action_id=action_id, decision=decision)

    def _expire(self, conn: Connection, run: _Row, action_id: UUID) -> bool:
        """在数据库时间到期后以 CAS 终止等待。

        超时是系统结论，不能把观察到超时的主体写成审批人。
        """
        changed = conn.execute(
            text(
                "UPDATE human_action_request SET state='expired',updated_at=clock_timestamp() "
                "WHERE tenant_id=:tenant AND run_id=:run AND id=:id AND state='pending' "
                "AND expires_at<=clock_timestamp() RETURNING id"
            ),
            {**self._scope, "run": run["id"], "id": action_id},
        ).first()
        if changed is None:
            return False
        self._finish(conn, run, action_id, "expired")
        return True

    def expire(self, run_id: UUID) -> bool:
        """供内部调度者清理已超时且无人提交决定的运行。

        只操作当前项目本人的运行。回收无需审批权，也不接受外部提供的时间。
        """
        with self._svc._transaction("human.expire", Action.ADMIN, run_id) as conn:
            run = self._svc._load(conn, run_id, write=True)
            if run["status"] != RunStatus.WAITING_HUMAN:
                return False
            self._safe(conn, run)
            action_id = conn.execute(
                text(
                    "SELECT id FROM human_action_request WHERE tenant_id=:tenant "
                    "AND run_id=:run AND state='pending' FOR UPDATE"
                ),
                {**self._scope, "run": run_id},
            ).scalar_one_or_none()
            return action_id is not None and self._expire(conn, run, action_id)

    def decide(self, action_id: UUID, data: HumanDecision, key: str) -> _Row:
        """按精确对象版本、摘要、一次性凭证和实时授权处理运行决定。

        重发原命令只返回已提交的回执。换键重放、同键换载荷、过期或撤权均不能推进。
        """
        with self._svc._transaction("human.check", Action.APPROVE, action_id) as conn:
            data = HumanDecision.model_validate(data)
            run, row, item = self._load(conn, action_id, write=True)
            payload = {
                "action_id": str(action_id),
                "nonce_hash": data.nonce_hash(),
                **data.model_dump(),
            }

            def _apply(_token: str, _fingerprint: str) -> _Row:
                """在授权和运行锁内消费一次凭证。

                等待幂等键锁后重新核对时限，写入前以数据库时钟封闭最后的竞态窗口。
                """
                if row["state"] == "expired":
                    raise _expired()
                if row["state"] != "pending" or run["status"] != RunStatus.WAITING_HUMAN:
                    raise _conflict()
                self._safe(conn, run)
                data.verify(item, row["nonce_hash"], _clock(conn))
                decided = conn.execute(
                    text(
                        "UPDATE human_action_request SET state='decided',decision=:decision,"
                        "actor=:actor,decided_at=clock_timestamp(),updated_at=clock_timestamp() "
                        "WHERE tenant_id=:tenant AND id=:id AND run_id=:run AND state='pending' "
                        "AND subject_version=:expected_revision AND subject_digest=:subject_digest "
                        "AND nonce_hash=:nonce_hash AND expires_at>clock_timestamp() "
                        "RETURNING decided_at"
                    ),
                    {**self._scope, **payload, "id": action_id, "run": run["id"]},
                ).scalar_one_or_none()
                if decided is None:
                    raise _expired()
                self._finish(conn, run, action_id, data.decision)
                return {
                    "action_id": str(action_id),
                    "run_id": str(run["id"]),
                    "state": "decided",
                    "decision": data.decision,
                    "subject_version": item.subject_version,
                    "decided_at": decided.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                    "status": run["status"],
                }

            try:
                result = self._svc._command(conn, "human.decision", key, payload, _apply)
            except DomainError as exc:
                if exc.code != ErrorCode.HUMAN_EXPIRED:
                    raise
                # 超时要原子落账并拒绝本次决定。事务内直接抛错会把过期状态一起回滚。
                # 已过期的重复调用不再产生新的事件或伪造决策记录。
                if row["state"] == "pending" and not self._expire(conn, run, action_id):
                    raise _conflict() from None
                self._access.audit(
                    conn, "human.decision", action_id, allowed=False, reason=exc.code.value
                )
            else:
                self._access.audit(
                    conn,
                    "human.decision",
                    action_id,
                    allowed=True,
                    reason="ALLOW",
                    version=str(item.subject_version),
                )
                return result
        raise _expired()
