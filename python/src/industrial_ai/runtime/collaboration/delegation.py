"""子运行只通过 M09 创建。

与 M02 一起在外部同一短事务内登记额度、子运行和不可变委派，不提交外部 I/O。
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.plans import Authority, Hash, Item, PlanRevision, Scope
from industrial_ai.runtime.collaboration.store import _SCOPE, Plans
from industrial_ai.runtime.workflow_definition.contracts import Contract, digest


class Assignment(Contract):
    """冻结本次子运行输入、结果合同、范围与子预算引用。

    不在此处记录状态，状态由 M09 按 child_run 查询。
    """

    item: Item
    child_run: UUID
    authorized_scope: Scope
    budget_ref: UUID
    effect: Hash


def assignment_effect(rev: PlanRevision, item_id: UUID) -> str:
    """按计划内逻辑项固定委派摘要。

    已结算前缀在重规划后仍用原始绑定，版本号和运行尝试不参与摘要。
    """
    return digest(
        {"authority": rev.authority_hash, "plan": str(rev.plan.plan_id), "item": str(item_id)}
    )


def intersect(parent: Scope, *others: Scope) -> Scope:
    """在固定身份和用途下逐项收紧授权集合。

    空集合始终表示无授权，不能跨主体迁移额度。
    """
    current = parent
    for other in others:
        if any(
            getattr(current, k) != getattr(other, k)
            for k in ("tenant_id", "project_id", "principal_id", "purpose")
        ):
            raise DomainError(ErrorCode.DELEGATION_DENIED, "委派主体或用途不符")
        current = current.model_copy(
            update={
                k: getattr(current, k) & getattr(other, k)
                for k in ("objects", "tools", "customers")
            }
        )
    return current


def grant(auth: Authority, item: Item, live: Scope, now: datetime) -> Scope:
    """将父级、受托方和当前实时授权同时取交。

    只委派显式输入，未作为输入的其他业务对象默认不可见。
    """
    # 编译后到实际委派前可能切换授权快照。重验嵌套合同及完整调用闭包，
    # 不能让复制更新的负数、布尔预算或递归候选进入 M02 预留。
    try:
        auth = Authority.model_validate(auth)
        item = Item.model_validate(item)
        live = Scope.model_validate(live)
    except ValidationError:
        raise DomainError(ErrorCode.DELEGATION_DENIED, "委派授权或预算合同无效") from None
    agent = auth.candidate(item.release_id)
    if not auth.allows_path(agent):
        raise DomainError(ErrorCode.DELEGATION_DENIED, "委派调用链越界")
    if not now < item.deadline <= min(agent.deadline, auth.deadline):
        raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "委派已经失效")
    result = intersect(auth.scope, agent.scope, live)
    if item.input_ref not in result.objects or item.schema_hash != agent.schema_hash:
        raise DomainError(ErrorCode.DELEGATION_DENIED, "输入或合同不可用")
    if item.budget > min(agent.budget, auth.budget):
        raise DomainError(ErrorCode.PLAN_LIMIT, "子预算超出许可")
    return result.model_copy(update={"objects": frozenset({item.input_ref})})


def lock_head(plans: Plans, conn: Connection, auth: Authority, rev: PlanRevision) -> dict[str, Any]:
    """在共享读之前锁计划，统一安排委派与重规划锁顺序。

    锁等待结束后再核对 M09 授权，避免使用过期计划。
    """
    params = plans.require(conn, auth, rev)
    conn.execute(
        text(f"SELECT plan_id FROM collaboration_plan WHERE {_SCOPE} FOR UPDATE"), params
    ).one_or_none()
    return plans.head(conn, auth, rev)


def issued(conn: Connection, params: dict[str, Any]) -> dict[UUID, Assignment]:
    """读取当前节点历版的子运行绑定，合计已授权开销。

    计划最多十二个逻辑委派，重规划也不能重置限额。
    """
    rows = conn.execute(
        text(f"""
            SELECT body,item_id,child_run,effect,release_id,budget_ref,budget
              FROM assignment WHERE {_SCOPE}
        """),
        params,
    )
    result: dict[UUID, Assignment] = {}
    for row in rows:
        # 唯一约束作用于关系列。JSON 快照不能重定向子运行、替换发布，
        # 也不能通过降低历史额度或冒用同一计划项覆盖已结算的费用。
        try:
            binding = Assignment.model_validate(row.body)
        except ValidationError:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "委派快照损坏") from None
        if (
            binding.item.item_id != row.item_id
            or binding.item.release_id != row.release_id
            or binding.child_run != row.child_run
            or binding.effect != row.effect
            or binding.budget_ref != row.budget_ref
            or binding.item.budget != row.budget
            or row.item_id in result
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "委派快照与登记字段不一致")
        result[row.item_id] = binding
    return result


class Delegator:
    """受信端口在同一连接内检查租约、就绪条件、撤权与取消。

    reserve 走 M02 预留，child 走 M09 幂等创建并写出站事件。
    """

    def __init__(
        self,
        plans: Plans,
        live: Callable[[Connection, Authority, PlanRevision, Item], Scope],
        reserve: Callable[[Connection, Authority, Item, str], UUID],
        child: Callable[[Connection, Authority, PlanRevision, Item, Scope, UUID, str], UUID],
    ) -> None:
        """仅允许装配事务端口，禁止直接启动线程或队列任务。

        live 必须核对当前波次及已提交的依赖结果。
        """
        self.plans = plans
        self.live = live
        self.reserve = reserve
        self.child = child

    def assign(
        self, conn: Connection, auth: Authority, rev: PlanRevision, item_id: UUID
    ) -> Assignment:
        """按计划与逻辑步骤保证稳定副作用键，拒绝已撤权的重复请求。

        调用者必须在异常时回滚整个父事务。
        """
        params = lock_head(self.plans, conn, auth, rev)
        item = next((i for i in rev.plan.items if i.item_id == item_id), None)
        if item is None:
            raise DomainError(ErrorCode.DELEGATION_DENIED, "协同项未授权")
        current = self.live(conn, auth, rev, item)
        scope = grant(
            auth, item, current, conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        )
        effect = assignment_effect(rev, item_id)
        prior = issued(conn, params)
        if existing := prior.get(item_id):
            if (
                existing.effect != effect
                or existing.item != item
                or existing.authorized_scope != scope
            ):
                raise DomainError(ErrorCode.DELEGATION_DENIED, "已委派授权发生变化")
            return existing
        if (
            len(prior) >= auth.max_children
            or sum(x.item.budget for x in prior.values()) + item.budget > auth.budget
        ):
            raise DomainError(ErrorCode.PLAN_LIMIT, "历史委派已用尽额度")
        # 先锁住计划头再预留。预留和创建均使用同一命令摘要。
        # 事务失败时不能留下已排队子运行，更不能在此发起实际调用。
        budget_ref = self.reserve(conn, auth, item, effect)
        if (
            not isinstance(budget_ref, UUID)
            or not budget_ref.int
            or budget_ref == auth.budget_ref
            or any(a.budget_ref == budget_ref for a in prior.values())
        ):
            raise DomainError(ErrorCode.DELEGATION_DENIED, "子预算引用不独立")
        child = self.child(conn, auth, rev, item, scope, budget_ref, effect)
        if (
            not isinstance(child, UUID)
            or not child.int
            or child in (auth.root_run, auth.parent_run)
            or any(a.child_run == child for a in prior.values())
        ):
            raise DomainError(ErrorCode.DELEGATION_DENIED, "子运行引用不独立")
        # 额度预留和 M09 创建可能等待行锁。登记前重新检查父租约和实际权限，
        # 否则新策略或已经过期的期限仍能随同子运行提交。
        self.plans.require(conn, auth, rev)
        latest = self.live(conn, auth, rev, item)
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        if grant(auth, item, latest, now) != scope:
            raise DomainError(ErrorCode.DELEGATION_DENIED, "委派期间授权发生变化")
        a = Assignment(
            item=item, child_run=child, authorized_scope=scope, budget_ref=budget_ref, effect=effect
        )
        conn.execute(
            text("""
          INSERT INTO assignment(tenant_id,project_id,plan_id,revision,item_id,child_run,effect,
            release_id,budget_ref,budget,body,trace_id)
          VALUES (:tenant,:project,:plan,:rev,:item,:child,:effect,
                  :agent,:ref,:amount,CAST(:body AS jsonb),:trace)
        """),
            {
                **params,
                "rev": rev.plan.revision,
                "item": item_id,
                "child": child,
                "effect": effect,
                "agent": item.release_id,
                "ref": budget_ref,
                "amount": item.budget,
                "body": a.model_dump_json(),
            },
        )
        return a
