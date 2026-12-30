"""协同授权边界离线覆盖。

不分配真实额度，不接触模型。
"""

from uuid import uuid4

import pytest
from tests.unit.test_wp031_plans import fixture

from industrial_ai.contracts.errors import DomainError
from industrial_ai.runtime.collaboration.delegation import grant, intersect


def test_scope_intersection():
    """交集不会增加业务对象与工具范围。

    即使同一租户，也不能越权切换用途或项目。
    """
    now, auth, plan, _ = fixture()
    item = plan.items[0]
    live = auth.scope.model_copy(update={"tools": frozenset({uuid4()})})
    result = grant(auth, item, live, now)
    assert result.objects == {item.input_ref} and not result.tools
    for k in ("tenant_id", "principal_id", "project_id", "purpose"):
        with pytest.raises(DomainError):
            intersect(
                auth.scope, live.model_copy(update={k: "other" if k == "purpose" else uuid4()})
            )


def test_revoke_deadline_and_budget():
    """固定发布不能覆盖实时撤权。

    到期和超额任一条件均阻止委派。
    """
    now, auth, plan, _ = fixture()
    item = plan.items[0]
    for change in ({"budget": 21}, {"deadline": now}):
        with pytest.raises(DomainError):
            grant(auth, item.model_copy(update=change), auth.scope, now)
    with pytest.raises(DomainError):
        grant(auth, item, auth.scope.model_copy(update={"objects": frozenset()}), now)
