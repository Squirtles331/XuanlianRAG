"""在专用 PG 验证不可变修订、重复提交与冲突。

测试仅调用协同计划端口。
"""

import pytest

from industrial_ai.contracts.errors import DomainError
from industrial_ai.runtime.collaboration.replan import Replanner
from tests.integration.test_wp033_collaboration import collab as collab
from tests.unit.test_wp034_replan import change

pytestmark = pytest.mark.integration


def test_replan_cas_and_replay(collab):
    """重放已提交修订不重复作废，旧版本不再可调度。

    第二个不同决定基于同一旧版本必须被拒绝。
    """
    db, auth, rev, plans, compiler = collab
    stale = []
    service = Replanner(
        plans, lambda *args: frozenset(), lambda *args: stale.append(args[-1]), compiler
    )
    new = change(rev.plan, 0)
    with db.begin() as c:
        result = service.append(c, auth, rev, new)
    with db.begin() as c:
        assert service.append(c, auth, rev, new) == result
    assert len(stale) == 1
    with pytest.raises(DomainError), db.begin() as c:
        plans.head(c, auth, rev)
    with pytest.raises(DomainError), db.begin() as c:
        service.append(c, auth, rev, change(rev.plan, 1))


def test_decision_from_first_revision_cannot_approve_third(collab):
    """第三版不能重新使用首版决定，第二版仍应保持活动。

    先提交成功修订，再尝试跨一版重放决定，检查未产生新的失效副作用。
    """
    db, auth, first, plans, compiler = collab
    invalidations = []
    service = Replanner(
        plans, lambda *_: frozenset(), lambda *args: invalidations.append(args[-1]), compiler
    )
    with db.begin() as c:
        second = service.append(c, auth, first, change(first.plan, 0))
    proposal = change(second.plan, 1).model_copy(update={"decision_ref": first.plan.decision_ref})
    with pytest.raises(DomainError), db.begin() as c:
        service.append(c, auth, second, proposal)
    with db.begin() as c:
        plans.head(c, auth, second)
    assert len(invalidations) == 1
