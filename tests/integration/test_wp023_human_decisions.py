"""WP-023 运行待办的 PostgreSQL 事务、并发与 HTTP 验证。

任务、用户、凭证和待确认对象均为本轮构造的虚构数据，不进行正式审核或外部调用。
"""

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.contracts import ControlRun, RunStatus
from industrial_ai.runtime.task_engine.human import HumanActions, HumanDecision, HumanRequest
from industrial_ai.runtime.task_engine.worker import WorkerRuntime
from tests.integration.test_wp020_tasks import _query
from tests.integration.test_wp020_tasks import setup_task as setup_task

pytestmark = pytest.mark.integration


def _waiting(setup_task, *, role="admin", seconds=120):
    """通过真实运行入口进入安全检查点，再由内部发起待办。

    每次发起创建新的运行和对象，不重用其他测试的凭证。
    """
    fx, svc, req = setup_task
    ref = uuid4()
    fx.grant(ref)
    run = UUID(svc.create(req, uuid4().hex)["run_id"])
    svc.transition(run, 2, RunStatus.RUNNING)
    item = HumanRequest(
        subject_ref=ref,
        subject_version=7,
        subject_digest="a" * 64,
        required_role=role,
        allowed_actions=("approve", "reject"),
        expires_at=datetime.now(UTC) + timedelta(seconds=seconds),
    )
    issued = HumanActions(svc).request(run, 3, item)
    data = HumanDecision(
        decision="approve",
        expected_revision=item.subject_version,
        subject_digest=item.subject_digest,
        nonce=issued["nonce"],
    )
    return run, UUID(issued["action_id"]), item, data


def _row(fx):
    """取本例专有租户的唯一待办。

    数据库事实与接口回执分别断言，避免只比较接口返回值。
    """
    (row,) = _query(fx, "SELECT * FROM human_action_request WHERE tenant_id=:t")
    return row


def test_waiting_claim_and_idempotent_approval(setup_task):
    """等待期间不占用工作进程，重复审批只有一次有效决定和一次恢复调度。

    同键异载或异键重放均被拒绝，完整事件序号、审批人和时间来自主库。
    """
    fx, svc, _ = setup_task
    run, ref, item, data = _waiting(setup_task)
    actions = HumanActions(svc)
    assert svc.get_run(run)["status"] == "waiting_human"
    assert WorkerRuntime(svc).claim(run, "worker", 30) is None
    assert not _query(fx, "SELECT * FROM step_attempt WHERE tenant_id=:t")
    assert not actions.expire(run)
    row = _row(fx)
    assert row["state"] == "pending" and row["actor"] is None and row["decision"] is None
    assert row["nonce_hash"] == hashlib.sha256(data.nonce.encode()).hexdigest()
    assert len(row["command_hash"]) == 64 and row["trace_id"] == fx.access.trace_id
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(lambda _: actions.decide(ref, data, "stable-key"), range(4)))
    assert results.count(results[0]) == 4
    assert results[0]["decision"] == "approve" and results[0]["status"] == "queued"
    for key, change in (
        ("other-key", {}),
        ("stable-key", {"decision": "reject"}),
        ("stable-key", {"nonce": "9" * 64}),
    ):
        with pytest.raises(DomainError) as error:
            actions.decide(ref, data.model_copy(update=change), key)
        assert error.value.code == ErrorCode.VERSION_CONFLICT
    row = _row(fx)
    assert row["state"] == "decided" and row["actor"] == fx.actor and row["decision"] == "approve"
    assert row["decided_at"] == datetime.fromisoformat(results[0]["decided_at"])
    assert not actions.list_pending()["items"]
    events = _query(fx, "SELECT * FROM task_event WHERE tenant_id=:t ORDER BY seq")
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert [e["event_type"] for e in events[-4:]] == [
        "run.state",
        "human.waiting",
        "run.state",
        "human.decision",
    ]
    assert str(ref) in events[-1]["sanitized_data"] and str(ref) in events[-3]["sanitized_data"]
    assert item.subject_digest not in repr(events) and str(item.subject_ref) not in repr(events)
    commands = _query(
        fx, "SELECT * FROM task_command WHERE tenant_id=:t AND operation='human.decision'"
    )
    assert len(commands) == 1 and "stable-key" not in repr(commands)
    audits = _query(fx, "SELECT * FROM audit_event WHERE tenant_id=:t")
    assert any(a["action"] == "human.decision" and a["allowed"] for a in audits)
    assert any(a["reason"] == "VERSION_CONFLICT" and not a["allowed"] for a in audits)
    assert data.nonce not in repr((row, events, commands, audits))
    assert len(_query(fx, "SELECT id FROM outbox_event WHERE tenant_id=:t")) == 2
    assert WorkerRuntime(svc).claim(run, "worker", 30) is not None


def test_opposing_decisions_consume_one_nonce(setup_task):
    """两个不同命令并发给出相反结论时只能有一个提交。

    失败者收到版本冲突，运行、回执和持久化决定都反映同一结论。
    """
    fx, svc, _ = setup_task
    run, ref, _, data = _waiting(setup_task)
    actions = HumanActions(svc)
    with ThreadPoolExecutor(2) as pool:
        jobs = [
            pool.submit(actions.decide, ref, data.model_copy(update={"decision": choice}), choice)
            for choice in ("approve", "reject")
        ]
    (failure,) = [job.exception() for job in jobs if job.exception()]
    (success,) = [job.result() for job in jobs if not job.exception()]
    assert isinstance(failure, DomainError) and failure.code == ErrorCode.VERSION_CONFLICT
    assert success["decision"] == _row(fx)["decision"]
    assert success["status"] == svc.get_run(run)["status"]
    assert (
        len(
            _query(
                fx, "SELECT * FROM task_event WHERE tenant_id=:t AND event_type='human.decision'"
            )
        )
        == 1
    )


def test_http_list_decision_and_rejection(setup_task):
    """真实装配入口分页过滤角色，拒绝后结束运行且不给出签核。

    不将明文凭证写入列表和响应，追踪号关联到本次决定审计。
    """
    fx, svc, _ = setup_task
    run, ref, _, data = _waiting(setup_task)
    _, second, _, _ = _waiting(setup_task)
    _waiting(setup_task, role="reviewer")
    app = create_app(
        Settings(
            _env_file=None, environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]
        ),
        agent_access=fx.authenticate,
    )
    url = "/api/v1/human-actions"
    with TestClient(app, headers={"Authorization": "Bearer " + fx.jti}) as client:
        page1 = client.get(url + "?limit=1").json()
        page2 = client.get(url + "?limit=1&cursor=" + page1["next_cursor"]).json()
        entries = page1["items"] + page2["items"]
        assert {x["action_id"] for x in entries} == {str(ref), str(second)}
        assert page2["next_cursor"] is None and "nonce" not in repr(entries)
        path = url + f"/{ref}/decisions"
        headers = {"Idempotency-Key": "decision-1"}
        payload = {**data.model_dump(), "nonce": data.nonce, "decision": "reject"}
        response = client.post(path, headers=headers, json=payload)
        assert response.status_code == 200 and data.nonce not in response.text
        assert response.json()["status"] == "failed" and response.json()["decision"] == "reject"
        assert client.post(path, headers=headers, json=payload).json() == response.json()
        assert (
            client.post(path, headers=headers, json={**payload, "decision": "approve"}).status_code
            == 409
        )
        assert len(client.get(url).json()["items"]) == 1
    assert svc.get_run(run)["error_code"] == "REVIEW_BLOCKED"
    assert svc.list_steps(run, None, 1)["items"][0]["status"] == "cancelled"
    assert WorkerRuntime(svc).claim(run, "worker", 30) is None
    audits = _query(fx, "SELECT * FROM audit_event WHERE tenant_id=:t AND action='human.decision'")
    assert any(
        str(a["trace_id"]) == response.headers["x-trace-id"] and a["actor_id"] == fx.actor
        for a in audits
    )


@pytest.mark.parametrize("scheduler", [False, True])
def test_expired_persists_without_actor(setup_task, scheduler):
    """分别从处理和定时回收路径触发超时，重复处理不得重复发事件。

    用主库时钟等到实际过期，不篡改原审批内容或伪造决策人。
    """
    fx, svc, _ = setup_task
    run, ref, item, data = _waiting(setup_task, seconds=1)
    actions = HumanActions(svc)
    with fx.engine.begin() as conn:
        conn.execute(
            text("SELECT pg_sleep(GREATEST(0,EXTRACT(epoch FROM :at-clock_timestamp())))"),
            {"at": item.expires_at},
        )
    assert not actions.list_pending()["items"]
    if scheduler:
        assert actions.expire(run)
    for key in ("expired", "again"):
        with pytest.raises(DomainError) as error:
            actions.decide(ref, data, key)
        assert error.value.code == ErrorCode.HUMAN_EXPIRED
    assert not actions.expire(run)
    row = _row(fx)
    assert row["state"] == "expired" and row["decided_at"] is None
    assert row["actor"] is None and row["decision"] is None
    assert svc.get_run(run)["error_code"] == "HUMAN_EXPIRED"
    assert (
        len(
            _query(
                fx, "SELECT * FROM task_event WHERE tenant_id=:t AND event_type='human.decision'"
            )
        )
        == 1
    )
    assert not _query(
        fx, "SELECT * FROM task_command WHERE tenant_id=:t AND operation='human.decision'"
    )


def test_cancel_waiting_invalidates_nonce(setup_task):
    """用户主动取消时待办同事务转为已取消。

    迟到决定不能令任务恢复，后续由实际运行恢复逻辑确认取消终态。
    """
    fx, svc, _ = setup_task
    run, ref, _, data = _waiting(setup_task)
    svc.control(run, "cancel", ControlRun(expected_revision=4), "stop")
    assert _row(fx)["state"] == "cancelled"
    with pytest.raises(DomainError) as error:
        HumanActions(svc).decide(ref, data, "late")
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    assert WorkerRuntime(svc).recover(run)
    assert svc.get_run(run)["status"] == "cancelled"
    assert not HumanActions(svc).list_pending()["items"]


@pytest.mark.parametrize("table", ["task_event", "outbox_delivery", "task_command"])
def test_atomic_write_failure(setup_task, table):
    """真实写入失败时撤销整笔消费，原凭证和幂等键仍能重试。

    临时约束只在当前连接生效，回滚不影响任何其他租户或测试表结构。
    """
    fx, svc, _ = setup_task
    run, ref, _, data = _waiting(setup_task)
    actions = HumanActions(svc)

    def _fail(conn):
        """一次事务内阻止指定表的新行写入。

        表名只来自上方固定的参数集合，不拼接用户输入。
        """
        conn.exec_driver_sql(
            f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL,"
            "CHECK (false)) ON COMMIT DROP"
        )

    event.listen(fx.engine, "begin", _fail, once=True)
    with pytest.raises(DomainError) as error:
        actions.decide(ref, data, "atomic")
    assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert _row(fx)["state"] == "pending" and svc.get_run(run)["status"] == "waiting_human"
    assert actions.decide(ref, data, "atomic")["status"] == "queued"
