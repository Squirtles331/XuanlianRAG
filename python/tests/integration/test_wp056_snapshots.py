"""使用真实 PG 验证快照固定、撤销传播和失效后的读取阻断。

所有签核均为虚构测试记录。
"""

from uuid import uuid4

import pytest
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError
from industrial_ai.engines.fact.contracts import FactDecision
from industrial_ai.engines.fact.snapshots import Freeze, Selection, SnapshotService
from tests.integration.test_wp055_facts import facts as facts

pytestmark = pytest.mark.integration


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
