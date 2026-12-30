"""合成业务智能体在同一底座并发时的隔离验证。

不调用真实业务服务或模型。
"""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from tests.unit.test_wp031_plans import fixture

from industrial_ai.contracts.errors import DomainError
from industrial_ai.runtime.collaboration.delegation import Assignment, grant
from industrial_ai.runtime.collaboration.isolation import (
    AgentPolicy,
    ChildReceipt,
    Route,
    isolate,
    select,
)
from industrial_ai.runtime.collaboration.plans import compile_plan
from industrial_ai.runtime.workflow_definition.contracts import digest


def test_select_all_routes():
    """自动选择只看已授权的同用途版本。

    指定入口不得将协同节点伪装成普通工作流。
    """
    _, auth, plan, _ = fixture()
    a, b = (c.release_id for c in auth.candidates)
    wf, hybrid = uuid4(), uuid4()
    args = {"scope": auth.scope, "purpose": auth.scope.purpose}
    entries = (
        Route(release_id=a, kind="agent", auto_priority=2, **args),
        Route(release_id=b, kind="agent", auto_priority=1, **args),
        Route(release_id=wf, kind="workflow", **args),
        Route(release_id=hybrid, kind="workflow", profile_id=auth.profile_id, **args),
    )
    goal = plan.goal_ref
    assert select(entries, "single", auth.scope, goal, target=a) == a
    assert select(entries, "fixed", auth.scope, goal, target=wf) == wf
    assert select(entries, "automatic", auth.scope, goal) == b
    assert (
        select(entries, "hybrid", auth.scope, goal, target=hybrid, profile=auth.profile_id)
        == hybrid
    )
    with pytest.raises(DomainError):
        select(entries, "fixed", auth.scope, goal, target=hybrid)
    with pytest.raises(DomainError):
        select(entries, "automatic", auth.scope.model_copy(update={"tenant_id": uuid4()}), goal)
    with pytest.raises(DomainError):
        select(
            (entries[0].model_copy(update={"auto_priority": 1}), entries[1]),
            "automatic",
            auth.scope,
            goal,
        )


def test_parallel_isolation_and_revoke():
    """同一 Master 的两个子任务并发，策略、费用和对象互不串用。

    替换租约、取消、跨账和撤权均不能恢复执行。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    calls = []
    for item in plan.items[:2]:
        agent = auth.candidate(item.release_id)
        effect = digest(
            {"authority": rev.authority_hash, "plan": str(plan.plan_id), "item": str(item.item_id)}
        )
        assignment = Assignment(
            item=item,
            child_run=uuid4(),
            effect=effect,
            budget_ref=uuid4(),
            authorized_scope=grant(auth, item, auth.scope, now),
        )
        policy = AgentPolicy(
            release_id=agent.release_id,
            agent_id=agent.agent_id,
            policy_ref=uuid4(),
            scope=agent.scope,
            policy_hash="a" * 64,
            memory_profile=uuid4(),
        )
        receipt = ChildReceipt(
            root_run=auth.root_run,
            parent_run=auth.parent_run,
            child_run=assignment.child_run,
            release_id=agent.release_id,
            budget_ref=assignment.budget_ref,
            remaining=item.budget,
            effect=effect,
            active=True,
        )
        calls.append((assignment, policy, receipt))

    def run(args):
        """执行一次实时隔离解析。

        每个任务独立提供其当前投影。
        """
        return isolate(auth, rev, *args, auth.scope, now, pinned_policy="a" * 64)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(run, calls)
    for key in ("agent_id", "child_run", "memory_profile", "policy_ref", "budget_ref", "namespace"):
        assert getattr(first, key) != getattr(second, key)
    assert first.scope.objects.isdisjoint(second.scope.objects)
    assignment, policy, receipt = calls[0]
    for update in (
        {"active": False},
        {"parent_run": uuid4()},
        {"remaining": 11},
        {"budget_ref": second.budget_ref},
    ):
        with pytest.raises(DomainError):
            run((assignment, policy, receipt.model_copy(update=update)))
    with pytest.raises(DomainError):
        run((assignment, calls[1][1], receipt))
    with pytest.raises(DomainError):
        isolate(
            auth,
            rev,
            *calls[0],
            auth.scope.model_copy(update={"objects": frozenset()}),
            now,
            pinned_policy="a" * 64,
        )
