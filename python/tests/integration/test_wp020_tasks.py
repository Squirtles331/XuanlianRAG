"""WP-020 运行权威与 PostgreSQL 事务测试。

使用 M05 合成租户和真实 M04 发布、PG 约束。只登记任务，不调用模型或外部执行器。
"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.persistence.models import RunStatus
from industrial_ai.infrastructure.persistence.uow import RunStateCAS
from industrial_ai.runtime.task_engine.contracts import ControlRun, CreateTask
from industrial_ai.runtime.task_engine.service import TaskService
from tests.integration.test_wp019_registry import _RegistryFixture, _revision

pytestmark = pytest.mark.integration


@pytest.fixture()
def setup_task():
    """构造已签名且可访问发布、项目及输入的独立上下文。

    依赖均使用本轮创建的虚构记录，数据库须由测试环境显式指定。
    """
    dsn = os.getenv("INDUSTRIAL_TEST_PG_URL")
    if not dsn:
        pytest.skip("缺少显式测试数据库")
    db = create_engine(dsn)
    try:
        fx = _RegistryFixture(db)
        fx.dependencies()
        agent = fx.agent("task-agent")
        release = fx.release(agent, _revision())
        source = uuid4()
        fx.grant(source)
        body = CreateTask(
            agent_id=agent,
            release_id=release,
            purpose="fixture",
            input_ref=source,
            input_digest="1" * 64,
            deadline=datetime.now(UTC) + timedelta(minutes=10),
        )
        yield fx, TaskService(db, fx.access, registry=fx.service), body
    finally:
        db.dispose()


def _query(fx, sql):
    """只查询专有测试租户下的运行记录。

    SQL 固定在测试源码中，无任何用户输入参与拼接。
    """
    with fx.engine.begin() as conn:
        return conn.execute(text(sql), {"t": fx.tenant}).mappings().all()


def test_create_concurrently_replay_and_event_sequence(setup_task):
    """高并发同键只产生一套任务、运行、检查点、事件和投递。

    切换输入触发冲突，撤销真实访问权后同键不得重放。
    """
    fx, svc, req = setup_task
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: svc.create(req, "one-key"), range(6)))
    assert results.count(results[0]) == 6
    run = UUID(results[0]["run_id"])
    assert svc.get_run(run)["status"] == "queued"
    with Session(fx.engine) as db, db.begin():
        assert not RunStateCAS.transition(db, run, RunStatus.QUEUED, RunStatus.RUNNING)
    assert svc.list_tasks(None, 10)["items"] == [svc.get_run(run)]
    steps = svc.list_steps(run, None, 10)["items"]
    assert len(steps) == 1 and steps[0]["status"] == "ready" and steps[0]["attempts"] == 0
    assert svc.list_children(run, None, 10)["items"] == []
    for table in (
        "task",
        "task_run",
        "step_run",
        "task_checkpoint",
        "task_command",
        "outbox_event",
        "outbox_delivery",
    ):
        records = _query(fx, f"SELECT * FROM {table} WHERE tenant_id=:t")
        assert len(records) == 1
        assert "one-key" not in repr(records)
    checkpoint = svc.checkpoint(run)
    assert checkpoint.input_digest == req.input_digest and checkpoint.release_id == req.release_id
    events = _query(fx, "SELECT * FROM task_event WHERE tenant_id=:t ORDER BY seq")
    assert [e["seq"] for e in events] == [1, 2, 3]
    assert [e["event_type"] for e in events] == ["run.state", "step.state", "run.state"]
    assert all(e["trace_id"] == str(fx.access.trace_id) for e in events)
    assert str(req.input_ref) not in repr(events) and req.input_digest not in repr(events)
    with pytest.raises(DomainError) as error:
        svc.create(req.model_copy(update={"input_digest": "2" * 64}), "one-key")
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    fx.remove(req.input_ref)
    with pytest.raises(DomainError) as error:
        svc.create(req, "one-key")
    assert error.value.code == ErrorCode.ACL_DENIED
    assert svc.list_tasks(None, 10)["items"] == []


@pytest.mark.parametrize("broken", ["null", "[]", '{"run_id":"other"}'])
def test_malformed_task_receipt_never_grants_replay(setup_task, broken):
    """命令记录和运行关联不一致时拒绝重放。

    只损坏本次合成任务的历史响应，不得重建任务或二次派发。
    """
    fx, svc, req = setup_task
    accepted = svc.create(req, "receipt")
    with fx.engine.begin() as conn:
        conn.execute(
            text("UPDATE task_command SET response=CAST(:bad AS jsonb) WHERE tenant_id=:t"),
            {"t": fx.tenant, "bad": broken},
        )
    with pytest.raises(DomainError) as denied:
        svc.create(req, "receipt")
    assert denied.value.code == ErrorCode.RECOVERY_REQUIRED
    assert [str(row["id"]) for row in _query(fx, "SELECT id FROM task_run WHERE tenant_id=:t")] == [
        accepted["run_id"]
    ]
    assert len(_query(fx, "SELECT id FROM outbox_event WHERE tenant_id=:t")) == 1


def test_cas_pause_resume_cancel_and_immutable_terminal(setup_task):
    """两个调度者争抢同一版本只成功一个，客户端不能复活旧终态。

    控制动作只使用客户端看到的版本，恢复后重复的旧命令不能重复投递。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "create")["run_id"])
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(svc.transition, run, 2, RunStatus.RUNNING) for _ in range(2)]
    failures = [x.exception() for x in jobs if x.exception()]
    assert len(failures) == 1 and failures[0].code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(DomainError):
        svc.control(run, "pause", ControlRun(expected_revision=2), "stale")
    pause = ControlRun(expected_revision=3)
    assert svc.control(run, "pause", pause, "pause")["status"] == "paused"
    resume = ControlRun(expected_revision=4)
    result = svc.control(run, "resume", resume, "resume")
    assert result["status"] == "queued" and result == svc.control(run, "resume", resume, "resume")
    assert len(_query(fx, "SELECT id FROM outbox_event WHERE tenant_id=:t")) == 2
    cancelled = svc.control(run, "cancel", ControlRun(expected_revision=5), "stop")
    assert cancelled["status"] == "cancelled" and cancelled["terminal_at"]
    assert svc.list_steps(run, None, 1)["items"][0]["status"] == "cancelled"
    for status in RunStatus:
        with pytest.raises(DomainError):
            svc.transition(run, 6, status)
    retry = ControlRun(expected_revision=6)
    ids = svc.control(run, "retry", retry, "again")
    assert ids == svc.control(run, "retry", retry, "again")
    other = UUID(ids["run_id"])
    assert other != run and svc.get_run(other)["retry_of"] == str(run)
    assert svc.get_run(run) == cancelled
    assert svc.list_tasks(None, 10)["items"] == [svc.get_run(other)]
    with pytest.raises(DomainError):
        svc.control(run, "retry", retry, "other-command")
    assert svc.checkpoint(other) == svc.checkpoint(run)
    assert len(_query(fx, "SELECT id FROM task WHERE tenant_id=:t")) == 1
    assert len(_query(fx, "SELECT id FROM task_run WHERE tenant_id=:t")) == 2


@pytest.mark.parametrize(
    "table", ["task_event", "outbox_delivery", "task_checkpoint", "task_command"]
)
def test_any_persistence_failure_rolls_back(setup_task, table):
    """注入真实 PostgreSQL 写入约束错误，验证各处失败都回滚完整命令。

    只创建临时表，禁止污染共享表结构，恢复后使用同一键重试。
    """
    fx, svc, req = setup_task

    def _fail(conn):
        """只对一次事务施加不能插入记录的临时约束。

        表名来自测试内固定白名单，回滚即恢复公共表解析。
        """
        conn.exec_driver_sql(
            f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL,"
            "CHECK (false)) ON COMMIT DROP"
        )

    event.listen(fx.engine, "begin", _fail, once=True)
    with pytest.raises(DomainError) as error:
        svc.create(req, "atomic")
    assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    for name in (
        "task",
        "task_run",
        "task_event",
        "task_checkpoint",
        "task_command",
        "outbox_event",
    ):
        assert not _query(fx, f"SELECT * FROM {name} WHERE tenant_id=:t")
    assert svc.create(req, "atomic")["task_id"]


def test_http_read_control_and_permission_recheck(setup_task):
    """通过应用入口验证状态投影、分页、撤权和重试的新运行标识。

    代理持有真实验证过的本地签名，外部身份服务未启用。
    """
    fx, svc, req = setup_task
    rid = svc.create(req, "create")["run_id"]
    second = svc.create(req, "second")["run_id"]
    app = create_app(
        Settings(
            _env_file=None, environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]
        ),
        agent_access=fx.authenticate,
    )
    with TestClient(app, headers={"Authorization": "Bearer " + fx.jti}) as client:
        first = client.get("/api/v1/tasks?limit=1").json()
        last = client.get("/api/v1/tasks?limit=1&cursor=" + first["next_cursor"]).json()
        assert {first["items"][0]["run_id"], last["items"][0]["run_id"]} == {rid, second}
        url = "/api/v1/runs/" + rid
        assert client.get(url).json()["row_version"] == 2
        assert client.get(url + "/steps").json()["items"][0]["status"] == "ready"
        assert client.get(url + "/children").json()["items"] == []
        headers = {"Idempotency-Key": "client"}

        def _control(op, version):
            """提交明确动作和当前版本。

            各操作独立分区，重复使用相同客户端键以验证作用域隔离。
            """
            return client.post(url + "/" + op, json={"expected_revision": version}, headers=headers)

        assert _control("pause", 2).status_code == 409
        assert _control("cancel", 2).json()["status"] == "cancelled"
        assert _control("retry", 3).status_code == 202
        fx.remove(req.agent_id)
        assert client.get(url).status_code == 403
        assert _control("retry", 3).status_code == 403
        assert client.get("/api/v1/tasks").json()["items"] == []


def test_no_unchecked_release_or_expired_deadline(setup_task):
    """拒绝超时命令和错误用途，撤销清单后禁止继续启动。

    对不可见运行返回相同的权限错误，避免泄漏其他租户的标识是否存在。
    """
    fx, svc, req = setup_task
    with pytest.raises(DomainError) as error:
        svc.create(
            req.model_copy(update={"deadline": datetime.now(UTC) - timedelta(seconds=1)}), "closed"
        )
    assert error.value.code == ErrorCode.DEADLINE_EXCEEDED
    with pytest.raises(DomainError):
        svc.create(req.model_copy(update={"purpose": "wrong"}), "other")
    with pytest.raises(DomainError) as error:
        svc.get_run(uuid4())
    assert error.value.code == ErrorCode.ACL_DENIED
    run = UUID(svc.create(req, "opened")["run_id"])
    fx.m04.revoke(req.release_id)
    with pytest.raises(DomainError):
        svc.transition(run, 2, RunStatus.RUNNING)
    assert _query(fx, "SELECT status FROM task_run WHERE tenant_id=:t")[0]["status"] == "queued"
    assert svc.list_tasks(None, 10)["items"] == []
    stopped = svc.control(run, "cancel", ControlRun(expected_revision=2), "stop")
    assert stopped["status"] == "cancelled"


def test_cancel_running_does_not_pretend_completion(setup_task):
    """执行中取消只登记意图，禁止以重复命令或重试把在途结果变为终态。

    取消申请之前的过期恢复请求不得覆盖已记录的取消意图。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "run")["run_id"])
    svc.transition(run, 2, RunStatus.RUNNING)
    result = svc.control(run, "cancel", ControlRun(expected_revision=3), "stop")
    assert result["status"] == "cancel_requested" and result["terminal_at"] is None
    for op in ("resume", "cancel", "retry", "pause"):
        with pytest.raises(DomainError):
            svc.control(run, op, ControlRun(expected_revision=4), op)
    assert svc.get_run(run) == result
    assert len(_query(fx, "SELECT * FROM outbox_event WHERE tenant_id=:t")) == 1
