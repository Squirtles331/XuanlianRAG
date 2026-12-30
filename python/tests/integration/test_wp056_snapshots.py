"""使用真实 PG 验证快照固定、撤销传播和失效后的读取阻断。

所有签核均为虚构测试记录。
"""

from uuid import uuid4

import pytest
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.fact.contracts import FactDecision
from industrial_ai.engines.fact.metrics import Formula, MetricInput
from industrial_ai.engines.fact.snapshots import Freeze, Selection, SnapshotService
from tests.integration.test_wp055_facts import facts as facts

pytestmark = pytest.mark.integration


def test_signature_withdrawn_while_resolving_formula(facts):
    """公式读取时撤销快照签核，不能继续返回旧快照结果。

    同一请求重试也须核准即时状态，不能将签核失效降为普通缺少操作数。
    """
    _, service, item, approved, _ = facts
    offered = service.propose(item, "offer")
    choice = FactDecision(expected_generation=1, action="confirm", decision_id=uuid4())
    approved.add(choice.decision_id)
    saved = service.decide(offered.candidate_id, choice, "approve")
    freeze = Freeze(items=(Selection(fact_id=saved.fact_id, revision=1),), decision_id=uuid4())
    active = {freeze.decision_id}
    formula = Formula(
        formula_id=uuid4(),
        revision=1,
        operation="ratio",
        unit=None,
        precision=3,
        inputs=tuple(
            MetricInput(
                attribute_key=key,
                dictionary_id=item.dictionary_id,
                dictionary_revision=1,
                unit=item.unit,
            )
            for key in (item.key.attribute_key, "capacity")
        ),
    )

    def withdraw(conn, access, ref, revision):
        """模拟签核端在公式返回前撤回本次审批。

        仅修改合成签核夹具，快照数据来自真实主库。
        """
        assert conn.in_transaction() and access is service.access
        assert (ref, revision) == (formula.formula_id, formula.revision)
        active.clear()
        return formula

    snapshots = SnapshotService(service, lambda c, a, ref, h: ref in active, withdraw)
    snapshot = snapshots.freeze(freeze, "freeze")
    with pytest.raises(DomainError) as exc:
        snapshots.metric(snapshot.snapshot_id, formula.formula_id, formula.revision)
    assert exc.value.code == ErrorCode.REVIEW_BLOCKED


@pytest.mark.parametrize("action", ["revoke", "evidence"])
def test_snapshot_invalidated(facts, action):
    """按事实撤销和原文撤销两条路径验证。

    快照数据不可修改，失效状态可阻止签核重放。
    """
    fx, svc, item, approved, _ = facts
    offered = svc.propose(item, "offer")
    command = FactDecision(expected_generation=1, action="confirm", decision_id=uuid4())
    approved.add(command.decision_id)
    saved = svc.decide(offered.candidate_id, command, "approve")
    ref = uuid4()
    ss = SnapshotService(svc, lambda c, a, id, d: id == ref, lambda *args: None)
    data = Freeze(items=(Selection(fact_id=saved.fact_id, revision=1),), decision_id=ref)
    snapshot = ss.freeze(data, "freeze")
    assert ss.freeze(data, "freeze") == snapshot
    with fx.engine.begin() as conn:
        assert ss.read(conn, snapshot.snapshot_id).facts[0].data == item
    if action == "revoke":
        revoke = FactDecision(
            expected_generation=saved.generation, action="revoke", decision_id=uuid4()
        )
        approved.add(revoke.decision_id)
        svc.decide(saved.candidate_id, revoke, "revoke")
    else:
        evidence = item.evidence[0]
        args = (evidence.document_id, evidence.version_id, lambda *args: True)
        assert ss.invalidate(*args) == 1
        assert ss.invalidate(*args) == 0
    with fx.engine.begin() as conn:
        assert (
            conn.execute(
                text("""
            SELECT invalidated_at FROM fact_snapshot WHERE snapshot_id=:id
        """),
                {"id": snapshot.snapshot_id},
            ).scalar_one()
            is not None
        )
    with pytest.raises(DomainError):
        ss.freeze(data, "freeze")
