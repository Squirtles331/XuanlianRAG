"""协同授权边界离线覆盖。

不分配真实额度，不接触模型。
"""

from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import Connection
from tests.unit.test_wp031_plans import fixture

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.delegation import (
    Assignment,
    Delegator,
    assignment_effect,
    grant,
    intersect,
    issued,
)
from industrial_ai.runtime.collaboration.plans import compile_plan
from industrial_ai.runtime.collaboration.store import Plans


def assignment_row(binding):
    """独立保存结构列和 JSON 快照，模拟数据库读回一条委派。

    反例仅改动其中一份记录，以验证读取端不会忽略分歧。
    """
    return SimpleNamespace(
        body=binding.model_dump(mode="json"),
        item_id=binding.item.item_id,
        child_run=binding.child_run,
        effect=binding.effect,
        release_id=binding.item.release_id,
        budget_ref=binding.budget_ref,
        budget=binding.item.budget,
    )


@pytest.mark.parametrize(
    "field", ["item_id", "child_run", "effect", "release_id", "budget_ref", "budget"]
)
def test_persisted_assignment_must_match_indexed_columns(field):
    """恶意或损坏快照不能改变委派归属、额度或发布身份。

    同一授权项的 JSON 数据必须与关系列逐项一致，禁止择一恢复。
    """
    now, auth, plan, compile_ir = fixture()
    rev = compile_plan(plan, auth, now, compile_ir)
    item = plan.items[0]
    binding = Assignment(
        item=item,
        child_run=uuid4(),
        authorized_scope=grant(auth, item, auth.scope, now),
        budget_ref=uuid4(),
        effect=assignment_effect(rev, item.item_id),
    )
    row = assignment_row(binding)
    conn = Mock(spec=Connection)
    conn.execute.return_value = [row]
    assert issued(conn, {}) == {item.item_id: binding}
    target = row.body["item"] if field in {"item_id", "release_id", "budget"} else row.body
    target[field] = {"budget": 0, "effect": "e" * 64}.get(field, str(uuid4()))
    with pytest.raises(DomainError) as error:
        issued(conn, {})
    assert error.value.code == ErrorCode.VERSION_CONFLICT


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


@pytest.mark.parametrize("fault", ["ancestor", "depth", "negative", "boolean"])
def test_recheck_path_and_budget_on_actual_grant(fault):
    """委派端对实际工作权重新执行调用链和预算限制。

    即使在编译阶段已通过，也不能接受被替换的祖先或未经验证的额度。
    """
    now, auth, plan, _ = fixture()
    item = plan.items[0]
    if fault == "ancestor":
        auth = auth.model_copy(update={"ancestry": (auth.candidates[0].agent_id,)})
    elif fault == "depth":
        auth = auth.model_copy(update={"max_depth": 1})
    else:
        item = item.model_copy(update={"budget": -1 if fault == "negative" else True})
    with pytest.raises(DomainError) as error:
        grant(auth, item, auth.scope, now)
    assert error.value.code == ErrorCode.DELEGATION_DENIED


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


@pytest.mark.parametrize(
    "misbound",
    ["parent_budget", "root", "parent", "sibling_budget", "sibling_run", "revoked", "expired"],
)
def test_assign_checks_subaccount_and_commit_boundary(misbound):
    """受托子账、子运行都不可冒用父级或同级引用。

    使用真实编译和委派逻辑，合成事务端口核对错误出现时未登记新委派。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    plans = Mock(spec=Plans)
    plans.head.return_value = {}
    conn = Mock(spec=Connection)
    clock = Mock()
    clock.scalar_one.return_value = now
    oldrows = []
    conn.execute.side_effect = lambda query, *args: (
        clock
        if "clock_timestamp" in str(query)
        else oldrows
        if "SELECT body" in str(query)
        else Mock()
    )
    reserve = Mock(return_value=uuid4())
    child = Mock(return_value=uuid4())
    live = Mock(return_value=auth.scope)
    service = Delegator(plans, live, reserve, child)
    first = service.assign(conn, auth, rev, plan.items[0].item_id)
    oldrows.append(assignment_row(first))
    assert service.assign(conn, auth, rev, first.item.item_id) == first
    assert child.call_count == reserve.call_count == 1
    reserve.return_value = {
        "parent_budget": auth.budget_ref,
        "sibling_budget": first.budget_ref,
    }.get(misbound, uuid4())
    child.return_value = {
        "root": auth.root_run,
        "parent": auth.parent_run,
        "sibling_run": first.child_run,
    }.get(misbound, uuid4())
    if misbound == "revoked":
        child.side_effect = lambda *_: (
            setattr(live, "return_value", auth.scope.model_copy(update={"objects": frozenset()}))
            or uuid4()
        )
    if misbound == "expired":
        child.side_effect = lambda *_: (
            setattr(clock.scalar_one, "return_value", auth.deadline) or uuid4()
        )
    with pytest.raises(DomainError) as exc:
        service.assign(conn, auth, rev, plan.items[1].item_id)
    assert exc.value.code == (
        ErrorCode.DEADLINE_EXCEEDED if misbound == "expired" else ErrorCode.DELEGATION_DENIED
    )
    if misbound.endswith("budget"):
        assert child.call_count == 1
    writes = [q for q in conn.execute.call_args_list if "INSERT INTO assignment" in str(q.args[0])]
    assert len(writes) == 1
