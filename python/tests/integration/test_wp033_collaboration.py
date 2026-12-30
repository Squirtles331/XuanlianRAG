"""在专用 PostgreSQL 验证委派去重与共享冲突。

租约和审批端仅在测试中使用明确的合成允许清单。
"""

import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.board import Blackboard, BlackboardEntry
from industrial_ai.runtime.collaboration.delegation import Delegator
from industrial_ai.runtime.collaboration.plans import compile_plan
from industrial_ai.runtime.collaboration.store import Plans
from tests.unit.test_wp031_plans import fixture

pytestmark = pytest.mark.integration


@pytest.fixture()
def collab():
    """构造两条授权委派和独立计划。

    开启实际数据库事务，禁止回退到开发数据库。
    """
    dsn = os.getenv("INDUSTRIAL_TEST_PG_URL")
    if not dsn:
        pytest.skip("缺少显式测试数据库")
    engine = create_engine(dsn)
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    plans = Plans(lambda c, a, r: a == auth and r.plan.plan_id == plan.plan_id)
    try:
        with engine.begin() as c:
            plans.create(c, auth, rev)
            plans.create(c, auth, rev)
        yield engine, auth, rev, plans, compiler
    finally:
        engine.dispose()


def test_issued_once_and_rechecked(collab):
    """在不同事务中重复相同委派并撤权。

    重试不能重复预留预算，撤权不能取得旧回执。
    """
    db, auth, rev, plans, _ = collab
    calls = []
    live = [auth.scope]
    service = Delegator(
        plans,
        lambda *args: live[0],
        lambda *args: calls.append(args[-1]) or uuid4(),
        lambda *args: uuid4(),
    )
    item = rev.plan.items[0]
    with db.begin() as c:
        a = service.assign(c, auth, rev, item.item_id)
    with db.begin() as c:
        assert service.assign(c, auth, rev, item.item_id) == a
    assert calls == [a.effect]
    live[0] = auth.scope.model_copy(update={"objects": frozenset()})
    with pytest.raises(DomainError), db.begin() as c:
        service.assign(c, auth, rev, item.item_id)


@pytest.mark.parametrize("field", ["child_run", "budget_ref", "budget"])
def test_replay_refuses_inconsistent_assignment_without_new_charge(collab, field):
    """在隔离事务破坏委派快照，拒绝错配重放且不重复扣费。

    异常回滚后应能读到原始登记，确保可恢复并保留原有子账。
    """
    db, auth, rev, plans, _ = collab
    charges = []
    service = Delegator(
        plans,
        lambda *_: auth.scope,
        lambda *_: charges.append(uuid4()) or charges[-1],
        lambda *_: uuid4(),
    )
    key = rev.plan.items[0].item_id
    with db.begin() as conn:
        original = service.assign(conn, auth, rev, key)
    if field == "budget":
        broken = original.model_copy(
            update={"item": original.item.model_copy(update={"budget": 0})}
        )
    else:
        broken = original.model_copy(update={field: uuid4()})
    with pytest.raises(DomainError) as error, db.begin() as conn:
        changed = conn.execute(
            text("""
            UPDATE assignment SET body=CAST(:body AS jsonb)
            WHERE tenant_id=:tenant AND project_id=:project AND plan_id=:plan AND item_id=:item
            RETURNING item_id
        """),
            dict(
                body=broken.model_dump_json(),
                tenant=auth.scope.tenant_id,
                project=auth.scope.project_id,
                plan=rev.plan.plan_id,
                item=key,
            ),
        )
        assert changed.scalar_one() == key
        service.assign(conn, auth, rev, key)
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    with db.begin() as conn:
        assert service.assign(conn, auth, rev, key) == original
    assert charges == [original.budget_ref]


def test_conflict_preserved_and_read_isolated(collab):
    """实际写入同一键的不同命令，校验冲突行独立保存。

    读取需要显式授权，撤权后不回退旧结论。
    """
    db, auth, rev, plans, _ = collab
    service = Delegator(
        plans, lambda *args: auth.scope, lambda *args: uuid4(), lambda *args: uuid4()
    )
    writer, reader = (i.item_id for i in rev.plan.items[:2])
    with db.begin() as c:
        for item_id in (writer, reader):
            service.assign(c, auth, rev, item_id)
    allowed = {writer, reader}
    board = Blackboard(plans, lambda c, a, r, e, id, w: id in allowed)
    entry = BlackboardEntry(
        command=uuid4(),
        key="analysis",
        writer=writer,
        readers={reader},
        kind="summary",
        content_ref=uuid4(),
        evidence_refs=(uuid4(),),
        expiry=auth.deadline,
        version=1,
    )
    with db.begin() as c:
        assert not board.write(c, auth, rev, entry).conflict
        changed = entry.model_copy(update={"command": uuid4(), "content_ref": uuid4()})
        assert board.write(c, auth, rev, changed).conflict
        assert board.write(c, auth, rev, changed).conflict
    with db.begin() as c:
        assert board.read(c, auth, rev, reader, "analysis") == entry
        assert (
            c.execute(
                text("SELECT count(*) FROM blackboard_entry WHERE plan_id=:p"),
                {"p": rev.plan.plan_id},
            ).scalar_one()
            == 2
        )
    with pytest.raises(DomainError), db.begin() as c:
        board.read(c, auth, rev, writer, "analysis")
    allowed.remove(reader)
    with pytest.raises(DomainError), db.begin() as c:
        board.read(c, auth, rev, reader, "analysis")
