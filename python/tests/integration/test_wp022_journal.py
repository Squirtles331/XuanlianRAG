"""WP-022 PostgreSQL 会话隔离与运行详情事务测试。

复用已批准的本地合成发布，测试 M06 的登记和 M09 的权威提交是否一致。
"""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.agent_runtime.contracts import RunContext
from industrial_ai.runtime.agent_runtime.journal import AgentJournal
from industrial_ai.runtime.task_engine.leases import Output
from industrial_ai.runtime.task_engine.worker import WorkerRuntime
from tests.integration.test_wp020_tasks import setup_task as setup_task

pytestmark = pytest.mark.integration


def _create(fx, svc, req, journal, budget, session, key="registered"):
    """仅从带签名上下文发起任务，登记回调由可信服务装配。

    任务幂等键也需要覆盖预算及会话，不能靠更换版本获得第二次执行。
    """
    registration = journal.registration(budget, session)
    accepted = svc.create(
        req, key, registration=registration, registration_digest=registration.digest
    )
    run = UUID(accepted["run_id"])
    return RunContext(
        principal=fx.access.principal,
        project_id=fx.project,
        agent_id=req.agent_id,
        root_run_id=run,
        run_id=run,
        parent_run_id=None,
        release_id=req.release_id,
        trace_id=fx.access.trace_id,
        budget_ref=budget,
        deadline=req.deadline,
        purpose=req.purpose,
        session_id=session.session_id if session else None,
    )


def test_commit_and_revoke_session_and_output(setup_task):
    """同一会话下绑定运行，确认输出引用只随有效租约提交一次。

    运行详情不保存业务正文，输出撤权、会话过期和版本改变都必须阻止读取。
    """
    fx, svc, req = setup_task
    journal = AgentJournal(fx.engine, fx.access, fx.service)
    session = journal.open_session(req.agent_id, req.purpose, req.release_id, req.deadline)
    budget = uuid4()
    fx.grant(budget)
    ctx = _create(fx, svc, req, journal, budget, session)
    assert _create(fx, svc, req, journal, budget, session) == ctx
    assert journal.load(ctx)[1] == session
    with pytest.raises(DomainError) as err:
        _create(fx, svc, req, journal, budget, None)
    assert err.value.code == ErrorCode.VERSION_CONFLICT
    for update in ({"session_id": None}, {"project_id": uuid4()}, {"budget_ref": uuid4()}):
        with pytest.raises(DomainError):
            journal.load(ctx.model_copy(update=update))
    worker = WorkerRuntime(svc)
    lease = worker.claim(ctx.run_id, "local", 60)
    output = Output(ref=uuid4(), digest="c" * 64)
    fx.grant(output.ref)
    worker.complete(lease, output, record=journal.complete)
    assert journal.load(ctx)[0].result_ref == svc.checkpoint(ctx.run_id).output_ref == output.ref
    fx.remove(output.ref)
    with pytest.raises(DomainError):
        journal.load(ctx)
    fx.grant(output.ref)
    with fx.engine.begin() as conn:
        conn.execute(
            text("UPDATE agent_session SET expires_at=clock_timestamp() WHERE session_id=:id"),
            {"id": session.session_id},
        )
    with pytest.raises(DomainError):
        journal.load(ctx)
    with pytest.raises(DomainError):
        journal.open_session(req.agent_id, req.purpose, req.release_id, datetime.now(UTC))


@pytest.mark.security
@pytest.mark.parametrize("change", ["budget", "expired", "version", "digest", "missing"])
def test_registration_replay_requires_live_scope(setup_task, change):
    """已提交的任务回执不能代替实时预算授权、会话或可信登记。

    每次只更改一项前提，验证旧请求被拒绝且没有产生第二笔任务。
    """
    fx, svc, req = setup_task
    journal = AgentJournal(fx.engine, fx.access, fx.service)
    session = journal.open_session(req.agent_id, req.purpose, req.release_id, req.deadline)
    budget = uuid4()
    fx.grant(budget)
    original = _create(fx, svc, req, journal, budget, session)
    registration = journal.registration(budget, session)
    expected = ErrorCode.ACL_DENIED
    if change == "budget":
        fx.remove(budget)
    elif change in {"version", "expired"}:
        if change == "version":
            expected = ErrorCode.VERSION_CONFLICT
        statement = (
            "UPDATE agent_session SET version=version+1 WHERE session_id=:id"
            if change == "version"
            else "UPDATE agent_session SET expires_at=clock_timestamp() WHERE session_id=:id"
        )
        with fx.engine.begin() as conn:
            conn.execute(text(statement), {"id": session.session_id})
    else:
        expected = ErrorCode.MODEL_SCHEMA_INVALID
    with pytest.raises(DomainError) as denied:
        svc.create(
            req,
            "registered",
            registration=None if change == "missing" else registration,
            registration_digest="0" * 64 if change == "digest" else registration.digest,
        )
    assert denied.value.code == expected
    with fx.engine.connect() as conn:
        rows = conn.scalars(
            text("SELECT run_id FROM agent_run_detail WHERE tenant_id=:tenant"),
            {"tenant": fx.tenant},
        ).all()
        assert rows == [original.run_id]
        assert (
            conn.scalar(
                text("SELECT count(*) FROM task WHERE tenant_id=:tenant"), {"tenant": fx.tenant}
            )
            == 1
        )


def test_cross_agent_and_missing_budget_rollback(setup_task):
    """跨智能体会话或未授权预算不得留下任务、事件、投递记录和其他运行详情。

    运行时撤销预算引用后连最终状态和输出也要回滚。
    """
    fx, svc, req = setup_task
    journal = AgentJournal(fx.engine, fx.access, fx.service)
    session = journal.open_session(req.agent_id, req.purpose, req.release_id, req.deadline)
    budget = uuid4()
    with pytest.raises(DomainError):
        _create(fx, svc, req, journal, budget, session)
    fx.grant(budget)
    with pytest.raises(DomainError):
        _create(fx, svc, req, journal, budget, session.model_copy(update={"agent_id": uuid4()}))
    with fx.engine.connect() as conn:
        for table in ("task", "task_run", "agent_run_detail", "task_event", "outbox_event"):
            count = conn.scalar(
                text(f"SELECT count(*) FROM {table} WHERE tenant_id=:tenant"), {"tenant": fx.tenant}
            )
            assert count == 0
    ctx = _create(fx, svc, req, journal, budget, None)
    worker = WorkerRuntime(svc)
    lease = worker.claim(ctx.run_id, "local", 60)
    output = Output(ref=uuid4(), digest="d" * 64)
    fx.grant(output.ref)
    fx.remove(budget)
    with pytest.raises(DomainError):
        worker.complete(lease, output, record=journal.complete)
    assert svc.get_run(ctx.run_id)["status"] == "running"
    assert svc.checkpoint(ctx.run_id).output_ref is None
    fx.grant(budget)
    assert journal.load(ctx)[0].result_ref is None
