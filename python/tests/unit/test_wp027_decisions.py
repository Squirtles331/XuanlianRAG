"""WP-027 就绪、变量与合并决策离线回归。

使用实际编译结果和虚构的 M09 历史快照，不推进任何运行表。
"""

from uuid import uuid4

import pytest
from tests.unit.test_wp026_compiler import branch, enabled

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.agent_runtime.schema import validate_payload
from industrial_ai.runtime.task_engine.contracts import RunStatus, StepStatus
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.compiler import Compiler, Permission
from industrial_ai.runtime.workflow_definition.contracts import WorkflowRevision, digest
from industrial_ai.runtime.workflow_engine.contracts import Snapshot, StepView, VariableValue
from industrial_ai.runtime.workflow_engine.decisions import control_nodes, decide, project

pytestmark = pytest.mark.unit


def done(output: dict, edge: str | None = None, order: int | None = None) -> StepView:
    """构造已提交的成功步骤快照。

    条件选择和完成顺序独立于业务值。
    """
    return StepView(
        status=StepStatus.SUCCEEDED, output=output, edge_id=edge, completion_order=order
    )


@pytest.mark.parametrize("policy", ["ALL_REQUIRED_SUCCESS", "ALL_TERMINAL"])
def test_selected_branch_and_skipped_sibling(policy: str) -> None:
    """X-MERGE-SKIP 未选边单独提出跳过，汇合等待所有选中分支完成。

    重复读取同一检查点不能覆盖赋值回执。
    """
    catalog = NodeCatalog(control_nodes())
    raw = branch()
    raw["nodes"][3]["config"]["strategy"] = policy
    ir = Compiler(catalog).compile(uuid4(), WorkflowRevision.model_validate(raw))
    view = Snapshot(
        run_id=uuid4(),
        revision=1,
        ir_digest=ir.fingerprint(),
        status=RunStatus.RUNNING,
        inputs={"q": "yes"},
        steps={"entry": done({"q": "yes"})},
    )
    first = decide(ir, view, check=validate_payload)
    assert first.ready[0].selected_edge == "pick_a"
    assert first == decide(ir, view, check=validate_payload)
    view.steps["pick"] = done({}, "pick_a")
    next_decision = decide(ir, view, check=validate_payload)
    assert next_decision.skip == ("b",)
    value = next_decision.ready[0]
    assert value.write_variable == "a" and value.expected_variable_version == 0
    node = next(n for n in ir.graph.nodes if n.node_id == "a")
    view.steps["a"] = done(project(node, value, catalog))
    with pytest.raises(DomainError) as conflict:
        decide(ir, view, check=validate_payload)
    assert conflict.value.code == ErrorCode.VARIABLE_CONFLICT
    view.variables["a"] = VariableValue(value="yes", version=1)
    view.steps["b"] = StepView(status=StepStatus.SKIPPED)
    merged = decide(ir, view, check=validate_payload)
    assert merged.ready[0].node_id == "join"
    rows = merged.ready[0].values["results"]
    if policy == "ALL_TERMINAL":
        assert rows[1:] == [{"branch": "b", "status": StepStatus.SKIPPED.value}]
    else:
        assert [v["branch"] for v in rows] == ["a"]
    view.steps["join"] = done(merged.ready[0].values)
    output = decide(ir, view, check=validate_payload)
    assert output.ready[0].values == {"q": "yes"}
    view.steps["done"] = done(output.ready[0].values)
    assert decide(ir, view, check=validate_payload).action == "complete"


@pytest.mark.parametrize(
    "policy", ["ALL_REQUIRED_SUCCESS", "ALL_TERMINAL", "OPTIONAL_PARTIAL", "FIRST_VALID"]
)
def test_parallel_joins(policy: str) -> None:
    """TC-027-POS 按分支编号合并，首个有效结果采用持久事件顺序。

    关键分支失败不能被可选容错误处理。
    """
    raw = branch()
    raw["nodes"][2]["type_key"] = "parallel"
    raw["edges"][1].pop("condition")
    raw["nodes"][3]["config"]["strategy"] = policy
    for item in raw["nodes"][4:]:
        item.update(type_key="transform", config={"mapper_ref": str(uuid4())})
        if policy == "FIRST_VALID" or (policy == "OPTIONAL_PARTIAL" and item["node_id"] == "b"):
            item["error_policy"] = "optional"
    compiler = Compiler(
        enabled(),
        resolve=lambda _, n: Permission(
            node_digest=digest(n.model_dump(mode="json")),
            approval_digest="0" * 64,
            inputs={"value": "string"},
            outputs={"value": "string"},
        ),
    )
    ir = compiler.compile(uuid4(), WorkflowRevision.model_validate(raw))
    snapshot = Snapshot(
        run_id=uuid4(),
        revision=1,
        ir_digest=ir.fingerprint(),
        status=RunStatus.RUNNING,
        inputs={"q": "yes"},
        steps={"entry": done({"q": "yes"}), "pick": done({})},
    )
    assert [n.node_id for n in decide(ir, snapshot, check=validate_payload).ready] == ["a", "b"]
    snapshot.steps["b"] = done({"value": "b"}, order=3)
    snapshot.steps["a"] = StepView(status=StepStatus.RUNNING)
    pending = decide(ir, snapshot, check=validate_payload)
    if policy == "FIRST_VALID":
        assert pending.cancel == ("a",)
        snapshot.steps["a"] = done({"value": "a"}, order=3)
        with pytest.raises(DomainError) as collision:
            decide(ir, snapshot, check=validate_payload)
        assert collision.value.code == ErrorCode.RECOVERY_REQUIRED
    else:
        assert pending.action == "wait"
    snapshot.steps["a"] = done({"value": "a"}, order=4)
    values = decide(ir, snapshot, check=validate_payload).ready[0].values["results"]
    assert [v["branch"] for v in values] == (["b"] if policy == "FIRST_VALID" else ["a", "b"])
    snapshot.steps["a"] = StepView(status=StepStatus.FAILED)
    action = decide(ir, snapshot, check=validate_payload)
    if policy in {"ALL_REQUIRED_SUCCESS", "OPTIONAL_PARTIAL"}:
        assert action.action == "fail"
    else:
        assert action.action == "advance" and action.warnings


def test_recovery_and_digest() -> None:
    """TC-027-NEG 对账期间禁止重发，摘要不符不产生建议。

    暂停和取消信号均优先于继续派发。
    """
    ir = Compiler(enabled()).compile(uuid4(), WorkflowRevision.model_validate(branch()))
    view = Snapshot(
        run_id=uuid4(),
        revision=1,
        ir_digest=ir.fingerprint(),
        status=RunStatus.PAUSED,
        inputs={"q": "yes"},
    )
    assert decide(ir, view, check=validate_payload).action == "wait"
    stop = view.model_copy(update={"status": RunStatus.CANCEL_REQUESTED})
    assert decide(ir, stop, check=validate_payload).action == "cancel"
    stop.steps["entry"] = StepView(status=StepStatus.WAITING_RECONCILIATION)
    assert decide(ir, stop, check=validate_payload).action == "reconcile"
    ir.graph.input_schema.clear()
    with pytest.raises(DomainError):
        decide(ir, stop, check=validate_payload)


@pytest.mark.parametrize("fault", ["assignment", "merge", "end"])
def test_recovery_requires_the_committed_projection(fault: str) -> None:
    """同类型的伪造值不能借匹配的变量快照、合并格式或出口结构通过。

    入口和实际选中的分支不变，先重放原始结果再单独替换各类回执。
    """
    ir = Compiler(enabled()).compile(uuid4(), WorkflowRevision.model_validate(branch()))
    joined = {
        "results": [
            {"branch": "a", "status": StepStatus.SUCCEEDED.value, "value": {"value": "yes"}}
        ]
    }
    view = Snapshot(
        run_id=uuid4(),
        revision=7,
        ir_digest=ir.fingerprint(),
        status=RunStatus.RUNNING,
        inputs={"q": "yes"},
        steps={
            "entry": done({"q": "yes"}),
            "pick": done({}, "pick_a"),
            "a": done({"value": "yes"}),
            "b": StepView(status=StepStatus.SKIPPED),
            "join": done(joined),
            "done": done({"q": "yes"}),
        },
        variables={"a": VariableValue(value="yes", version=1)},
    )
    assert decide(ir, view, check=validate_payload).action == "complete"
    if fault == "assignment":
        view.steps["a"] = done({"value": "other"})
        view.variables["a"] = VariableValue(value="other", version=1)
    elif fault == "merge":
        view.steps["join"] = done({"results": []})
    else:
        view.steps["done"] = done({"q": "other"})
    with pytest.raises(DomainError) as exc:
        decide(ir, view, check=validate_payload)
    assert exc.value.code == ErrorCode.RECOVERY_REQUIRED
