"""WP-028 节点调用和安全恢复测试。

所有命令仅在离线受控合同边界构造，不调用网络、进程或持久化运行服务。
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from tests.unit.test_wp025_workflows import example
from tests.unit.test_wp026_compiler import enabled

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.contracts import Checkpoint, RunStatus
from industrial_ai.runtime.task_engine.leases import Lease, Output
from industrial_ai.runtime.workflow_definition.compiler import CompiledIR, Compiler, Permission
from industrial_ai.runtime.workflow_definition.contracts import WorkflowRevision, digest
from industrial_ai.runtime.workflow_engine.calls import Frame, LinkView, follow, prepare
from industrial_ai.runtime.workflow_engine.contracts import NodeInputSnapshot

pytestmark = pytest.mark.unit


def scenario(kind: str) -> tuple[CompiledIR, Frame, NodeInputSnapshot, Output]:
    """创建已固定图、调用节点和 M09 输入输出引用。

    模型、子流和人审共用同一工作权规则。
    """
    raw = example()
    config = {
        "agent": {"agent_release_ref": str(uuid4())},
        "subworkflow": {"workflow_release_ref": str(uuid4())},
        "human_confirm": {"policy_ref": str(uuid4())},
        "llm": {"model_ref": str(uuid4()), "prompt_ref": str(uuid4())},
    }[kind]
    port = "subject" if kind == "human_confirm" else "q"
    values: dict[str, object] = {port: "data"}
    if kind == "llm":
        port = "slots"
        raw["input_schema"] = {
            **raw["input_schema"],
            "properties": {"q": {"type": "string"}, "slots": {"type": "object"}},
            "required": ["q", "slots"],
        }
        values = {"slots": {}}
    raw["nodes"].append(
        {
            "node_id": "child",
            "type_key": kind,
            "type_version": "1",
            "config": config,
            "budget_ref": uuid4(),
            "input_bindings": {port: {"ref": "input.slots" if kind == "llm" else "input.q"}},
        }
    )
    raw["edges"] = [
        {"edge_id": "a", "source": "entry", "target": "child"},
        {"edge_id": "b", "source": "child", "target": "done"},
    ]
    identity = uuid4()
    ir = Compiler(
        enabled(),
        resolve=lambda _, n: Permission(
            node_digest=digest(n.model_dump(mode="json")),
            approval_digest="c" * 64,
            inputs={} if kind in ("human_confirm", "llm") else {"q": "string"},
            child_paths=((identity,),),
        ),
    ).compile(uuid4(), WorkflowRevision.model_validate(raw))
    expires = datetime.now(UTC) + timedelta(minutes=2)
    lease = Lease(
        run_id=uuid4(),
        step_id=uuid4(),
        attempt_id=uuid4(),
        attempt_no=1,
        fence=3,
        owner="worker",
        expires_at=expires,
    )
    parent = Frame(
        tenant_id=uuid4(),
        project_id=uuid4(),
        principal_id=uuid4(),
        trace_id=uuid4(),
        root_run_id=lease.run_id,
        lease=lease,
        revision=1,
        identities=(ir.workflow_id,),
        deadline=expires,
        checkpoint=Checkpoint(
            release_id=uuid4(), ir_digest=ir.fingerprint(), input_ref=uuid4(), input_digest="a" * 64
        ),
    )
    prepared = NodeInputSnapshot(node_id="child", values=values, evidence_digest="c" * 64)
    return ir, parent, prepared, Output(ref=uuid4(), digest=digest(values))


@pytest.mark.parametrize("kind", ["agent", "subworkflow", "human_confirm", "llm"])
def test_replay_wait_and_link_binding(kind: str) -> None:
    """TC-028-POS、RECOVERY-1 更换尝试后去重标识不变。

    多次读取同一关联不产生第二次调用，未核实的费用和签核均停止处理。
    """
    ir, parent, prepared, payload = scenario(kind)
    ident = uuid4()
    command = prepare(
        ir, parent, prepared, payload=payload, intent_ref=uuid4(), authorize=lambda *_: ident
    )
    retry = parent.model_copy(
        update={"lease": parent.lease.model_copy(update={"fence": 4, "attempt_id": uuid4()})}
    )
    other = prepare(
        ir, retry, prepared, payload=payload, intent_ref=uuid4(), authorize=lambda *_: ident
    )
    assert command.effect_key == other.effect_key
    link = LinkView(
        link_id=uuid4(),
        parent_run_id=parent.lease.run_id,
        step_id=parent.lease.step_id,
        effect_key=command.effect_key,
        target_ref=command.target_ref,
        status=RunStatus.RUNNING,
    )
    assert follow(command, parent_status=RunStatus.RUNNING, read=lambda _: link).action == "wait"
    assert (
        follow(
            command,
            parent_status=RunStatus.CANCEL_REQUESTED,
            read=lambda _: link,
            expected_link=link.link_id,
        ).action
        == "cancel"
    )
    complete = link.model_copy(update={"status": RunStatus.SUCCEEDED, "receipt": payload})
    result = follow(
        command,
        parent_status=RunStatus.RUNNING,
        read=lambda _: complete,
        expected_link=link.link_id,
    )
    if kind == "human_confirm":
        assert result.error == ErrorCode.APPROVAL_REQUIRED
    elif kind == "llm":
        assert result.error == ErrorCode.BUDGET_PENDING
    else:
        assert result.action == "resume" and result.receipt == payload
    with pytest.raises(DomainError):
        follow(
            command, parent_status=RunStatus.RUNNING, read=lambda _: complete, expected_link=uuid4()
        )


def test_recursive_target_and_missing_authority() -> None:
    """TC-028-NEG 重入父流程和过期工作权均拒绝。

    切换版本和意图引用不能使已失效的授权重新生效。
    """
    ir, parent, prepared, payload = scenario("subworkflow")
    with pytest.raises(DomainError) as err:
        prepare(
            ir,
            parent,
            prepared,
            payload=payload,
            intent_ref=uuid4(),
            authorize=lambda *_: ir.workflow_id,
        )
    assert err.value.code == ErrorCode.PLAN_LIMIT
    expired = parent.model_copy(update={"deadline": datetime.now(UTC) - timedelta(seconds=4)})
    with pytest.raises(DomainError) as err:
        prepare(
            ir, expired, prepared, payload=payload, intent_ref=uuid4(), authorize=lambda *_: uuid4()
        )
    assert err.value.code == ErrorCode.STALE_FENCE


@pytest.mark.parametrize("kind", ["agent", "subworkflow", "llm", "human_confirm"])
def test_wrong_wait_kind_never_opens_another_channel(kind: str) -> None:
    """等待人审的检查点不能恢复为子任务，反向切换也不允许。

    在读取回执之前拒绝，避免错误地向另一个端口发送请求。
    """
    ir, parent, prepared, payload = scenario(kind)
    command = prepare(
        ir, parent, prepared, payload=payload, intent_ref=uuid4(), authorize=lambda *_: uuid4()
    )
    other = RunStatus.WAITING_CHILD if kind == "human_confirm" else RunStatus.WAITING_HUMAN
    with pytest.raises(DomainError) as exc:
        follow(
            command,
            parent_status=other,
            expected_link=uuid4(),
            read=lambda _: pytest.fail("错误等待类型"),
        )
    assert exc.value.code == ErrorCode.VERSION_CONFLICT


@pytest.mark.parametrize("field", ["budget_receipt_id", "receipt"])
def test_zero_receipt_never_resumes_llm(field: str) -> None:
    """模型计费或结果使用空 UUID 不算有效回执。

    只返回需要查证的信号，禁止携带输出继续运行。
    """
    ir, parent, prepared, payload = scenario("llm")
    command = prepare(
        ir, parent, prepared, payload=payload, intent_ref=uuid4(), authorize=lambda *_: uuid4()
    )
    empty = UUID(int=0)
    linked = LinkView(
        link_id=uuid4(),
        parent_run_id=command.parent_run_id,
        step_id=command.step_id,
        effect_key=command.effect_key,
        target_ref=command.target_ref,
        status=RunStatus.SUCCEEDED,
        receipt=payload
        if field == "budget_receipt_id"
        else payload.model_copy(update={"ref": empty}),
        budget_receipt_id=empty if field == "budget_receipt_id" else uuid4(),
    )
    result = follow(
        command,
        parent_status=RunStatus.WAITING_CHILD,
        expected_link=linked.link_id,
        read=lambda _: linked,
    )
    assert result.action == "reconcile" and result.receipt is None


@pytest.mark.parametrize(
    "field", ["tenant_id", "principal_id", "root_run_id", "payload", "intent_ref"]
)
def test_missing_call_identity_denied_before_authorization(field: str) -> None:
    """身份、输入和意图的空引用不得进入授权回调。

    避免未绑定的调用占用实际预算并产生重复动作。
    """
    ir, parent, prepared, payload = scenario("agent")
    empty = UUID(int=0)
    intent = uuid4()
    if field == "payload":
        payload = payload.model_copy(update={"ref": empty})
    elif field == "intent_ref":
        intent = empty
    else:
        parent = parent.model_copy(update={field: empty})
    with pytest.raises(DomainError) as error:
        prepare(
            ir,
            parent,
            prepared,
            payload=payload,
            intent_ref=intent,
            authorize=lambda *_: pytest.fail("空引用不能申请预算"),
        )
    assert error.value.code == ErrorCode.STALE_FENCE


def test_expired_during_authorization(monkeypatch) -> None:
    """准备动作时即使授权回调成功也要核对返回时的工作权。

    使用本地受控时钟跨过既定截止时间，不休眠、不调用外部模型。
    """
    from industrial_ai.runtime.workflow_engine import calls

    ir, parent, prepared, payload = scenario("agent")
    times = iter((parent.deadline - timedelta(seconds=5), parent.deadline))

    class LocalClock:
        """只为该测试提供确定的时钟。

        第一次读取时工作权仍有效，回调后恰好达到期限。
        """

        @staticmethod
        def now(zone):
            """按测试预置的顺序返回时间。

            时区统一为 UTC。
            """
            assert zone is UTC
            return next(times)

    monkeypatch.setattr(calls, "datetime", LocalClock)
    with pytest.raises(DomainError) as exc:
        prepare(
            ir, parent, prepared, payload=payload, intent_ref=uuid4(), authorize=lambda *_: uuid4()
        )
    assert exc.value.code == ErrorCode.STALE_FENCE
