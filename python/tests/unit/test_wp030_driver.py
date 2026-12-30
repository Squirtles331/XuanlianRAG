"""固定 IR 经受信运行端口推进的离线测试。

测试替身只描述已提交快照，不进入生产执行器目录。
"""

from uuid import UUID, uuid4

import pytest
from tests.unit.test_wp026_compiler import branch, enabled
from tests.unit.test_wp027_decisions import done
from tests.unit.test_wp028_calls import scenario

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.contracts import RunStatus, StepStatus
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.compiler import Compiler, Permission
from industrial_ai.runtime.workflow_definition.contracts import WorkflowRevision, digest
from industrial_ai.runtime.workflow_definition.release import Bound
from industrial_ai.runtime.workflow_engine.calls import LinkView, prepare
from industrial_ai.runtime.workflow_engine.contracts import Snapshot, StepView, VariableValue
from industrial_ai.runtime.workflow_engine.decisions import control_nodes
from industrial_ai.runtime.workflow_engine.driver import (
    Applied,
    Intent,
    Pending,
    Proposal,
    RunView,
    WorkflowDriver,
)

pytestmark = pytest.mark.unit


def applied(plan: Proposal) -> Applied:
    """构造匹配当前提议的提交结果。

    只在测试中模拟版本递增。
    """
    return Applied(
        run_id=plan.decision.run_id, key=plan.key(), revision=plan.decision.expected_revision + 1
    )


@pytest.mark.parametrize("parallel", [True, False])
def test_rebuild_each_turn(parallel: bool) -> None:
    """每一步均重新装配驱动器并重放通知。

    条件分支可跳过，真正的并发图必须在同一批次产生两个赋值。
    """
    raw = branch()
    if parallel:
        raw["nodes"][2]["type_key"] = "parallel"
        raw["edges"][1].pop("condition")
    catalog = NodeCatalog(control_nodes())
    ir = Compiler(catalog).compile(uuid4(), WorkflowRevision.model_validate(raw))
    pin = Bound(manifest_id=uuid4(), revision_id=uuid4(), ir_digest=ir.fingerprint())
    run = uuid4()
    view = Snapshot(
        run_id=run,
        revision=1,
        ir_digest=pin.ir_digest,
        status=RunStatus.RUNNING,
        inputs={"q": "yes"},
    )
    batches: list[Proposal] = []

    def submit(plan: Proposal) -> Applied:
        """在修改任何快照之前收集重放提议。

        两次独立计算必须产生相同命令。
        """
        batches.append(plan)
        return applied(plan)

    for revision in range(1, 7):
        record = RunView(workflow_id=ir.workflow_id, pin=pin, snapshot=view)

        def load(_run: UUID, record: RunView = record) -> RunView:
            """只返回本次调度的不可变检查点。

            同轮次重放使用同一份输入。
            """
            return record

        for _ in range(2):
            driver = WorkflowDriver(catalog, load=load, resolve=lambda *_: ir, submit=submit)
            assert driver.advance(run) == applied(batches[-1])
        assert batches[-1] == batches[-2]
        plan = batches[-1]
        assert plan.decision.expected_revision == revision
        for item in plan.decision.ready:
            value = plan.local[item.node_id]
            view.steps[item.node_id] = done(value, item.selected_edge)
            if item.write_variable:
                view.variables[item.write_variable] = VariableValue(version=1, value=value["value"])
        for name in plan.decision.skip:
            view.steps[name] = StepView(status=StepStatus.SKIPPED)
        view = view.model_copy(update={"revision": revision + 1})
    assert batches[-1].decision.action == "complete"
    assert view.steps["done"].output == {"q": "yes"}
    assert set(batches[4].local) == ({"a", "b"} if parallel else {"a"})
    assert len({b.key() for b in batches}) == 6


@pytest.mark.parametrize("kind", ["subworkflow", "human_confirm"])
def test_resume_authoritative_link(kind: str) -> None:
    """当事人批准或子流成功后，从关联读取回执。

    已回收的事件不重新派发，也不能用迟到的其他子流冒充。
    """
    ir, frame, _, payload = scenario(kind)
    run = frame.lease.run_id
    inputs = {"q": "data"}
    frame = frame.model_copy(
        update={"checkpoint": frame.checkpoint.model_copy(update={"input_digest": digest(inputs)})}
    )
    pin = Bound(
        manifest_id=frame.checkpoint.release_id, revision_id=uuid4(), ir_digest=ir.fingerprint()
    )
    view = Snapshot(
        run_id=run,
        revision=1,
        ir_digest=pin.ir_digest,
        status=RunStatus.RUNNING,
        inputs=inputs,
        steps={"entry": done(inputs)},
    )
    batches: list[Proposal] = []

    def submit(plan: Proposal) -> Applied:
        """记录每次提交，等待时不应增加批次。

        不产生数据库写入。
        """
        batches.append(plan)
        return applied(plan)

    driver = WorkflowDriver(
        enabled(),
        load=lambda _: RunView(workflow_id=ir.workflow_id, pin=pin, snapshot=view),
        resolve=lambda *_: ir,
        submit=submit,
        reserve=lambda *_: Intent(frame=frame, payload=payload, intent_ref=uuid4()),
        authorize=lambda *_: uuid4(),
    )
    driver.advance(run)
    cmd = batches[-1].calls[0]
    human = kind == "human_confirm"
    view = view.model_copy(
        update={
            "revision": 2,
            "status": RunStatus.WAITING_HUMAN if human else RunStatus.WAITING_CHILD,
        }
    )
    view.steps["child"] = StepView(
        status=StepStatus.WAITING_HUMAN if human else StepStatus.WAITING_CHILD
    )
    registered = Pending(link_id=uuid4(), command=cmd)
    reply = LinkView(
        link_id=registered.link_id,
        parent_run_id=run,
        step_id=cmd.step_id,
        effect_key=cmd.effect_key,
        target_ref=cmd.target_ref,
        status=RunStatus.RUNNING,
    )
    assert driver.advance(run) is None
    assert driver.wake(run, "child", pending=lambda *_: registered, read=lambda _: reply) is None
    assert len(batches) == 1
    ok = reply.model_copy(
        update={"status": RunStatus.SUCCEEDED, "receipt": payload, "approved": True}
    )
    with pytest.raises(DomainError):
        driver.wake(
            run,
            "child",
            pending=lambda *_: registered,
            read=lambda _: ok.model_copy(update={"link_id": uuid4()}),
        )
    driver.wake(run, "child", pending=lambda *_: registered, read=lambda _: ok)
    resumed = batches[-1].resumed
    assert resumed and resumed.receipt == payload and resumed.action == "resume"
    view.steps["child"] = done({})
    assert (
        driver.wake(run, "child", pending=lambda *_: registered, read=lambda _: pytest.fail())
        is None
    )


@pytest.mark.parametrize(
    "fault", ["ok", "tenant_id", "principal_id", "root_run_id", "intent_ref", "input_ref"]
)
def test_parallel_reservations_share_one_parent_scope(fault: str) -> None:
    """同一批次不得把其他租户、主体或根任务的预留组合成一个提交。

    即使业务内容摘要相同，各步骤也必须各有工作权和意图。
    """
    _, frame, _, payload = scenario("agent")
    raw = branch()
    raw["nodes"][2]["type_key"] = "parallel"
    raw["edges"][1].pop("condition")
    for node in raw["nodes"][4:]:
        node.update(
            type_key="agent",
            config={"agent_release_ref": str(uuid4())},
            budget_ref=uuid4(),
            input_bindings={"q": {"ref": "input.q"}},
        )
    catalog = enabled()
    ir = Compiler(
        catalog,
        resolve=lambda _, n: Permission(
            node_digest=digest(n.model_dump(mode="json")),
            approval_digest="c" * 64,
            inputs={"q": "string"},
            child_paths=((uuid4(),),),
        ),
    ).compile(frame.identities[-1], WorkflowRevision.model_validate(raw))
    inputs = {"q": "data"}
    pin = Bound(
        manifest_id=frame.checkpoint.release_id, revision_id=uuid4(), ir_digest=ir.fingerprint()
    )
    run = frame.lease.run_id
    snapshot = Snapshot(
        run_id=run,
        revision=1,
        ir_digest=pin.ir_digest,
        status=RunStatus.RUNNING,
        inputs=inputs,
        steps={"entry": done(inputs), "pick": done({})},
    )
    record = RunView(workflow_id=ir.workflow_id, pin=pin, snapshot=snapshot)
    first_intent = uuid4()

    def reserve(_, item):
        """为各节点创建预留并只在第二路注入来源差异。

        模拟已读取的 M09 授权，不进行持久化。
        """
        second = item.node_id == "b"
        checkpoint = frame.checkpoint.model_copy(
            update={"ir_digest": pin.ir_digest, "input_digest": digest(inputs)}
        )
        if second and fault == "input_ref":
            checkpoint = checkpoint.model_copy(update={"input_ref": uuid4()})
        active = frame.model_copy(
            update={
                "lease": frame.lease.model_copy(update={"step_id": uuid4(), "attempt_id": uuid4()}),
                "checkpoint": checkpoint,
            }
        )
        if second and fault in {"tenant_id", "principal_id", "root_run_id"}:
            active = active.model_copy(update={fault: uuid4()})
        return Intent(
            frame=active,
            payload=payload,
            intent_ref=uuid4() if second and fault != "intent_ref" else first_intent,
        )

    driver = WorkflowDriver(
        catalog,
        load=lambda _: record,
        resolve=lambda *_: ir,
        reserve=reserve,
        authorize=lambda *_: uuid4(),
        submit=applied,
    )
    if fault == "ok":
        assert driver.advance(run) is not None
    else:
        with pytest.raises(DomainError) as conflict:
            driver.advance(run)
        assert conflict.value.code == ErrorCode.STALE_FENCE


def test_stale_commit_and_pin() -> None:
    """拒绝其他运行的迟到回执以及新版编译件。

    版本不符不能尝试提交。
    """
    catalog = NodeCatalog(control_nodes())
    graph = WorkflowRevision.model_validate(branch())
    ir = Compiler(catalog).compile(uuid4(), graph)
    pin = Bound(manifest_id=uuid4(), revision_id=uuid4(), ir_digest=ir.fingerprint())
    run = uuid4()
    view = Snapshot(
        run_id=run,
        revision=1,
        ir_digest=pin.ir_digest,
        status=RunStatus.RUNNING,
        inputs={"q": "yes"},
    )
    record = RunView(workflow_id=ir.workflow_id, pin=pin, snapshot=view)
    driver = WorkflowDriver(
        catalog,
        load=lambda _: record,
        resolve=lambda *_: ir,
        submit=lambda p: applied(p).model_copy(update={"run_id": uuid4()}),
    )
    with pytest.raises(DomainError) as err:
        driver.advance(run)
    assert err.value.code == ErrorCode.STALE_FENCE
    ir = Compiler(catalog).compile(uuid4(), graph)
    with pytest.raises(DomainError) as err:
        driver.advance(run)
    assert err.value.code == ErrorCode.VERSION_CONFLICT


@pytest.mark.parametrize(
    "fault",
    ["paused", "terminal", "wrong_channel", "unknown", "digest", "missing_parent", "wrong_slot"],
)
def test_late_wake_cannot_consume_stale_or_unbound_work(fault: str) -> None:
    """暂停、终态和未知动作不读取待办，拒绝错位的检查点或输入。

    只模拟受信 M09 边界交付的持久关联，断言尚未获得权限时无回执读取或继续提交。
    """
    ir, frame, prepared, payload = scenario("subworkflow")
    run = frame.lease.run_id
    pin = Bound(
        manifest_id=frame.checkpoint.release_id, revision_id=uuid4(), ir_digest=ir.fingerprint()
    )
    command = prepare(
        ir, frame, prepared, payload=payload, intent_ref=uuid4(), authorize=lambda *_: uuid4()
    )
    statuses = {
        "paused": RunStatus.PAUSED,
        "terminal": RunStatus.CANCELLED,
        "wrong_channel": RunStatus.WAITING_HUMAN,
    }
    view = Snapshot(
        run_id=run,
        revision=2,
        ir_digest=pin.ir_digest,
        status=statuses.get(fault, RunStatus.WAITING_CHILD),
        inputs={"q": "data"},
        steps={"entry": done({"q": "data"}), "child": StepView(status=StepStatus.WAITING_CHILD)},
    )
    if fault == "unknown":
        view.steps["entry"] = StepView(status=StepStatus.WAITING_RECONCILIATION)
    elif fault == "digest":
        command = command.model_copy(
            update={"input": payload.model_copy(update={"digest": "f" * 64})}
        )
    elif fault == "missing_parent":
        view.steps.pop("entry")
    elif fault == "wrong_slot":
        command = command.model_copy(
            update={"effect": command.effect.model_copy(update={"slot": "foreign"})}
        )
    batches = []

    def submit(candidate):
        """记录本地端口收到的申请。

        遇到未知结果时只能请求对账。
        """
        batches.append(candidate)
        return applied(candidate)

    def pending(*args):
        """只有确实处于有效等待的父步骤才允许加载原始关联。

        后续的读端口在所有反例中均不应执行。
        """
        if fault in ("terminal", "paused", "unknown", "wrong_channel"):
            pytest.fail("不可读取当前待办")
        return Pending(link_id=uuid4(), command=command)

    driver = WorkflowDriver(
        enabled(),
        load=lambda _: RunView(workflow_id=ir.workflow_id, pin=pin, snapshot=view),
        resolve=lambda *_: ir,
        submit=submit,
    )

    def wake():
        """发送一次只包含逻辑节点定位的唤醒通知。

        对账与拒绝均不能调用子流程。
        """
        return driver.wake(
            run, "child", pending=pending, read=lambda *_: pytest.fail("不可读取回执")
        )

    if fault in ("paused", "terminal"):
        assert wake() is None
    elif fault == "unknown":
        assert wake() and len(batches) == 1
        assert batches[0].decision.action == "reconcile"
        assert not batches[0].calls and not batches[0].resumed
        return
    else:
        with pytest.raises(DomainError) as err:
            wake()
        assert err.value.code == ErrorCode.VERSION_CONFLICT
    assert batches == []
