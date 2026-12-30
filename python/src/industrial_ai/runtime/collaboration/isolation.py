"""多种入口共用受信发布目录，按委派隔离私有策略和消费上下文。

这些对象均由发布、授权和运行端口现场解析。禁止让用户自行上传策略或运行证明。
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.delegation import (
    Assignment,
    assignment_effect,
    grant,
    intersect,
)
from industrial_ai.runtime.collaboration.plans import (
    Amount,
    Authority,
    Hash,
    PlanRevision,
    Purpose,
    Scope,
)
from industrial_ai.runtime.workflow_definition.contracts import Contract, digest


class Route(Contract):
    """业务方按发布白名单开放的入口。

    固定工作流有独立发布，混合入口还须核准 N04 画像。
    """

    release_id: UUID
    kind: Literal["agent", "workflow"]
    purpose: Purpose
    scope: Scope
    profile_id: UUID | None = None
    auto_priority: int | None = Field(default=None, strict=True, ge=0, le=1000)


def select(
    entries: tuple[Route, ...],
    mode: Literal["single", "fixed", "automatic", "hybrid"],
    live: Scope,
    goal_ref: UUID,
    *,
    target: UUID | None = None,
    profile: UUID | None = None,
) -> UUID:
    """自动入口只在有明确优先级、可见且匹配业务用途的智能体中选择。

    同一优先级拒绝猜测。调用方还要在 M09 中绑定所选发布并于使用时复核。
    """
    if (
        len(entries) > 64
        or len({r.release_id for r in entries}) != len(entries)
        or (mode == "automatic") != (target is None)
        or (mode == "hybrid") != (profile is not None)
        or mode not in ("single", "fixed", "automatic", "hybrid")
    ):
        raise DomainError(ErrorCode.DELEGATION_DENIED, "入口配置无效")
    kind = "agent" if mode in ("single", "automatic") else "workflow"
    candidates: list[tuple[int, UUID]] = []
    for entry in entries:
        if (
            entry.purpose != live.purpose
            or entry.kind != kind
            or entry.profile_id != profile
            or (target is not None and entry.release_id != target)
        ):
            continue
        if mode == "automatic" and entry.auto_priority is None:
            continue
        try:
            allowed = intersect(live, entry.scope)
        except DomainError:
            continue
        if goal_ref in allowed.objects:
            candidates.append((entry.auto_priority or 0, entry.release_id))
    candidates.sort()
    if not candidates or (len(candidates) > 1 and candidates[0][0] == candidates[1][0]):
        raise DomainError(ErrorCode.DELEGATION_DENIED, "无唯一可访问入口")
    return candidates[0][1]


class AgentPolicy(Contract):
    """M05 从固定发布解析的私有设置引用。

    不包含提示正文或记忆内容。配置本身也按主体和用途授权。
    """

    release_id: UUID
    agent_id: UUID
    policy_ref: UUID
    policy_hash: Hash
    memory_profile: UUID | None
    scope: Scope


class ChildReceipt(Contract):
    """M09 和 M02 同一检查点投影。

    已取消或迟到工作权不得进入执行，预算必须归属于指定子运行。
    """

    root_run: UUID
    parent_run: UUID
    child_run: UUID
    release_id: UUID
    budget_ref: UUID
    remaining: Amount
    effect: Hash
    active: bool = Field(strict=True)
    debug_namespace: UUID | None = None


class AgentContext(Contract):
    """仅含当前子智能体授权内容的入口参数。

    namespace 可用于隔离本次工作缓存，不能作为授权凭证。
    """

    namespace: Hash
    agent_id: UUID
    child_run: UUID
    policy_ref: UUID
    memory_profile: UUID | None
    budget_ref: UUID
    remaining: Amount
    scope: Scope


def isolate(
    auth: Authority,
    rev: PlanRevision,
    assignment: Assignment,
    policy: AgentPolicy,
    receipt: ChildReceipt,
    live: Scope,
    now: datetime,
    *,
    pinned_policy: Hash,
    debug_namespace: UUID | None = None,
) -> AgentContext:
    """按委派、父子关系、运行租约和当前授权重新组装独立输入。

    策略及其摘要须来自受信发布解析器，不按最新版本自动替换。
    """
    # 复制更新可绕过严格布尔值和整数约束。工作权损坏时直接拒绝，
    # 不将底层校验异常中的业务投影交给上游日志。
    try:
        receipt = ChildReceipt.model_validate(receipt)
        assignment = Assignment.model_validate(assignment)
        policy = AgentPolicy.model_validate(policy)
    except ValidationError:
        raise DomainError(ErrorCode.DELEGATION_DENIED, "委派或子运行回执无效") from None
    item = assignment.item
    candidate = auth.candidate(item.release_id)
    expected = assignment_effect(rev, item.item_id)
    if (
        rev.authority_hash != auth.fingerprint()
        or item not in rev.plan.items
        or policy.release_id != item.release_id
        or policy.agent_id != candidate.agent_id
        or policy.policy_hash != pinned_policy
        or not policy.policy_ref.int
        or (policy.memory_profile is not None and not policy.memory_profile.int)
        or (debug_namespace is not None and not debug_namespace.int)
        or assignment.effect != expected
        or receipt.root_run != auth.root_run
        or receipt.parent_run != auth.parent_run
        or receipt.child_run != assignment.child_run
        or not receipt.child_run.int
        or receipt.child_run in (auth.root_run, auth.parent_run)
        or receipt.release_id != item.release_id
        or not receipt.active
        or receipt.effect != expected
        or receipt.budget_ref != assignment.budget_ref
        or not receipt.budget_ref.int
        or receipt.budget_ref == auth.budget_ref
        or receipt.remaining > item.budget
        or (auth.mode == "debug") != (debug_namespace is not None)
        or debug_namespace != receipt.debug_namespace
    ):
        raise DomainError(ErrorCode.DELEGATION_DENIED, "策略、运行或子账不匹配")
    scope = grant(auth, item, intersect(assignment.authorized_scope, policy.scope, live), now)
    debug = auth.mode == "debug"
    if debug and scope.tools:
        raise DomainError(ErrorCode.DELEGATION_DENIED, "调试不能委派业务工具")
    # 同一项目的两个智能体不会共用上下文，即使使用相同模型和输入。
    # 调试不注入生产记忆，缓存只保存受权引用且重新消费前仍需核准。
    # 原始委派摘要不随工具或客户权限收窄而变化。将当前授权和私有设置
    # 绑定到缓存键，防止撤权后从相同工作权读取旧授权下生成的内容。
    current_scope = scope.model_dump(mode="json")
    for key in ("objects", "tools", "customers"):
        current_scope[key].sort()
    namespace = digest(
        {
            "effect": expected,
            "child": str(receipt.child_run),
            "release": str(policy.release_id),
            "policy": pinned_policy,
            "policy_ref": str(policy.policy_ref),
            "memory": None
            if debug or policy.memory_profile is None
            else str(policy.memory_profile),
            "scope": current_scope,
            "budget": str(receipt.budget_ref),
            "debug": str(debug_namespace),
        }
    )
    return AgentContext(
        namespace=namespace,
        agent_id=policy.agent_id,
        child_run=receipt.child_run,
        policy_ref=policy.policy_ref,
        memory_profile=None if debug else policy.memory_profile,
        budget_ref=receipt.budget_ref,
        remaining=receipt.remaining,
        scope=scope,
    )
