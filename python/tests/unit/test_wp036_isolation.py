"""合成业务智能体在同一底座并发时的隔离验证。

不调用真实业务服务或模型。
"""

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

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


def isolated_input(*, debug=False):
    """生成受信的固定发布和工作权投影，附带显式工具及客户白名单。

    业务主体、输入引用与父计划保持一致，便于只改变一个边界。
    """
    now, auth, plan, compiler = fixture()
    live = auth.scope.model_copy(
        update={
            "tools": frozenset() if debug else frozenset({uuid4()}),
            "customers": frozenset({uuid4()}),
        }
    )
    auth = auth.model_copy(
        update={
            "mode": "debug" if debug else "production",
            "scope": live,
            "candidates": tuple(c.model_copy(update={"scope": live}) for c in auth.candidates),
        }
    )
    rev = compile_plan(plan, auth, now, compiler)
    item = plan.items[0]
    agent = auth.candidate(item.release_id)
    effect = digest(
        {"authority": rev.authority_hash, "plan": str(plan.plan_id), "item": str(item.item_id)}
    )
    assignment = Assignment(
        item=item,
        child_run=uuid4(),
        authorized_scope=grant(auth, item, live, now),
        budget_ref=uuid4(),
        effect=effect,
    )
    policy = AgentPolicy(
        release_id=item.release_id,
        agent_id=agent.agent_id,
        policy_ref=uuid4(),
        policy_hash="d" * 64,
        memory_profile=uuid4(),
        scope=live,
    )
    receipt = ChildReceipt(
        root_run=auth.root_run,
        parent_run=auth.parent_run,
        child_run=assignment.child_run,
        release_id=item.release_id,
        budget_ref=assignment.budget_ref,
        remaining=item.budget,
        effect=effect,
        active=True,
        debug_namespace=uuid4() if debug else None,
    )
    return auth, rev, assignment, policy, receipt, live, now


@pytest.mark.parametrize("field", ["customers", "tools"])
def test_revoked_scope_cannot_read_old_cache(field):
    """工作权仍有效但授权收窄时，禁止复用原有宽权限下的派生缓存。

    同一作用域的合法重试应获得稳定命名空间。
    """
    auth, rev, assignment, policy, receipt, live, now = isolated_input()
    args = (auth, rev, assignment, policy, receipt)
    old = isolate(*args, live, now, pinned_policy=policy.policy_hash)
    restricted = live.model_copy(update={field: frozenset()})
    current = isolate(*args, restricted, now, pinned_policy=policy.policy_hash)
    assert not getattr(current.scope, field)
    assert current.namespace != old.namespace
    assert isolate(*args, restricted, now, pinned_policy=policy.policy_hash) == current


@pytest.mark.parametrize("invalid", ["root", "parent", "negative", "boolean", "active"])
def test_corrupt_child_receipt_is_denied(invalid):
    """父级冒充子运行，以及伪造的布尔额度、负数余额或租约均拒绝。

    即使委派和子回执一起出现相同的引用错误，也须依据父运行独立核验。
    """
    auth, rev, assignment, policy, receipt, live, now = isolated_input()
    if invalid in ("root", "parent"):
        child = auth.root_run if invalid == "root" else auth.parent_run
        assignment = assignment.model_copy(update={"child_run": child})
        receipt = receipt.model_copy(update={"child_run": child})
    else:
        changes = {
            "negative": {"remaining": -1},
            "boolean": {"remaining": True},
            "active": {"active": 1},
        }
        receipt = receipt.model_copy(update=changes[invalid])
    with pytest.raises(DomainError):
        isolate(auth, rev, assignment, policy, receipt, live, now, pinned_policy=policy.policy_hash)


@pytest.mark.parametrize(
    "fault", ["policy_ref", "memory_profile", "debug_namespace", "policy_hash"]
)
def test_isolation_never_falls_back_to_default_namespace(fault):
    """空引用或非法固定摘要不得进入记忆和缓存命名空间。

    即使回执和调用者提交一致的异常值，也不能替代有效授权。
    """
    auth, rev, assignment, policy, receipt, live, now = isolated_input(
        debug=fault == "debug_namespace"
    )
    nil = UUID(int=0)
    if fault == "debug_namespace":
        receipt = receipt.model_copy(update={"debug_namespace": nil})
    else:
        policy = policy.model_copy(update={fault: "invalid" if fault == "policy_hash" else nil})
    with pytest.raises(DomainError):
        isolate(
            auth,
            rev,
            assignment,
            policy,
            receipt,
            live,
            now,
            pinned_policy=policy.policy_hash,
            debug_namespace=receipt.debug_namespace,
        )


def test_debug_does_not_inject_production_memory():
    """调试的真实子账和调试空间都必须匹配。

    即使命中同一已发布策略也不能带入生产记忆。
    """
    args = isolated_input(debug=True)
    policy, receipt = args[3:5]
    result = isolate(
        *args, pinned_policy=policy.policy_hash, debug_namespace=receipt.debug_namespace
    )
    assert result.memory_profile is None and not result.scope.tools
    with pytest.raises(DomainError):
        isolate(*args, pinned_policy=policy.policy_hash, debug_namespace=uuid4())
