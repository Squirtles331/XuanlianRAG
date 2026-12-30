"""TC-021-RECOVERY-1 的进程故障、数据库短断、重复领取与取消演练。

仅操作显式指定的本地隔离测试库。只停止此文件创建的子进程及当前事务持有的连接。
"""

import hmac
import json
import multiprocessing
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.security.identity import IdentityVerifier
from industrial_ai.platform.security.pg_access import PgAccess
from industrial_ai.runtime.agent_registry.service import AgentRegistry
from industrial_ai.runtime.task_engine.contracts import ControlRun
from industrial_ai.runtime.task_engine.leases import Lease, Output
from industrial_ai.runtime.task_engine.service import TaskService
from industrial_ai.runtime.task_engine.worker import WorkerRuntime
from tests.integration.test_wp020_tasks import setup_task as setup_task

pytestmark = [pytest.mark.integration, pytest.mark.recovery]


def _local_url():
    """只允许当前隔离测试实例的显式回环地址。

    子进程独立执行同一检查，避免驱动通过附加连接参数切换目标。
    """
    url = make_url(os.environ["INDUSTRIAL_TEST_PG_URL"])
    if (
        url.drivername != "postgresql+psycopg"
        or url.host not in {"127.0.0.1", "localhost", "::1"}
        or {"host", "hostaddr", "service"}.intersection(url.query)
        or not url.database
        or (url.database != "wp019" and "test" not in url.database)
    ):
        raise RuntimeError("故障演练需要独占的本地 PostgreSQL 测试库")
    return url


@pytest.fixture(scope="module", autouse=True)
def local_recovery_database():
    """先核对目标，再允许任务夹具创建数据。

    不在未指定隔离库时回退到默认连接或跳过故障注入。
    """
    return _local_url()


def _claim_in_child(channel):
    """在独立进程校验签名并领取租约，向父进程交回已经提交的令牌。

    不继承引擎、连接或认证对象。只经本次私有管道传递合成声明和租约。
    """
    try:
        run, project, trace, secret, claims, signature = channel.recv()
        engine = create_engine(_local_url())
        try:
            access = PgAccess.authenticate(
                engine,
                verifier=IdentityVerifier("test", "agents", {"test": secret}),
                claims=claims,
                signature=signature,
                kid="test",
                tenant_id=UUID(claims["tenant"]),
                project_id=project,
                trace_id=trace,
            )
            registry = AgentRegistry(
                engine,
                access,
                frozenset({"registered_qa"}),
                releases=GovernedReleases(engine, access),
            )
            runtime = WorkerRuntime(TaskService(engine, access, registry=registry))
            channel.send(("claimed", runtime.claim(run, "worker1", 30)))
            # 保持进程存活，父进程确认提交已可见之后才触发非正常退出。
            # 不能让正常返回和 finally 清理替代进程突然消失的情形。
            channel.recv()
        finally:
            engine.dispose()
    except Exception as exc:
        # 子进程绝不把签名、原声明、连接配置或数据库参数写入异常日志。
        channel.send(("failed", type(exc).__name__))
    finally:
        channel.close()


def _attempts(fx, run):
    """按租户和运行查询真实尝试，排除其他并发测试的数据。

    使用独立连接读取，调用方只能观察到已提交的状态。
    """
    with fx.engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT a.id,a.attempt_no,a.fence,a.status FROM step_attempt a "
                "JOIN step_run s ON s.tenant_id=a.tenant_id AND s.id=a.step_id "
                "WHERE s.tenant_id=:tenant AND s.run_id=:run ORDER BY a.attempt_no"
            ),
            {"tenant": fx.tenant, "run": run},
        ).all()


def _interrupt_after_claim(fx, run):
    """只终止自己发起的、完成领取但尚未提交结果的进程。

    子进程接收临时合成签名材料，命令行和进程名均不含凭据。
    """
    claims = {
        "iss": "test",
        "aud": "agents",
        "tenant": str(fx.tenant),
        "sub": str(fx.actor),
        "exp": fx.expiry.timestamp(),
        "roles": ["admin"],
        "policy_revision": 1,
        "jti": fx.jti,
    }
    signature = hmac.new(
        fx.secret.encode(), repr(sorted(claims.items())).encode(), "sha256"
    ).hexdigest()
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    worker = context.Process(target=_claim_in_child, args=(child,), daemon=True)
    worker.start()
    child.close()
    try:
        parent.send((run, fx.project, fx.access.trace_id, fx.secret, claims, signature))
        assert parent.poll(30), "子进程未在时限内返回领取结果"
        state, lease = parent.recv()
        assert state == "claimed", lease
        assert isinstance(lease, Lease) and lease.run_id == run
        assert _attempts(fx, run) == [(lease.attempt_id, 1, lease.fence, "running")]
        assert worker.is_alive()
        worker.kill()
        worker.join(timeout=10)
        assert not worker.is_alive() and worker.exitcode not in {None, 0}
        return lease
    finally:
        if worker.is_alive():
            worker.kill()
            worker.join(timeout=10)
        parent.close()
        worker.close()


def _expire(fx, lease):
    """仅调整指定租户当前租约的数据库时钟边界。

    先核对令牌与运行中的尝试，过期后的转换完全交给真实恢复逻辑处理。
    """
    with fx.engine.begin() as conn:
        result = conn.execute(
            text(
                "UPDATE step_attempt SET lease_expires=clock_timestamp()-interval '1 second' "
                "WHERE tenant_id=:tenant AND id=:attempt AND step_id=:step "
                "AND fence=:fence AND status='running' RETURNING id"
            ),
            dict(tenant=fx.tenant, attempt=lease.attempt_id, step=lease.step_id, fence=lease.fence),
        )
        assert result.scalar_one() == lease.attempt_id


def _output(fx):
    """先授予当前项目对合成输出的权限。

    使用随机受控引用，避免将授权失败误判成旧栅栏拒绝。
    """
    ref = uuid4()
    fx.grant(ref)
    return Output(ref=ref, digest="b" * 64)


def _events(fx, run):
    """读取同一根运行的已提交事件。

    断言序号无缝递增，同时核实失败事务未留下状态事件。
    """
    with fx.engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT seq,event_type,sanitized_data FROM task_event "
                "WHERE tenant_id=:tenant AND root_run_id=:run ORDER BY seq"
            ),
            {"tenant": fx.tenant, "run": run},
        ).all()
    assert [row.seq for row in rows] == list(range(1, len(rows) + 1))
    return [(row.event_type, json.loads(row.sanitized_data)["status"]) for row in rows]


def test_tc021_kill_and_reclaim_rejects_old_fence(setup_task):
    """杀死真实工作进程后，新尝试取得更高栅栏并提交唯一有效结果。

    既不提前抢占有效租约，也不接受旧令牌在重领前后或终态后的迟到输出。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "worker-crash")["run_id"])
    runtime = WorkerRuntime(svc)
    stale = _interrupt_after_claim(fx, run)
    assert runtime.claim(run, "worker2", 30) is None
    assert not runtime.recover(run)
    _expire(fx, stale)
    wrong = _output(fx)
    with pytest.raises(DomainError) as expired:
        runtime.complete(stale, wrong)
    assert expired.value.code == ErrorCode.STALE_FENCE
    assert runtime.recover(run)
    lease = runtime.claim(run, "worker2", 30)
    assert isinstance(lease, Lease) and lease.attempt_id != stale.attempt_id
    assert lease.attempt_no == 2 and lease.fence > stale.fence
    with pytest.raises(DomainError) as superseded:
        runtime.complete(stale, wrong)
    assert superseded.value.code == ErrorCode.STALE_FENCE
    output = _output(fx)
    runtime.complete(lease, output)
    with pytest.raises(DomainError) as late:
        runtime.complete(stale, wrong)
    assert late.value.code == ErrorCode.STALE_FENCE
    assert svc.get_run(run)["status"] == "succeeded"
    assert svc.checkpoint(run).output_ref == output.ref
    assert [row.status for row in _attempts(fx, run)] == ["expired", "committed"]
    assert _events(fx, run).count(("run.state", "succeeded")) == 1


def test_tc021_db_disconnect_during_claim_rolls_back(setup_task):
    """在写入尝试后断开当前事务的真实数据库连接，验证权威状态整体回滚。

    只使用本任务独占连接实时读取的 PID，另一连接负责停止并确认该后端退出。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "db-disconnect")["run_id"])
    runtime = WorkerRuntime(svc)
    before = svc.get_run(run)
    events = _events(fx, run)
    interrupted = []
    control = create_engine(_local_url())

    def _disconnect(conn, cursor, statement, params, context, many):
        """在当前连接执行插入之后、事务提交之前注入一次断连。

        不扫描其他连接，也不从数据库会话列表选择目标。
        """
        if interrupted or "insert into step_attempt" not in " ".join(statement.lower().split()):
            return
        pid = conn.connection.driver_connection.info.backend_pid
        assert pid == cursor.connection.info.backend_pid and pid > 0
        with control.connect() as admin:
            assert admin.scalar(text("SELECT pg_backend_pid()")) != pid
            assert admin.scalar(text("SELECT pg_terminate_backend(:pid, 5000)"), {"pid": pid})
        interrupted.append(pid)

    event.listen(fx.engine, "after_cursor_execute", _disconnect)
    try:
        with pytest.raises(DomainError) as failed:
            runtime.claim(run, "worker1", 30)
    finally:
        event.remove(fx.engine, "after_cursor_execute", _disconnect)
        control.dispose()
    assert failed.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert len(interrupted) == 1
    with fx.engine.connect() as conn:
        assert conn.scalar(text("SELECT pg_backend_pid()")) != interrupted[0]
    assert svc.get_run(run) == before and _events(fx, run) == events
    assert not _attempts(fx, run)
    lease = runtime.claim(run, "worker2", 30)
    assert lease.attempt_no == 1
    runtime.complete(lease, _output(fx))
    assert [row.status for row in _attempts(fx, run)] == ["committed"]


def test_tc021_duplicate_parallel_claims_have_one_winner(setup_task):
    """两次并发投递只能创建一个有权提交的尝试。

    同一批领取在不同线程和独立数据库事务中执行。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "duplicate-claim")["run_id"])
    ready = Barrier(2, timeout=10)

    def _claim(owner):
        """在同一屏障处释放两次领取。

        两个进程角色共享任务标识，各自使用独立事务。
        """
        ready.wait()
        return WorkerRuntime(svc).claim(run, owner, 30)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(_claim, ("worker1", "worker2")))
    assert results.count(None) == 1
    lease = next(item for item in results if item is not None)
    assert _attempts(fx, run) == [(lease.attempt_id, 1, lease.fence, "running")]
    WorkerRuntime(svc).complete(lease, _output(fx))
    assert [row.status for row in _attempts(fx, run)] == ["committed"]
    assert _events(fx, run).count(("run.state", "succeeded")) == 1


def test_tc021_cancel_fences_recovery_and_late_output(setup_task):
    """已请求取消的任务恢复时结束运行，不再向新工作进程发放执行权。

    迟到输出即使已获授权，也不能替代已处理的取消决定。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "cancel-crash")["run_id"])
    runtime = WorkerRuntime(svc)
    lease = runtime.claim(run, "worker1", 30)
    version = svc.get_run(run)["row_version"]
    stopped = svc.control(run, "cancel", ControlRun(expected_revision=version), "cancel")
    assert stopped["status"] == "cancel_requested"
    assert runtime.recover(run)
    assert svc.get_run(run)["status"] == "cancelled"
    with pytest.raises(DomainError) as failed:
        runtime.complete(lease, _output(fx))
    assert failed.value.code == ErrorCode.STALE_FENCE
    assert not runtime.recover(run)
    assert [row.status for row in _attempts(fx, run)] == ["cancelled"]
    assert svc.checkpoint(run).output_ref is None
    assert _events(fx, run).count(("run.state", "cancelled")) == 1
