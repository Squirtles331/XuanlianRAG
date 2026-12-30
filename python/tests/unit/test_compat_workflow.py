"""混合交付图与协同计划的跨包合同。

使用实际编译、决定和派发路径，仅以合成引用提供服务端固定权限。
"""

from uuid import UUID, uuid4

import pytest
from tests.unit.test_wp027_decisions import done
from tests.unit.test_wp030_driver import applied
from tests.unit.test_wp031_plans import fixture
from tests.unit.test_wp035_node import binding
from tests.unit.test_wp065_delivery import define, grant

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.node import verify_node
from industrial_ai.runtime.collaboration.plans import compile_plan
from industrial_ai.runtime.task_engine.contracts import RunStatus
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog, Registration
from industrial_ai.runtime.workflow_definition.compiler import Compiler
from industrial_ai.runtime.workflow_definition.release import Bound
from industrial_ai.runtime.workflow_engine.contracts import Snapshot
from industrial_ai.runtime.workflow_engine.decisions import control_nodes
from industrial_ai.runtime.workflow_engine.delivery import ServiceRef, prepare_delivery
from industrial_ai.runtime.workflow_engine.driver import RunView, WorkflowDriver

pytestmark = pytest.mark.unit


def dispatch(auth, rev, *, goal=None):
    """以授权引用构建混合图并让 M08 产生真实 N04 请求。

    入口及两名专员已完成，合并结果由实际驱动器计算后再交回下一检查点。
    """
    spec = define("hybrid").model_copy(
        update={"collaboration": ServiceRef(release_id=auth.profile_id, budget_id=auth.budget_ref)}
    )
    controls = control_nodes()
    keys = {entry.key for entry in controls}
    catalog = NodeCatalog(
        [
            *controls,
            *(
                Registration(
                    spec.key,
                    spec.version,
                    spec.executor_key,
                    spec.executor_version,
                    lambda _: pytest.fail("专业服务只能经 M09 派发"),
                )
                for spec in NodeCatalog().types()
                if not spec.enabled and spec.key not in keys
            ),
        ]
    )
    ir = prepare_delivery(
        uuid4(), spec, Compiler(catalog, resolve=lambda _, n: grant(n)), lambda _: True
    )
    pin = Bound(manifest_id=uuid4(), revision_id=uuid4(), ir_digest=ir.fingerprint())
    values = {"goal": str(rev.plan.goal_ref) if goal is None else goal}
    view = Snapshot(
        run_id=auth.parent_run,
        revision=4,
        ir_digest=pin.ir_digest,
        status=RunStatus.RUNNING,
        inputs=values,
        steps={
            "entry": done(values),
            "fork": done({}),
            "specialist0": done({"report": {"index": 0}}),
            "specialist1": done({"report": {"index": 1}}),
        },
    )
    batches = []

    def submit(batch):
        """记录提交意图，不执行任何外部操作。

        后续检查验证实际产生的服务合同。
        """
        batches.append(batch)
        return applied(batch)

    driver = WorkflowDriver(
        catalog,
        load=lambda _: RunView(workflow_id=ir.workflow_id, pin=pin, snapshot=view),
        resolve=lambda *_: ir,
        submit=submit,
        probe=lambda _: True,
    )
    driver.advance(auth.parent_run)
    view.steps["joined"] = done(batches[0].local["joined"])
    view = view.model_copy(update={"revision": 5})
    driver.advance(auth.parent_run)
    proposal = batches[1]
    assert len(proposal.services) == 1
    assert proposal.services[0].node_id == "team"
    return catalog, ir, view, proposal


@pytest.mark.parametrize("goal", ["无授权目标的文本", "x" * 36, str(UUID(int=0))])
def test_hybrid_goal_is_a_reference_before_dispatch(goal):
    """交付图的协同端口只接受非空且规范的目标引用。

    M08 不能把普通字符串当作可派发的协同任务。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    with pytest.raises(DomainError) as exc:
        dispatch(auth, rev, goal=goal)
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_outer_publish_id_not_empty():
    """指纹一致的空发布编号也不是合法固定发布。

    由协同核验端独立拒绝，防止调用方遗漏外层授权。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    node, pin = binding(auth)
    with pytest.raises(DomainError) as exc:
        verify_node(
            auth,
            rev,
            node,
            {"goal": str(plan.goal_ref)},
            pin.model_copy(update={"outer_release": UUID(int=0)}),
        )
    assert exc.value.code == ErrorCode.VERSION_CONFLICT


@pytest.mark.parametrize(
    "fault",
    [
        "run",
        "ir",
        "duplicate",
        "input",
        "approval",
        "executor",
        "version",
        "role",
        "goal",
        "local",
    ],
)
def test_dispatch_bound_to_target_and_permission(fault):
    """用相同输入分别校验原批次和被篡改的批次。

    任一字段漂移都应在访问委派端和申请子预算之前拒绝。
    """
    from industrial_ai.runtime.workflow_engine.collaboration import resolve_collaboration

    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    catalog, ir, _, proposal = dispatch(auth, rev)
    node, values = resolve_collaboration(catalog, ir, proposal, "team", auth, rev)
    assert node.node_id == "team" and values == {"goal": str(plan.goal_ref)}
    (call,) = proposal.services
    if fault == "run":
        event = proposal.decision.model_copy(update={"run_id": uuid4()})
        proposal = proposal.model_copy(update={"decision": event})
    elif fault == "ir":
        proposal = proposal.model_copy(
            update={"pin": proposal.pin.model_copy(update={"ir_digest": "0" * 64})}
        )
    elif fault == "role":
        auth = auth.model_copy(
            update={"scope": auth.scope.model_copy(update={"principal_id": uuid4()})}
        )
    elif fault == "duplicate":
        proposal = proposal.model_copy(update={"services": (call, call)})
    elif fault == "local":
        proposal = proposal.model_copy(update={"local": {"team": {}}})
    elif fault == "goal":
        rev = rev.model_copy(update={"plan": plan.model_copy(update={"goal_ref": uuid4()})})
    else:
        updates = {
            "input": {"input_digest": "0" * 64},
            "approval": {"permission_digest": "0" * 64},
            "executor": {"executor_key": "other"},
            "version": {"executor_version": "2"},
        }
        proposal = proposal.model_copy(
            update={"services": (call.model_copy(update=updates[fault]),)}
        )
    with pytest.raises(DomainError) as exc:
        resolve_collaboration(catalog, ir, proposal, "team", auth, rev)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
