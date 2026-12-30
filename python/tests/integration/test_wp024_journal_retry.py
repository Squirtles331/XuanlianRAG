"""WP-024 在专用 PostgreSQL 夹具上核对手动重试和根运行恢复。

只使用每个测试独立的合成主体、发布和授权。通过 M09 的公开操作创建、
取消与重试，直接查询仅限 M06 自己登记的详情。
"""

from copy import copy
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.runtime.agent_registry.service import AgentRegistry
from industrial_ai.runtime.agent_runtime.journal import AgentJournal
from industrial_ai.runtime.task_engine.contracts import ControlRun
from industrial_ai.runtime.task_engine.leases import Output
from industrial_ai.runtime.task_engine.service import TaskService
from industrial_ai.runtime.task_engine.worker import WorkerRuntime
from tests.integration.test_wp022_journal import _create
from tests.integration.test_wp022_journal import setup_task as setup_task

pytestmark = pytest.mark.integration
_CANCEL = ControlRun(expected_revision=2)
_RETRY = ControlRun(expected_revision=3)


def _registered(setup_task, *, with_session=True):
    """创建已登记的独立运行，按测试需要绑定真实会话。

    预算只授权一个固定引用，重试时不能由调用方重新指定。
    """
    fx, svc, req = setup_task
    journal = AgentJournal(fx.engine, fx.access, fx.service)
    budget = uuid4()
    fx.grant(budget)
    session = (
        journal.open_session(req.agent_id, req.purpose, req.release_id, req.deadline)
        if with_session
        else None
    )
    ctx = _create(fx, svc, req, journal, budget, session)
    return journal, ctx, session


def _new_request(fx):
    """用独立验签和追踪标识装配后续手动重试请求。

    对同一主体也不复用首次创建时的请求对象，检验不同请求的追踪边界。
    """
    access = fx.authenticate(fx.engine, fx.jti, uuid4())
    registry = AgentRegistry(
        fx.engine, access, frozenset(), releases=GovernedReleases(fx.engine, access)
    )
    journal = AgentJournal(fx.engine, access, registry)
    service = TaskService(fx.engine, access, registry=registry, retry_registration=journal.retry)
    return access, journal, service


def _details(fx):
    """查询合成租户内已提交的登记，用于检查回滚和重复提交。

    不从任务表推断智能体登记状态。
    """
    with fx.engine.connect() as conn:
        return {
            row["run_id"]: dict(row)
            for row in conn.execute(
                text("SELECT * FROM agent_run_detail WHERE tenant_id=:tenant"),
                {"tenant": fx.tenant},
            ).mappings()
        }


@pytest.mark.parametrize("with_session", [True, False])
def test_retry_preserves_scope_and_changes_trace_once(setup_task, with_session):
    """取消后手动重试产生新的根运行，保留会话、预算、授权输入和固定发布。

    同一命令重放没有第二条登记，旧运行仍以原追踪标识恢复。
    """
    fx, svc, req = setup_task
    original, ctx, session = _registered(setup_task, with_session=with_session)
    assert original.context(ctx.run_id, ctx.deadline, ctx.trace_id) == ctx
    svc.control(ctx.run_id, "cancel", _CANCEL, "stop")
    access, journal, service = _new_request(fx)
    accepted = service.control(ctx.run_id, "retry", _RETRY, "again")
    assert service.control(ctx.run_id, "retry", _RETRY, "again") == accepted
    run = UUID(accepted["run_id"])
    info = service.get_run(run)
    assert run != ctx.run_id and info["retry_of"] == str(ctx.run_id)
    assert UUID(info["trace_id"]) == access.trace_id != ctx.trace_id
    restored = journal.context(
        run, datetime.fromisoformat(info["deadline"]), UUID(info["trace_id"])
    )
    assert restored == ctx.model_copy(
        update={"run_id": run, "root_run_id": run, "trace_id": access.trace_id}
    )
    assert journal.context(ctx.run_id, ctx.deadline, ctx.trace_id) == ctx
    detail, loaded_session = journal.load(restored)
    assert loaded_session == session and detail.input_ref == req.input_ref
    assert detail.result_ref is None and restored.budget_ref == ctx.budget_ref
    records = _details(fx)
    assert set(records) == {ctx.run_id, run}
    assert records[run] == {**records[ctx.run_id], "run_id": run, "trace_id": access.trace_id}


def test_retry_rolls_back_registration_and_can_repeat_same_key(setup_task):
    """在复制成功后触发领域错误，验证重试命令与详情都回滚。

    使用相同幂等键恢复执行应只得到一次新的登记。
    """
    fx, svc, _ = setup_task
    journal, ctx, _ = _registered(setup_task)
    svc.control(ctx.run_id, "cancel", _CANCEL, "stop")
    attempted = []

    def _fail(conn, access, prior, new_run):
        """确认复制在外层事务内可见后中断命令。

        不在生产逻辑埋入测试开关，不改变数据库约束。
        """
        journal.retry(conn, access, prior, new_run)
        attempted.append(new_run)
        assert (
            conn.scalar(
                text("SELECT budget_ref FROM agent_run_detail WHERE run_id=:id"), {"id": new_run}
            )
            == ctx.budget_ref
        )
        raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "合成事务中断")

    broken = TaskService(fx.engine, fx.access, registry=fx.service, retry_registration=_fail)
    with pytest.raises(DomainError) as err:
        broken.control(ctx.run_id, "retry", _RETRY, "again")
    assert err.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert len(attempted) == 1 and set(_details(fx)) == {ctx.run_id}
    assert svc.list_tasks(None, 10)["items"] == [svc.get_run(ctx.run_id)]
    _, _, service = _new_request(fx)
    new = UUID(service.control(ctx.run_id, "retry", _RETRY, "again")["run_id"])
    assert set(_details(fx)) == {ctx.run_id, new} and new not in attempted


@pytest.mark.parametrize("denied", ["budget", "input", "release", "expired", "version"])
def test_retry_and_restore_recheck_resources(setup_task, denied):
    """重试和恢复各自检查实时授权、固定发布、会话有效期和会话版本。

    即使没有新调用发生，所有失败都禁止生成可调度的替代运行。
    """
    fx, svc, req = setup_task
    journal, ctx, session = _registered(setup_task)
    svc.control(ctx.run_id, "cancel", _CANCEL, "stop")
    if denied == "budget":
        fx.remove(ctx.budget_ref)
    elif denied == "input":
        fx.remove(req.input_ref)
    elif denied == "release":
        fx.m04.revoke(req.release_id)
    else:
        with fx.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE agent_session SET expires_at=:expires, version=:version "
                    "WHERE tenant_id=:tenant AND session_id=:session"
                ),
                {
                    "tenant": fx.tenant,
                    "session": session.session_id,
                    "expires": datetime.now(UTC) if denied == "expired" else session.expires_at,
                    "version": 2 if denied == "version" else 1,
                },
            )
    with pytest.raises(DomainError) as restore:
        journal.context(ctx.run_id, ctx.deadline, ctx.trace_id)
    _, _, service = _new_request(fx)
    with pytest.raises(DomainError) as retry:
        service.control(ctx.run_id, "retry", _RETRY, "again")
    assert retry.value.code == restore.value.code
    assert retry.value.code in (ErrorCode.ACL_DENIED, ErrorCode.VERSION_CONFLICT, ErrorCode.REVOKED)
    assert set(_details(fx)) == {ctx.run_id}


def test_no_detail_keeps_ordinary_task_compatible(setup_task):
    """纯任务引擎运行可重试，但不会因此取得智能体运行上下文。

    原始运行与新运行均没有登记，读取依然拒绝。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "plain")["run_id"])
    svc.control(run, "cancel", _CANCEL, "stop")
    access, journal, service = _new_request(fx)
    other = UUID(service.control(run, "retry", _RETRY, "again")["run_id"])
    assert service.get_run(other)["retry_of"] == str(run)
    assert not _details(fx)
    with pytest.raises(DomainError) as err:
        journal.context(other, req.deadline, access.trace_id)
    assert err.value.code == ErrorCode.ACL_DENIED


def test_context_rejects_wrong_identity_trace_or_time(setup_task):
    """不以知晓运行标识为授权，拒绝不同主体、伪造追踪和无效期限。

    使用另一份合法的同项目授权，证明主体隔离独立于项目权限。
    """
    fx, _, _ = setup_task
    journal, ctx, _ = _registered(setup_task)
    other = copy(fx)
    other.actor, other.jti = uuid4(), uuid4().hex
    other.grant(fx.project)
    access, foreign, _ = _new_request(other)
    with pytest.raises(DomainError) as err:
        foreign.context(ctx.run_id, ctx.deadline, ctx.trace_id)
    assert err.value.code == ErrorCode.ACL_DENIED
    with fx.engine.begin() as conn, pytest.raises(DomainError) as err:
        journal.retry(conn, access, ctx.run_id, uuid4())
    assert err.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(DomainError) as err:
        journal.load(ctx.model_copy(update={"trace_id": uuid4()}))
    assert err.value.code == ErrorCode.ACL_DENIED
    overflow = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=8)))
    for deadline, trace, code in (
        (ctx.deadline, uuid4(), ErrorCode.ACL_DENIED),
        (ctx.deadline, str(ctx.trace_id), ErrorCode.MODEL_SCHEMA_INVALID),
        (ctx.deadline.replace(tzinfo=None), ctx.trace_id, ErrorCode.MODEL_SCHEMA_INVALID),
        (ctx.deadline.isoformat(), ctx.trace_id, ErrorCode.MODEL_SCHEMA_INVALID),
        (overflow, ctx.trace_id, ErrorCode.MODEL_SCHEMA_INVALID),
        (datetime.now(UTC) - timedelta(seconds=1), ctx.trace_id, ErrorCode.DEADLINE_EXCEEDED),
    ):
        with pytest.raises(DomainError) as err:
            journal.context(ctx.run_id, deadline, trace)
        assert err.value.code == code


def test_recovery_lock_timeout_fails_closed(setup_task):
    """用另一条连接临时锁定本例的明细，验证恢复时不会跳过锁或返回旧值。

    锁等待失败应映射为可重试的依赖故障。释放行锁后凭原追踪可以重新恢复。
    """
    fx, _, _ = setup_task
    journal, ctx, _ = _registered(setup_task)

    def _limit_wait(conn):
        """仅对下一次恢复事务设定较短锁等待上限。

        不改变共享测试库的全局超时配置或其他连接。
        """
        conn.exec_driver_sql("SET LOCAL lock_timeout='100ms'")

    with fx.engine.begin() as writer:
        writer.execute(
            text("SELECT run_id FROM agent_run_detail WHERE run_id=:run FOR UPDATE"),
            {"run": ctx.run_id},
        )
        event.listen(fx.engine, "begin", _limit_wait, once=True)
        with pytest.raises(DomainError) as err:
            journal.context(ctx.run_id, ctx.deadline, ctx.trace_id)
        assert err.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE and err.value.retryable
    assert journal.context(ctx.run_id, ctx.deadline, ctx.trace_id) == ctx


def test_existing_result_never_copied_and_recovery_rechecks_read(setup_task):
    """结果回执经真实租约提交后不可复制到另一运行。

    结果撤权后恢复上下文也必须失败，不能只校验输入权限。
    """
    fx, svc, _ = setup_task
    journal, ctx, _ = _registered(setup_task)
    worker = WorkerRuntime(svc)
    lease = worker.claim(ctx.run_id, "fixture", 60)
    result = Output(ref=uuid4(), digest="a" * 64)
    fx.grant(result.ref)
    worker.complete(lease, result, record=journal.complete)
    assert journal.context(ctx.run_id, ctx.deadline, ctx.trace_id) == ctx
    with pytest.raises(DomainError) as err, fx.engine.begin() as conn:
        journal.retry(conn, fx.access, ctx.run_id, uuid4())
    assert err.value.code == ErrorCode.VERSION_CONFLICT
    fx.remove(result.ref)
    with pytest.raises(DomainError) as err:
        journal.context(ctx.run_id, ctx.deadline, ctx.trace_id)
    assert err.value.code == ErrorCode.ACL_DENIED
    assert set(_details(fx)) == {ctx.run_id}
