"""工作流、协同计划与混合交付的跨包 PG 验证。

使用隔离测试库及合成输入，运行 M07 的外层和局部编译、M08 调度、M10 委派及
M09 的受控投影合同。外部智能体、企业资料和真实费用均不参与。
"""

from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.agent_runtime.schema import validate_payload
from industrial_ai.runtime.collaboration.aggregate import Outcome
from industrial_ai.runtime.collaboration.delegation import Delegator
from industrial_ai.runtime.collaboration.node import CollaborationNode
from industrial_ai.runtime.workflow_definition.contracts import digest
from industrial_ai.runtime.workflow_engine.collaboration import advance_collaboration
from industrial_ai.runtime.workflow_engine.decisions import decide
from tests.integration.test_wp033_collaboration import collab as collab
from tests.unit.test_compat_workflow import dispatch
from tests.unit.test_wp027_decisions import done
from tests.unit.test_wp035_node import binding

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("mismatch", [None, "outer_ir", "outer_release"])
def test_hybrid_dispatch_and_resume(collab, mismatch):
    """同一固定服务批次经多次唤醒，每个计划项只登记一次预算和子运行。

    另一份合法格式的发布或图指纹即使整次事务保持不变，也不能复用本次派发。
    """
    db, auth, rev, plans, _ = collab
    catalog, outer, view, proposal = dispatch(auth, rev)
    node = next(n for n in outer.graph.nodes if n.node_id == "team")
    _, original = binding(auth)
    pin = original.model_copy(
        update={
            "outer_ir": "0" * 64 if mismatch == "outer_ir" else outer.fingerprint(),
            "outer_release": uuid4() if mismatch == "outer_release" else proposal.pin.manifest_id,
            "node_digest": digest(node.model_dump(mode="json")),
        }
    )
    charges, launched, completed = [], [], set()
    delegator = Delegator(
        plans,
        lambda *args: auth.scope,
        lambda *args: charges.append(args[-1]) or uuid4(),
        lambda *args: launched.append(args[-1]) or uuid4(),
    )

    def observe(conn, authority, active, assignment):
        """只按既有子运行投影成功或等待。

        结果复用受权合成引用，不提供企业方法、评分或真实凭证。
        """
        assert conn.in_transaction() and authority == auth and active == pin
        item = assignment.item
        if item.item_id not in completed:
            return "waiting"
        return Outcome(
            item_id=item.item_id,
            child_run=assignment.child_run,
            schema_hash=item.schema_hash,
            result_ref=item.input_ref,
        )

    executor = CollaborationNode(delegator, lambda *_: pin, observe)

    def read(conn, authority, revision, node_id):
        """仅返回此次已授权的固定图和原服务批次。

        不使用通知中的输入、执行器或审批结果。
        """
        assert conn.in_transaction() and authority == auth and revision == rev
        assert node_id == node.node_id
        return outer, proposal

    def advance(checkpoint=rev):
        """每次唤醒都使用新事务，不持有连接等待子结果。

        失败时原子回滚，下一次唤醒只读既有登记。
        """
        with db.begin() as conn:
            return advance_collaboration(
                conn, auth, checkpoint, node.node_id, catalog=catalog, executor=executor, read=read
            )

    if mismatch:
        with pytest.raises(DomainError) as error:
            advance()
        assert error.value.code == ErrorCode.VERSION_CONFLICT
        assert not launched and not charges
        return

    for wave in rev.waves:
        assert advance().action == "wait"
        assert advance(rev.checksum).action == "wait"
        with pytest.raises(DomainError) as stale:
            advance("0" * 64)
        assert stale.value.code == ErrorCode.VERSION_CONFLICT
        completed.update(wave)
        assert len(charges) == len(launched) == len(completed)
    decision = advance()
    assert decision.action == "complete"
    assert advance(rev.checksum) == decision
    assert len(charges) == len(launched) == len(rev.plan.items)
    view.steps["team"] = done(decision.outputs())
    (writer,) = decide(outer, view.model_copy(update={"revision": 6}), check=validate_payload).ready
    assert writer.node_id == "author"
    assert writer.values["goal"] == str(rev.plan.goal_ref)
    assert len(writer.values["reports"]) == 2
    assert writer.values["team"] == decision.outputs()["result"]
    assert len(writer.values["team"]["outcomes"]) == len(rev.plan.items)
