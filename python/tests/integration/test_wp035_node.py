"""真实 PG 协同节点分波派发与恢复。

两次唤醒之间仅保留权威 M09 端口交付的合成结果。
"""

from uuid import uuid4

import pytest

from industrial_ai.runtime.collaboration.aggregate import Outcome
from industrial_ai.runtime.collaboration.delegation import Delegator
from industrial_ai.runtime.collaboration.node import CollaborationNode
from tests.integration.test_wp033_collaboration import collab as collab
from tests.unit.test_wp035_node import binding

pytestmark = pytest.mark.integration


def test_schedule_resume_and_map(collab):
    """分两次波次完成三项委派，重复唤醒不多扣额度。

    在合成投影未准备好之前不得产生结果。
    """
    db, auth, rev, plans, _ = collab
    node, pin = binding(auth)
    calls = []
    service = Delegator(
        plans,
        lambda *args: auth.scope,
        lambda *args: calls.append(args[-1]) or uuid4(),
        lambda *args: uuid4(),
    )
    ready = set()
    executor = CollaborationNode(
        service,
        lambda *args: pin,
        lambda c, a, p, x: (
            Outcome(
                item_id=x.item.item_id,
                child_run=x.child_run,
                schema_hash=x.item.schema_hash,
                result_ref=x.item.input_ref,
            )
            if x.item.item_id in ready
            else "waiting"
        ),
    )
    args = auth, rev, node, {"goal": str(rev.plan.goal_ref)}
    for wave in rev.waves:
        for _ in range(2):
            with db.begin() as c:
                assert executor.advance(c, *args).action == "wait"
        ready.update(wave)
        assert len(calls) == len(ready)
    with db.begin() as c:
        assert "result" in executor.advance(c, *args).outputs()
