"""M10 有界计划和 M07 实际编译覆盖。

目录处理器仅作为测试注册声明，编译过程不得运行任何处理器。
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError
from industrial_ai.runtime.collaboration.plans import (
    Authority,
    Candidate,
    CollaborationPlan,
    Item,
    PlanRevision,
    Scope,
    compile_plan,
    stages,
)
from industrial_ai.runtime.collaboration.store import Plans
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


def test_wake_from_persisted_plan_rebuilds_authorized_revision():
    """重启后可以只持有父检查点摘要，重新加载原计划及对应波次。

    计划已被替换或委派权限收回时，不能按节点名称重新选择其他修订。
    """
    now, auth, plan, compile_ir = fixture()
    rev = compile_plan(plan, auth, now, compile_ir)
    row = SimpleNamespace(
        plan_id=plan.plan_id,
        revision=plan.revision,
        ir_hash=rev.ir_hash,
        digest=rev.checksum,
        body=rev.model_dump(mode="json"),
    )
    conn = Mock()
    conn.in_transaction.return_value = True
    conn.execute.return_value.one_or_none.return_value = row
    allowed = Mock(return_value=True)
    store = Plans(allowed)
    assert store.restore(conn, auth, rev.checksum) == rev
    allowed.assert_called_once_with(conn, auth, rev)
    with pytest.raises(DomainError):
        store.restore(conn, auth, "0" * 64)
    allowed.return_value = False
    with pytest.raises(DomainError):
        store.restore(conn, auth, rev.checksum)
    allowed.return_value = True
    row.ir_hash = "f" * 64
    with pytest.raises(DomainError):
        store.restore(conn, auth, rev.checksum)


def test_compilation_is_bounded_and_ordered():
    """固定授权使子图摘要可复算。

    收紧并发额度只增加屏障，不放宽预算。
    """
    now, auth, plan, compile_ir = fixture()
    first = compile_plan(plan, auth, now, compile_ir)
    assert first == compile_plan(plan, auth, now, compile_ir)
    assert [len(w) for w in first.waves] == [2, 1]
    assert len(stages(plan, auth.model_copy(update={"max_parallel": 1}), now)) == 3


@pytest.mark.parametrize("corruption", ["input", "output", "approval"])
def test_compiler_must_return_exact_authorized_subgraph(corruption):
    """核对交给编译端之前的计划，防止原地修改或沿用旧摘要。

    即使改动后的目标本身在白名单内，也不能替换计划指定的受托人。
    """
    now, auth, plan, compiler = fixture()

    def compile_changed(identifier, graph):
        """只改动委派目标或清除审批，保留其他真实编译结果。

        始终使用 M07 编译器，不执行图中的业务节点。
        """
        name = "i" + plan.items[0].item_id.hex
        if corruption == "input":
            target = next(n for n in graph.nodes if n.node_id == name)
            target.config["agent_release_ref"] = str(auth.candidates[1].release_id)
        ir = compiler(identifier, graph)
        if corruption == "output":
            target = next(n for n in ir.graph.nodes if n.node_id == name)
            target.config["agent_release_ref"] = str(auth.candidates[1].release_id)
        if corruption == "approval":
            ir.permission_digests.pop(name)
        return ir

    with pytest.raises(DomainError):
        compile_plan(plan, auth, now, compile_changed)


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


@pytest.mark.parametrize("mistake", ["missing", "duplicate", "unknown", "early", "same", "empty"])
def test_untrusted_wave_cannot_omit_or_reorder_dependencies(mistake):
    """受信外部存储回读仍须校验波次与完整计划一一对应。

    跳过子任务、重复分派和将子项调到其依赖之前都会破坏调度顺序。
    """
    now, auth, plan, compile_ir = fixture()
    revision = compile_plan(plan, auth, now, compile_ir)
    first, last = revision.waves
    malformed = {
        "missing": (first,),
        "duplicate": (first, last, last),
        "unknown": (first, (uuid4(),)),
        "early": (last, first),
        "same": (first + last,),
        "empty": (first, (), last),
    }
    with pytest.raises(ValidationError):
        PlanRevision.model_validate(revision.model_dump() | {"waves": malformed[mistake]})


@pytest.mark.parametrize("change", [{"max_parallel": 5}, {"max_replans": 3}, {"max_depth": 4}])
def test_nested_copy_cannot_relax_plan_hard_limits(change):
    """直接调用分层函数也须遵守父授权硬上限。

    Pydantic 的复制更新允许绕过建模校验，入口须防止越界配置被使用。
    """
    now, auth, plan, _ = fixture()
    with pytest.raises(ValidationError):
        stages(plan, auth.model_copy(update=change), now)
