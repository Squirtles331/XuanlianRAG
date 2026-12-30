"""固定图和动态子图的边界测试。

使用真实节点合同和编译结果，合成 M09 投影。
"""

from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import Connection
from tests.unit.test_wp031_plans import fixture

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.aggregate import Outcome
from industrial_ai.runtime.collaboration.delegation import Assignment, Delegator, grant
from industrial_ai.runtime.collaboration.node import CollaborationNode, NodePin, decide, verify_node
from industrial_ai.runtime.collaboration.plans import compile_plan
from industrial_ai.runtime.collaboration.store import Plans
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


def assigned(auth, rev, now):
    """构造符合 M09 授权范围和稳定意图摘要的独立委派。

    输入对象、子运行与子账相互独立，允许单字段反例定位不一致。
    """
    return {
        i.item_id: Assignment(
            item=i,
            child_run=uuid4(),
            authorized_scope=grant(auth, i, auth.scope, now),
            budget_ref=uuid4(),
            effect=digest(
                {
                    "authority": rev.authority_hash,
                    "plan": str(rev.plan.plan_id),
                    "item": str(i.item_id),
                }
            ),
        )
        for i in rev.plan.items
    }


@pytest.mark.parametrize("fault", ["child", "parent", "budget", "root_budget", "effect", "scope"])
def test_waiting_assignments_cannot_alias_each_other(fault):
    """等待期间也要校验子运行、子账和授权。

    禁止并发委派共享同一回执或冒用父级工作权。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    a, b = rev.waves[0]
    records = assigned(auth, rev, now)
    changes = {
        "child": {"child_run": records[a].child_run},
        "parent": {"child_run": auth.parent_run},
        "budget": {"budget_ref": records[a].budget_ref},
        "root_budget": {"budget_ref": auth.budget_ref},
        "effect": {"effect": records[a].effect},
        "scope": {"authorized_scope": auth.scope},
    }
    bindings = {a: records[a], b: records[b].model_copy(update=changes[fault])}
    with pytest.raises(DomainError) as error:
        decide(auth, rev, now, bindings, {a: "waiting", b: "waiting"})
    assert error.value.code == ErrorCode.VERSION_CONFLICT


def test_parallel_and_output():
    """未完成分支阻止后续调度，终态映射统一输出。

    任何一个子运行被取消均不再派发后续项。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    first = decide(auth, rev, now, {}, {})
    assert first.ready == rev.waves[0]
    assignments = assigned(auth, rev, now)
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


@pytest.mark.parametrize("first,last", [("failed", "cancelled"), ("cancelled", "failed")])
def test_cancellation_dominates_parallel_failure(first, last):
    """并行组同时出现失败与取消时，结果不能依赖任务编号排序。

    取消分支不允许继续授权调度和输出。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    a, b = rev.waves[0]
    assignments = {k: v for k, v in assigned(auth, rev, now).items() if k in (a, b)}
    decision = decide(auth, rev, now, assignments, {a: first, b: last})
    assert decision.action == "cancel" and not decision.ready
    with pytest.raises(DomainError):
        decision.outputs()


@pytest.mark.parametrize("kind", ["outer_release", "outer_ir", "production_budget"])
def test_pin_drift_before_dispatch(kind):
    """首次加载与派发之间，固定发布或控制图被替换就必须停止。

    同一发生号和相同的节点摘要不能代替外层发布及编译版本。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    node, pin = binding(auth)
    changed = pin.model_copy(update={kind: "c" * 64 if kind == "outer_ir" else uuid4()})
    conn = Mock(spec=Connection)
    clock = Mock()
    clock.scalar_one.return_value = now
    conn.execute.side_effect = [Mock(), [], clock]
    delegate = Mock(spec=Delegator)
    delegate.plans = Mock(spec=Plans)
    delegate.plans.head.return_value = {}
    executor = CollaborationNode(delegate, Mock(side_effect=[pin, changed]), Mock())
    with pytest.raises(DomainError) as exc:
        executor.advance(conn, auth, rev, node, {"goal": str(plan.goal_ref)})
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    delegate.assign.assert_not_called()
