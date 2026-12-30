"""M09 运行回执的受控读取端口。

只投影单智能体步骤的既有意图和结果，沿用调用方事务，不触发动作或重领。
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.contracts import Action
from industrial_ai.platform.security.pg_access import PgAccess
from industrial_ai.runtime.task_engine.leases import Effect, Lease, effect_key
from industrial_ai.runtime.task_engine.worker import WorkerRuntime, _now


@dataclass(frozen=True, slots=True)
class ReceiptView:
    """已授权读取的单步动作结果。

    仅已提交且检查点一致时包含输出引用，禁止由工具侧补写结果。
    """

    receipt_id: UUID
    status: Literal["intent", "unknown", "committed"]
    response_ref: UUID | None


def read_receipt(
    conn: Connection,
    runtime: WorkerRuntime,
    lease: Lease,
    access: PgAccess,
    *,
    run_id: UUID,
    root_run_id: UUID,
    agent_id: UUID,
    release_id: UUID,
    purpose: str,
    deadline: datetime,
    effect: Effect,
    key: str,
    review: bool,
    authorize_budget: Callable[[Connection], bool],
) -> ReceiptView:
    """在动作登记和对账的原事务内核实任务范围与 M09 唯一意图。

    按运行、步骤、回执的顺序锁定。派发必须持有实时工作权。对账可在
    租约结束后只读核验，不能把历史申请用作新的执行授权。
    """
    service = runtime._svc
    if (
        access is not service._access
        or conn.engine is not service._db
        or not conn.in_transaction()
        or type(review) is not bool
        or run_id != lease.run_id
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "动作不属于当前授权运行")
    action = Action.READ if review else Action.EXECUTE
    access.authorize(conn, service._project, action, "1")
    run = service._load(conn, run_id, write=True)
    if (
        run["root_run_id"] != root_run_id
        or run["agent_id"] != agent_id
        or run["release_id"] != release_id
        or run["purpose"] != purpose
        or deadline > run["deadline"]
        or runtime._step(conn, run)["id"] != lease.step_id
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "动作范围与任务不一致")
    snapshot = service._snapshot(conn, run)
    # 必须从原意图和真实步骤重算动作键。按自报动作键过滤会掩盖同一步的多条回执。
    rows = (
        conn.execute(
            text(
                "SELECT id,effect_status,effect_key,effect_slot,canonical_args_hash,"
                "intent_ref,external_idempotency_key,response_ref,committed_at "
                "FROM execution_receipt WHERE tenant_id=:tenant AND step_id=:step LIMIT 2 FOR SHARE"
            ),
            {"tenant": runtime._tenant, "step": lease.step_id},
        )
        .mappings()
        .all()
    )
    if len(rows) != 1:
        raise DomainError(ErrorCode.EFFECT_UNKNOWN, "缺少唯一动作意图")
    row = rows[0]
    status = row["effect_status"]
    committed = status == "committed"
    if (
        key != effect_key(runtime._tenant, root_run_id, lease.step_id, effect)
        or row["effect_key"] != key
        or row["external_idempotency_key"] != key
        or row["effect_slot"] != effect.slot
        or row["canonical_args_hash"] != effect.args_digest
        or row["intent_ref"] != str(effect.intent_ref)
        or status not in ("intent", "unknown", "committed")
        or committed != (row["committed_at"] is not None)
        or committed != (row["response_ref"] is not None)
        or (
            committed
            and (not snapshot.output_ref or str(row["response_ref"]) != str(snapshot.output_ref))
        )
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "动作意图或结果关联不一致")
    access.authorize(conn, effect.intent_ref, action, effect.args_digest)
    if not callable(authorize_budget) or authorize_budget(conn) is not True:
        raise DomainError(ErrorCode.BUDGET_PENDING, "动作缺少当前额度授权")
    if not review:
        if status != "intent":
            raise DomainError(ErrorCode.EFFECT_UNKNOWN, "已有动作只能对账")
        # 授权回调可能等待其他事务，故在返回派发许可前按数据库时钟再次检查。
        runtime._locked(conn, lease)
        if deadline <= _now(conn):
            raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "动作调用已超期")
    return ReceiptView(
        row["id"],
        cast(Literal["intent", "unknown", "committed"], status),
        snapshot.output_ref if committed else None,
    )
