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
