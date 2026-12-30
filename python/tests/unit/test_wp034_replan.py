"""重规划前缀保护和升级条件。

使用实际 M07 编译器重新生成 IR。
"""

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
