"""检查点式重规划与有界异常决策。

不会改写既有委派、费用、审批或外层图。恢复与取消由 M09 持有。
"""

from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.delegation import issued
from industrial_ai.runtime.collaboration.plans import (
    Authority,
    CollaborationPlan,
    PlanRevision,
    _compile_plan,
)
from industrial_ai.runtime.collaboration.store import _SCOPE, Plans
from industrial_ai.runtime.workflow_definition.compiler import CompiledIR
from industrial_ai.runtime.workflow_definition.contracts import WorkflowRevision

type Recovery = Literal["retry", "replace", "partial", "human", "fail"]


def recovery(
    auth: Authority,
    rev: PlanRevision,
    item_id: UUID,
    now: datetime,
    cause: Literal["transient", "unavailable", "invalid", "unknown_effect", "denied", "cancelled"],
    *,
    attempts: int,
    remaining_budget: int,
    alternative: UUID | None = None,
) -> Recovery:
    """计算建议而非执行操作，执行前仍需 M09/M02 核对剩余额度。

    可替代目标必须在同一授权范围、同一结果合同内，替换仍要走后缀审批。
    """
    item = next((i for i in rev.plan.items if i.item_id == item_id), None)
    if not item or auth.fingerprint() != rev.authority_hash or cause in ("denied", "cancelled"):
        return "fail"
    if cause == "unknown_effect":
        return "human"
    if (
        type(attempts) is not int
        or attempts < 1
        or type(remaining_budget) is not int
        or not 0 <= remaining_budget <= auth.budget
    ):
        return "fail"
    if cause not in ("transient", "unavailable", "invalid"):
        return "fail"
    if now < item.deadline and remaining_budget >= item.budget:
        if cause == "transient" and attempts < 3:
            return "retry"
        if cause == "unavailable" and alternative and rev.plan.revision <= auth.max_replans:
            target = auth.candidate(alternative)
            origin = auth.candidate(item.release_id)
            if (
                alternative != item.release_id
                and auth.allows_path(target)
                and target.scope == origin.scope
                and target.schema_hash == item.schema_hash
                and target.budget >= item.budget
                and target.deadline >= item.deadline
            ):
                return "replace"
    if item.critical or any(item_id in i.depends for i in rev.plan.items):
        return "human"
    return "partial"


def recompile(
    auth: Authority,
    previous: PlanRevision,
    new: CollaborationPlan,
    settled: frozenset[UUID],
    now: datetime,
    compile_ir: Callable[[UUID, WorkflowRevision], CompiledIR],
) -> tuple[PlanRevision, frozenset[UUID]]:
    """仅在完整波次边界改写未执行后缀，返回需要作废的下游引用。

    已运行的输入不可修改；重算须新增逻辑项，并保留历史和原始预算。
    """
    old = previous.plan
    if (
        auth.fingerprint() != previous.authority_hash
        or old.plan_id != new.plan_id
        or old.goal_ref != new.goal_ref
        or new.revision != old.revision + 1
        or new.decision_ref == old.decision_ref
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "重规划边界不符")
    before = {i.item_id: i for i in old.items}
    after = {i.item_id: i for i in new.items}
    frozen: set[UUID] = set()
    prefix = []
    for wave in previous.waves:
        if not settled.intersection(wave):
            break
        prefix.append(wave)
        frozen.update(wave)
    if frozen != settled or any(before[k] != after.get(k) for k in frozen):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "不能修改已委派内容")
    # 先检查已结算项不可变，才允许保留原始执行期限。重新分层后同样必须
    # 保持原始前缀顺序，防止插入一次未获批准的额外委派。
    result = _compile_plan(new, auth, now, compile_ir, settled)
    if result.waves[: len(prefix)] != tuple(prefix):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "不能改写已完成波次")
    stale = {k for k in before if before[k] != after.get(k)}
    # 拓扑扫描一次就能找全所有依赖了已修改内容的下游。
    # 标记仅送达 M09，不删除费用或历史批准。
    for wave in previous.waves:
        stale.update(k for k in wave if stale.intersection(before[k].depends))
    if not stale and before.keys() == after.keys():
        raise DomainError(ErrorCode.VERSION_CONFLICT, "空重规划")
    return result, frozenset(stale)


class Replanner:
    """锁定当前计划，检查真实委派和 M09 安全检查点后追加新修订。

    调用端在事务内写入失效记录，禁止在事务中执行外部工作。
    """

    def __init__(
        self,
        plans: Plans,
        checkpoint: Callable[[Connection, Authority, PlanRevision], frozenset[UUID]],
        invalidate: Callable[
            [Connection, Authority, PlanRevision, PlanRevision, frozenset[UUID]], None
        ],
        compile_ir: Callable[[UUID, WorkflowRevision], CompiledIR],
    ) -> None:
        """检查点端口须拒绝未决副作用、取消中的节点和失效租约。

        返回当前 M09 已终结并可保留的委派项标识。
        """
        self.plans = plans
        self.checkpoint = checkpoint
        self.invalidate = invalidate
        self.compile_ir = compile_ir

    def append(
        self, conn: Connection, auth: Authority, previous: PlanRevision, new: CollaborationPlan
    ) -> PlanRevision:
        """对旧头做比较交换，完全重复的命令重放已登记新版本。

        调用者需在异常时回滚全部父事务。
        """
        params = self.plans.require(conn, auth, previous)
        current = conn.execute(
            text(f"""
            SELECT revision FROM collaboration_plan WHERE {_SCOPE}
             AND parent_run=:parent AND occurrence_id=:occ AND root_run=:root
             AND owner_id=:owner AND release_id=:release FOR UPDATE
        """),
            params,
        ).scalar_one_or_none()
        if current == new.revision and new.revision == previous.plan.revision + 1:
            history = conn.execute(
                text(f"""
               SELECT body,digest FROM plan_revision WHERE {_SCOPE} AND revision>=:old
               ORDER BY revision
            """),
                {**params, "old": previous.plan.revision},
            ).all()
            if len(history) == 2 and history[0].digest == previous.checksum:
                replay = PlanRevision.model_validate(history[1].body)
                if replay.plan == new:
                    self.plans.head(conn, auth, replay)
                    return replay
        self.plans.head(conn, auth, previous)
        # 已持有计划头行锁。先处理完全相同的幂等重放，再排除任何历史决定。
        # 仅比较相邻版本会允许将第一版决定复用于第三版。
        if conn.scalar(
            text(f"""
                SELECT EXISTS (
                    SELECT 1 FROM plan_revision WHERE {_SCOPE}
                    AND body->'plan'->>'decision_ref'=:decision
                )
            """),
            {**params, "decision": str(new.decision_ref)},
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "协同决定已用于历史版本")
        settled = self.checkpoint(conn, auth, previous)
        existing = issued(conn, params)
        if settled != existing.keys():
            raise DomainError(ErrorCode.VERSION_CONFLICT, "尚有未终结的委派")
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        result, stale = recompile(auth, previous, new, settled, now, self.compile_ir)
        self.plans.require(conn, auth, result)
        self.plans._append(conn, params, result)
        conn.execute(
            text(f"""
          UPDATE collaboration_plan SET revision=:next WHERE {_SCOPE} AND revision=:old
          RETURNING revision
        """),
            {**params, "next": new.revision, "old": previous.plan.revision},
        ).scalar_one()
        self.invalidate(conn, auth, previous, result, stale)
        return result
