"""重规划前缀保护和升级条件。

使用实际 M07 编译器重新生成 IR。
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from tests.unit.test_wp031_plans import fixture

from industrial_ai.contracts.errors import DomainError
from industrial_ai.runtime.collaboration.plans import compile_plan
from industrial_ai.runtime.collaboration.replan import recompile, recovery


def change(plan, index):
    """保留输入引用，递增其已批准内容摘要。

    每一版本有独立决定引用。
    """
    items = list(plan.items)
    items[index] = items[index].model_copy(update={"input_hash": "c" * 64})
    return plan.model_copy(
        update={"items": tuple(items), "revision": plan.revision + 1, "decision_ref": uuid4()}
    )


def test_replan_suffix_and_transitive_dependencies():
    """锁住第一波后只能修改末项，未执行首项的变化影响末项。

    不得将已执行任务挪至下一轮重新收费。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    prefix = frozenset(rev.waves[0])
    nxt, stale = recompile(auth, rev, change(plan, 2), prefix, now, compiler)
    assert nxt.plan.revision == 2 and stale == {plan.items[2].item_id}
    with pytest.raises(DomainError):
        recompile(auth, rev, change(plan, 0), prefix, now, compiler)
    _, stale = recompile(auth, rev, change(plan, 0), frozenset(), now, compiler)
    assert stale == {plan.items[0].item_id, plan.items[2].item_id}


def test_settled_deadlines_do_not_block_unstarted_suffix():
    """已终结波次过了原执行截止时间，仍应允许对后续任务重新规划。

    旧波次不能再次派发，尚未终结或尚未开始的项也不得放宽期限。
    """
    now, auth, plan, compiler = fixture()
    first = tuple(
        i.model_copy(update={"deadline": now + timedelta(seconds=1)}) for i in plan.items[:2]
    )
    plan = plan.model_copy(update={"items": (*first, plan.items[2])})
    previous = compile_plan(plan, auth, now, compiler)
    settled = frozenset(previous.waves[0])
    later = now + timedelta(seconds=2)
    next_plan = change(plan, 2)
    result, stale = recompile(auth, previous, next_plan, settled, later, compiler)
    assert result.plan.items[:2] == first and stale == {plan.items[2].item_id}
    for incomplete in (frozenset(), frozenset({first[0].item_id})):
        with pytest.raises(DomainError):
            recompile(auth, previous, next_plan, incomplete, later, compiler)
    with pytest.raises(DomainError):
        recompile(auth, previous, change(plan, 0), settled, later, compiler)
    with pytest.raises(DomainError):
        recompile(auth, previous, next_plan, settled, auth.deadline, compiler)


def test_limited_recovery():
    """超限、取消和不确定副作用永不自动重试。

    同许可且合同匹配的备选只作为建议。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    args = auth, rev, plan.items[0].item_id, now
    assert recovery(*args, "cancelled", attempts=1, remaining_budget=30) == "fail"
    assert recovery(*args, "transient", attempts=1, remaining_budget=30) == "retry"
    assert recovery(*args, "transient", attempts=3, remaining_budget=30) == "human"
    assert recovery(*args, "unknown_effect", attempts=1, remaining_budget=30) == "human"
    assert (
        recovery(
            *args,
            "unavailable",
            attempts=1,
            remaining_budget=30,
            alternative=auth.candidates[1].release_id,
        )
        == "replace"
    )


@pytest.mark.parametrize("reason", ["ancestor", "recursive", "deep"])
def test_recovery_does_not_recommend_forbidden_candidate(reason):
    """备选项即使已经发布、拥有相同权限，也不能引入递归或增加调用深度。

    主计划不含该备选项，因此必须在处置失败时单独核对其完整闭包。
    """
    now, auth, plan, compiler = fixture()
    candidate = auth.candidates[0].model_copy(update={"release_id": uuid4(), "agent_id": uuid4()})
    tails = {
        "ancestor": auth.ancestry,
        "recursive": (candidate.agent_id,),
        "deep": (uuid4(), uuid4()),
    }
    candidate = candidate.model_copy(update={"child_paths": (tails[reason],)})
    auth = auth.model_copy(update={"candidates": (*auth.candidates, candidate)})
    rev = compile_plan(plan, auth, now, compiler)
    assert (
        recovery(
            auth,
            rev,
            plan.items[0].item_id,
            now,
            "unavailable",
            attempts=1,
            remaining_budget=auth.budget,
            alternative=candidate.release_id,
        )
        == "human"
    )


@pytest.mark.parametrize("attempts,budget", [(True, 30), (1.5, 30), (1, 31), (1, 10.5), (1, -1)])
def test_recovery_rejects_invalid_runtime_counters(attempts, budget):
    """运行时计数和预算必须符合原始整数合同。

    调度器的损坏投影不应生成新的重试或额度建议。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    assert (
        recovery(
            auth,
            rev,
            plan.items[0].item_id,
            now,
            "transient",
            attempts=attempts,
            remaining_budget=budget,
        )
        == "fail"
    )


def test_final_replan_cannot_reset_plan_or_cost_limit():
    """使用完两次调整额度后只可上提。

    第三版仍复用原始父预算，不得因完成第一波而重置成本。
    """
    now, auth, plan, compiler = fixture()
    first = compile_plan(plan, auth, now, compiler)
    prefix = frozenset(first.waves[0])
    second, _ = recompile(auth, first, change(plan, 2), prefix, now, compiler)
    third, _ = recompile(
        auth,
        second,
        plan.model_copy(update={"revision": 3, "decision_ref": uuid4()}),
        prefix,
        now,
        compiler,
    )
    assert (
        recovery(
            auth,
            third,
            plan.items[-1].item_id,
            now,
            "unavailable",
            attempts=1,
            remaining_budget=auth.budget,
            alternative=auth.candidates[1].release_id,
        )
        == "human"
    )
    raised = plan.items[-1].model_copy(update={"budget": 11})
    with pytest.raises(DomainError):
        recompile(
            auth,
            second,
            third.plan.model_copy(update={"items": (*plan.items[:2], raised)}),
            prefix,
            now,
            compiler,
        )
