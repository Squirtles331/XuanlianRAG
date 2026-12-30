"""M10 有界计划和 M07 实际编译覆盖。

目录处理器仅作为测试注册声明，编译过程不得运行任何处理器。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError
from industrial_ai.runtime.collaboration.plans import (
    Authority,
    Candidate,
    CollaborationPlan,
    Item,
    Scope,
    compile_plan,
    stages,
)
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog, Registration
from industrial_ai.runtime.workflow_definition.compiler import Compiler, Permission
from industrial_ai.runtime.workflow_definition.contracts import digest


def fixture():
    """构造两个互不相同的合成业务智能体。

    三项任务的末项依赖前两项。
    """
    now = datetime.now(UTC)
    end = now + timedelta(minutes=5)
    refs = tuple(uuid4() for _ in range(3))
    scope = Scope(
        tenant_id=uuid4(),
        project_id=uuid4(),
        principal_id=uuid4(),
        purpose="qa",
        objects=frozenset(refs),
    )
    candidates = tuple(
        Candidate(
            release_id=uuid4(),
            agent_id=uuid4(),
            schema_hash="a" * 64,
            budget=20,
            scope=scope,
            deadline=end,
        )
        for _ in range(2)
    )
    auth = Authority(
        root_run=uuid4(),
        parent_run=uuid4(),
        occurrence_id=uuid4(),
        trace_id=uuid4(),
        master_release=uuid4(),
        profile_id=uuid4(),
        scope=scope,
        ancestry=(uuid4(),),
        candidates=candidates,
        budget_ref=uuid4(),
        budget=30,
        deadline=end,
    )
    items = tuple(
        Item(
            item_id=uuid4(),
            release_id=candidates[i % 2].release_id,
            input_ref=refs[i],
            input_hash="b" * 64,
            schema_hash="a" * 64,
            budget=10,
            deadline=end,
        )
        for i in range(3)
    )
    last = items[2].model_copy(update={"depends": tuple(i.item_id for i in items[:2])})
    plan = CollaborationPlan(
        plan_id=uuid4(),
        revision=1,
        goal_ref=refs[0],
        decision_ref=uuid4(),
        items=(*items[:2], last),
    )
    catalog = NodeCatalog(
        Registration(t.key, t.version, t.executor_key, t.executor_version, lambda x: x)
        for t in NodeCatalog().types()
        if t.key in {"agent", "parallel", "merge"}
    )
    compiler = Compiler(
        catalog,
        resolve=lambda w, n: Permission(
            node_digest=digest(n.model_dump(mode="json")),
            approval_digest="d" * 64,
            inputs={"task": "string"},
            outputs={"result": "object"},
            child_paths=(
                (
                    auth.candidate(
                        next(
                            c.release_id
                            for c in candidates
                            if str(c.release_id) == n.config["agent_release_ref"]
                        )
                    ).agent_id,
                ),
            ),
        ),
    )
    return now, auth, plan, compiler.compile


def test_compilation_is_bounded_and_ordered():
    """固定授权使子图摘要可复算。

    收紧并发额度只增加屏障，不放宽预算。
    """
    now, auth, plan, compile_ir = fixture()
    first = compile_plan(plan, auth, now, compile_ir)
    assert first == compile_plan(plan, auth, now, compile_ir)
    assert [len(w) for w in first.waves] == [2, 1]
    assert len(stages(plan, auth.model_copy(update={"max_parallel": 1}), now)) == 3


def test_recursion_unknown_agent_cycle_and_instruction_are_blocked():
    """使用同一组真实编译输入分别触发授权与拓扑拒绝。

    未登记的自由指令不进入计划。
    """
    now, auth, plan, _ = fixture()
    for update in ({"budget": 29}, {"ancestry": (auth.candidates[0].agent_id,)}):
        with pytest.raises(DomainError):
            stages(plan, auth.model_copy(update=update), now)
    for update in ({"depends": (plan.items[-1].item_id,)}, {"release_id": uuid4()}):
        first = plan.items[0].model_copy(update=update)
        with pytest.raises(DomainError):
            stages(plan.model_copy(update={"items": (first, *plan.items[1:])}), auth, now)
    with pytest.raises(ValidationError):
        CollaborationPlan.model_validate({**plan.model_dump(), "command": "unknown"})
