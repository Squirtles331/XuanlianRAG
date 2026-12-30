"""固定图和动态子图的边界测试。

使用真实节点合同和编译结果，合成 M09 投影。
"""

from uuid import uuid4

import pytest
from tests.unit.test_wp031_plans import fixture

from industrial_ai.contracts.errors import DomainError
from industrial_ai.runtime.collaboration.aggregate import Outcome
from industrial_ai.runtime.collaboration.delegation import Assignment
from industrial_ai.runtime.collaboration.node import NodePin, decide, verify_node
from industrial_ai.runtime.collaboration.plans import compile_plan
from industrial_ai.runtime.workflow_definition.contracts import Node, digest


def binding(auth):
    """绑定同一发布的节点摘要和发生号。

    调试模式使用另一套专用预算。
    """
    node = Node(
        node_id="team",
        type_key="collaboration",
        type_version="1",
        config={"plan_profile_ref": str(auth.profile_id)},
        budget_ref=auth.budget_ref,
    )
    pin = NodePin(
        occurrence_id=auth.occurrence_id,
        outer_release=uuid4(),
        outer_ir="a" * 64,
        node_digest=digest(node.model_dump(mode="json")),
        authority_hash=auth.fingerprint(),
        production_budget=auth.budget_ref,
    )
    return node, pin


def test_parallel_and_output():
    """未完成分支阻止后续调度，终态映射统一输出。

    任何一个子运行被取消均不再派发后续项。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    first = decide(auth, rev, now, {}, {})
    assert first.ready == rev.waves[0]
    assignments = {
        i.item_id: Assignment(
            item=i,
            child_run=uuid4(),
            authorized_scope=auth.scope,
            budget_ref=uuid4(),
            effect="e" * 64,
        )
        for i in plan.items
    }
    results = {
        k: Outcome(
            item_id=k, child_run=a.child_run, schema_hash=a.item.schema_hash, result_ref=uuid4()
        )
        for k, a in assignments.items()
    }
    final = decide(auth, rev, now, assignments, results)
    assert final.action == "complete" and "result" in final.outputs()
    waiting = {k: assignments[k] for k in first.ready}
    partial = {k: "waiting" for k in first.ready}
    assert decide(auth, rev, now, waiting, partial).action == "wait"
    partial[first.ready[0]] = "cancelled"
    assert decide(auth, rev, now, waiting, partial).action == "cancel"
    with pytest.raises(DomainError):
        decide(auth, rev, now, assignments, {**results, first.ready[0]: results[first.ready[1]]})


def test_pin_debug_rejects_reusing_live_budget():
    """调试与生产的预算、发生号和输入不能串用。

    成功路径也需要完整授权摘要。
    """
    now, auth, plan, compiler = fixture()
    debug = auth.model_copy(update={"mode": "debug"})
    rev = compile_plan(plan, debug, now, compiler)
    node, pin = binding(debug)
    inputs = {"goal": str(plan.goal_ref)}
    with pytest.raises(DomainError):
        verify_node(debug, rev, node, inputs, pin)
    safe = pin.model_copy(update={"production_budget": uuid4(), "debug_namespace": uuid4()})
    verify_node(debug, rev, node, inputs, safe)
    for update in ({"node_digest": "0" * 64}, {"occurrence_id": uuid4()}):
        with pytest.raises(DomainError):
            verify_node(debug, rev, node, inputs, safe.model_copy(update=update))
