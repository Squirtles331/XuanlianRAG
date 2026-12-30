"""M09-FUNC 与 M09-EDGE 的跨事务运行协议。

每例只访问本次合成租户。用真实 PostgreSQL 行锁同时阻塞两个请求，明确验证两种
获锁顺序。投递故障在本地传输边界产生，不发送任何外部动作或调用模型。
"""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from queue import Queue
from time import monotonic, sleep
from uuid import UUID

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import with_loader_criteria

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import OutboxRelay, payload_hash_of
from industrial_ai.infrastructure.persistence.base import session_scope
from industrial_ai.infrastructure.persistence.models import OutboxDelivery
from industrial_ai.runtime.task_engine.contracts import ControlRun
from industrial_ai.runtime.task_engine.events import EventReader, parse_cursor
from industrial_ai.runtime.task_engine.leases import effect_key
from industrial_ai.runtime.task_engine.worker import WorkerRuntime
from tests.integration.test_wp020_tasks import _query
from tests.integration.test_wp020_tasks import setup_task as setup_task
from tests.integration.test_wp021_worker import _effect, _expire, _output, _receipt, _worker
from tests.integration.test_wp023_sse_pg import _app, _frames, _subscribe

pytestmark = [pytest.mark.contract, pytest.mark.integration]


def _one(fx, table):
    """读取本例唯一一行及其最后一次写入的数据库事务号。

    表名只来自用例中写死的运行表，租户由夹具分配。
    """
    (row,) = _query(fx, f"SELECT *,xmin::text AS tx FROM {table} WHERE tenant_id=:t")
    return row


def _prefix(svc, run):
    """读取初始状态、就绪步骤和排队事件，记录最后成功接收的编号。

    事件读取器不持有长事务，后续领取、抢占或取消发生在读取间隙。
    """
    reader = EventReader(lambda: svc, run)
    snapshot = reader.snapshot()
    assert snapshot == {"run": svc.get_run(run), "cursor": f"{run}:3"}
    prefix = []
    cursor = None
    for expected in ("created", "ready", "queued"):
        batch = reader.read(cursor)
        assert batch.data["data"]["status"] == expected and not batch.finished
        prefix.append(batch.data)
        cursor = batch.cursor
    assert cursor == parse_cursor(snapshot["cursor"])
    tail = reader.read(cursor)
    assert tail.kind is None and not tail.finished
    return prefix


def _resume(fx, svc, run, prefix):
    """用真实 HTTP 的 Last-Event-ID 从断开处续读，与主库完整事件逐项比较。

    终态只允许出现一次，快照游标与最后一条持久化状态在同一位置。
    """
    start, raw = asyncio.run(_subscribe(_app(fx), fx, str(run), after=prefix[-1]["event_id"]))
    assert start["status"] == 200
    events = prefix + _frames(raw)
    rows = _query(fx, "SELECT *,xmin::text AS tx FROM task_event WHERE tenant_id=:t ORDER BY seq")
    assert [item["seq"] for item in events] == list(range(1, len(rows) + 1))
    for item, row in zip(events, rows, strict=True):
        body = json.loads(row["sanitized_data"])
        assert item["event_id"] == f"{run}:{row['seq']}"
        assert item["type"] == row["event_type"]
        assert item["run_id"] == item["root_run_id"] == str(run)
        assert item["attempt_id"] == body["attempt_id"]
        assert item["data"]["status"] == body["status"]
        assert item["data"]["row_version"] == body["row_version"]
    authority = svc.get_run(run)
    states = [item["data"]["status"] for item in events if item["type"] == "run.state"]
    assert [s for s in states if s in {"succeeded", "failed", "cancelled"}] == [authority["status"]]
    assert events[-1]["data"]["row_version"] == authority["row_version"]
    assert rows[-1]["tx"] == _one(fx, "task_run")["tx"]
    reader = EventReader(lambda: svc, run)
    assert reader.snapshot() == {"run": authority, "cursor": events[-1]["event_id"]}
    end = reader.read(parse_cursor(events[-1]["event_id"]))
    assert end.finished and end.kind is None
    return states


def test_transactional_schedule_reclaim_and_reconnect(setup_task):
    """M09-FUNC 串联创建、投递退避、消费、过期重领、同键动作和最终检查点。

    同一事务的行版本共享 PostgreSQL 写入事务号。传输期间另一连接能立即锁定
    正在投递的行和对应运行，证明调度者没有持锁等待外部返回。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "start")["run_id"])
    prefix = _prefix(svc, run)
    tables = (
        "task",
        "task_run",
        "step_run",
        "task_checkpoint",
        "task_command",
        "outbox_event",
        "outbox_delivery",
    )
    created = {table: _one(fx, table) for table in tables}
    transactions = {row["tx"] for row in created.values()}
    assert len(transactions) == 1
    events = _query(fx, "SELECT xmin::text AS tx FROM task_event WHERE tenant_id=:t")
    assert len(events) == 3 and {e["tx"] for e in events} == transactions
    origin = created["outbox_event"]
    assert origin["aggregate_id"] == run and origin["event_id"] == f"run:{run}:2"
    assert origin["operation"] == "schedule"
    assert origin["payload_hash"] == payload_hash_of(svc.get_run(run))
    assert created["outbox_delivery"]["status"] == "pending"
    initial = svc.checkpoint(run)
    assert initial.output_ref is None and initial.input_ref == req.input_ref
    assert initial.input_digest == req.input_digest and initial.release_id == req.release_id
    with fx.engine.begin() as conn:
        resolved = fx.service.resolve_for_task(
            conn, fx.access, req.agent_id, req.purpose, req.release_id
        )
        assert initial.ir_digest == resolved["digest"]

    @contextmanager
    def _isolated(factory):
        """只允许中继查询和修改本例创建的投递。

        复用生产会话提交路径，不扫描或认领其他测试遗留的任务。
        """
        with session_scope(factory) as session:

            @event.listens_for(session, "do_orm_execute")
            def _restrict(statement):
                """在本会话所有投递查询上附加本租户条件。

                其他连接及生产代码保持原状。
                """
                statement.statement = statement.statement.options(
                    with_loader_criteria(OutboxDelivery, OutboxDelivery.tenant_id == fx.tenant)
                )

            yield session

    messages = []

    class _LocalTransport:
        """只在夹具内观察投递并让第一次发送丢失确认。

        两次发送都对实际 PG 投递行加锁，避免把记录消息等同于已释放业务事务。
        """

        def dispatch(self, event_id, target, payload_hash):
            """检查投递和运行事务的锁已释放。

            首次有意触发超时，第二次把本地消息交给真实运行消费者。
            """
            with fx.engine.begin() as conn:
                row = conn.execute(
                    text(
                        "SELECT d.status,r.status FROM outbox_delivery d JOIN task_run r "
                        "ON d.tenant_id=r.tenant_id WHERE d.tenant_id=:t AND r.id=:run "
                        "AND d.event_id=:id FOR UPDATE OF d,r NOWAIT"
                    ),
                    {"t": fx.tenant, "run": run, "id": event_id},
                ).one()
                assert tuple(row) == ("leased", "queued")
            messages.append({"event_id": event_id, "target": target, "payload_hash": payload_hash})
            if len(messages) == 1:
                raise TimeoutError("合成投递超时")

    relay = OutboxRelay(fx.engine, _LocalTransport())
    assert relay.deliver_batch(_isolated, 1) == 0
    failed = _one(fx, "outbox_delivery")
    assert failed["last_error"] == "TimeoutError" and failed["status"] == "failed"
    assert failed["next_retry_at"] and failed["attempt_count"] == 1
    assert relay.deliver_batch(_isolated, 1) == 0 and len(messages) == 1
    with fx.engine.begin() as conn:
        # 只推进本例这一次退避的到期时间，无需调整系统时钟或其他投递。
        assert (
            conn.execute(
                text(
                    "UPDATE outbox_delivery SET next_retry_at=clock_timestamp() "
                    "WHERE tenant_id=:t AND id=:id AND status='failed'"
                ),
                {"t": fx.tenant, "id": failed["id"]},
            ).rowcount
            == 1
        )
    assert relay.deliver_batch(_isolated, 1) == 1
    delivered = _one(fx, "outbox_delivery")
    assert delivered["status"] == "delivered" and delivered["attempt_count"] == 2
    assert delivered["fence"] > failed["fence"] and delivered["next_retry_at"] is None
    assert len(messages) == 2 and messages[0] == messages[1]

    runtime = _worker(fx, svc, req)
    first = runtime.claim_message(relay, messages[1], "first", 30)
    assert first.run_id == run and first.step_id == created["step_run"]["id"]
    assert first.fence == first.attempt_no == 1 and first.expires_at <= req.deadline
    assert _one(fx, "inbox_receipt")["tx"] == _one(fx, "step_attempt")["tx"]
    assert runtime.claim_message(relay, messages[0], "late", 30) is None
    effect = _effect(fx)
    key = effect_key(fx.tenant, run, first.step_id, effect)
    _expire(fx, first)
    (lease,) = runtime.schedule("next", 30)
    assert lease.fence > first.fence and lease.attempt_no == 2
    assert lease.attempt_id != first.attempt_id and lease.step_id == first.step_id
    assert runtime.begin_effect(lease, effect) == key
    output = _output(fx)
    with pytest.raises(DomainError) as stale:
        runtime.complete(first, output, effect_key=key)
    assert stale.value.code == ErrorCode.STALE_FENCE
    assert svc.checkpoint(run) == initial and _receipt(fx)["effect_status"] == "intent"
    assert runtime.complete(lease, output, effect_key=key)["status"] == "succeeded"
    final = svc.checkpoint(run)
    assert final == initial.model_copy(
        update={"output_ref": output.ref, "output_digest": output.digest}
    )
    versions = _query(
        fx, "SELECT *,xmin::text AS tx FROM task_checkpoint WHERE tenant_id=:t ORDER BY version"
    )
    assert [r["version"] for r in versions] == [1, 2]
    assert [r["digest"] for r in versions] == [initial.digest(), final.digest()]
    receipt = _one(fx, "execution_receipt")
    assert receipt["effect_status"] == "committed" and receipt["effect_key"] == key
    assert receipt["response_ref"] == str(output.ref)
    assert receipt["tx"] == versions[-1]["tx"] == _one(fx, "task_run")["tx"]
    attempts = _query(fx, "SELECT * FROM step_attempt WHERE tenant_id=:t ORDER BY attempt_no")
    assert [r["status"] for r in attempts] == ["expired", "committed"]
    assert _resume(fx, svc, run, prefix) == ["created", "queued", "running", "succeeded"]


def test_unknown_attempt_must_wait_for_reconciliation(setup_task):
    """M09-FUNC 已登记动作后丢失确认，过期扫描只能转入待对账。

    未取得独立对账结论时，调度、重试、旧回执和事件重连都不能制造成功或再次发出动作。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "start")["run_id"])
    runtime = _worker(fx, svc, req)
    lease = runtime.claim(run, "worker", 30)
    key = runtime.begin_effect(lease, _effect(fx))
    reader = EventReader(lambda: svc, run)
    cursor = parse_cursor(reader.snapshot()["cursor"])
    _expire(fx, lease)
    assert runtime.schedule("recovery", 30) == []
    detail = svc.get_run(run)
    assert detail["status"] == "waiting_reconciliation" and detail["terminal_at"] is None
    assert detail["error_code"] == "EFFECT_UNKNOWN"
    for kind in ("step.state", "run.state"):
        batch = reader.read(cursor)
        assert batch.kind == kind and batch.data["data"]["status"] == "waiting_reconciliation"
        cursor = batch.cursor
    tail = reader.read(cursor)
    assert not tail.finished and tail.kind is None
    assert runtime.schedule("late", 30) == [] and not runtime.recover(run)
    with pytest.raises(DomainError) as error:
        runtime.complete(lease, _output(fx), effect_key=key)
    assert error.value.code == ErrorCode.STALE_FENCE
    with pytest.raises(DomainError) as error:
        svc.control(run, "retry", ControlRun(expected_revision=detail["row_version"]), "retry")
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    receipt = _one(fx, "execution_receipt")
    assert receipt["effect_status"] == "unknown" and receipt["committed_at"] is None
    assert receipt["response_ref"] is None and receipt["effect_key"] == key
    assert _one(fx, "step_attempt")["status"] == "unknown"
    assert _one(fx, "task_checkpoint")["version"] == 1
    assert _one(fx, "outbox_event")["aggregate_version"] == 2
    assert reader.snapshot() == {"run": detail, "cursor": str(cursor)}


def _race(fx, run, first, second):
    """两个业务线程分别开启真实事务，并在本例运行行锁上排队。

    先让主线程只锁住本例的运行，等数据库报告两个专属后端均在阻塞后才释放。
    不依赖线程启动的偶然顺序，也不停止或修改其他连接。
    """
    pids = Queue()

    def _capture(conn):
        """只记录本夹具连接池中新业务事务的后端号。

        主线程取锁后才注册监听，释放前拆除监听。
        """
        pids.put(conn.connection.driver_connection.info.backend_pid)

    def _wait(conn, pid):
        """确认业务后端已进入数据库锁等待。

        在任务服务的三秒锁超时之前失败，避免无限等待。
        """
        until = monotonic() + 1
        while not conn.scalar(text("SELECT cardinality(pg_blocking_pids(:pid))"), {"pid": pid}):
            assert monotonic() < until, "业务线程未在本例运行锁上排队"
            sleep(0.002)

    with ThreadPoolExecutor(2) as pool:
        with fx.engine.begin() as conn:
            conn.execute(
                text("SELECT id FROM task_run WHERE tenant_id=:t AND id=:run FOR UPDATE"),
                {"t": fx.tenant, "run": run},
            ).one()
            event.listen(fx.engine, "begin", _capture)
            try:
                a = pool.submit(first)
                first_pid = pids.get(timeout=1)
                _wait(conn, first_pid)
                b = pool.submit(second)
                second_pid = pids.get(timeout=1)
                assert first_pid != second_pid
                _wait(conn, second_pid)
                _wait(conn, first_pid)
            finally:
                event.remove(fx.engine, "begin", _capture)
        return a, b


@pytest.mark.parametrize("phase", ["claim", "complete"])
@pytest.mark.parametrize("cancel_first", [True, False])
def test_concurrent_cancel_authority_and_sse(setup_task, phase, cancel_first):
    """M09-EDGE 分别抢占领取和提交，两种真实获锁顺序只允许一个权威结果。

    取消生效后拒绝迟到结果，获胜的业务提交令旧版本取消失败。重连后逐条核对
    根事件、尝试和检查点，避免将排队或取消申请误判为最终结果。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "start")["run_id"])
    prefix = _prefix(svc, run)
    runtime = WorkerRuntime(svc)
    output = _output(fx)
    lease = runtime.claim(run, "worker", 30) if phase == "complete" else None
    command = ControlRun(expected_revision=3 if phase == "complete" else 2)

    def _cancel():
        """提交已读取版本的取消命令。

        并发期间不刷新版本，否则会掩盖控制命令的 CAS 冲突。
        """
        return svc.control(run, "cancel", command, "stop")

    def _work():
        """使用真实领取路径或先前取得的有效租约提交。

        操作中不重试，以便保留竞争失败时的具体错误。
        """
        if phase == "claim":
            return runtime.claim(run, "worker", 30)
        return runtime.complete(lease, output)

    first, second = (
        _race(fx, run, _cancel, _work) if cancel_first else _race(fx, run, _work, _cancel)
    )
    if cancel_first:
        if phase == "claim":
            assert first.result()["status"] == "cancelled"
            assert second.result() is None
            assert not _query(fx, "SELECT * FROM step_attempt WHERE tenant_id=:t")
            states = ["created", "queued", "cancelled"]
        else:
            assert first.result()["status"] == "cancel_requested"
            assert isinstance(second.exception(), DomainError)
            assert second.exception().code == ErrorCode.STALE_FENCE
            assert runtime.recover(run)
            assert _one(fx, "step_attempt")["status"] == "cancelled"
            states = ["created", "queued", "running", "cancel_requested", "cancelled"]
        assert svc.checkpoint(run).output_ref is None
        assert _one(fx, "task_checkpoint")["version"] == 1
        assert _one(fx, "step_run")["output_ref"] is None
        assert _one(fx, "step_run")["step_status"] == "cancelled"
    else:
        assert isinstance(second.exception(), DomainError)
        assert second.exception().code == ErrorCode.VERSION_CONFLICT
        if phase == "claim":
            lease = first.result()
            assert lease.run_id == run and lease.fence == 1
            assert runtime.complete(lease, output)["status"] == "succeeded"
        else:
            assert first.result()["status"] == "succeeded"
        assert svc.checkpoint(run).output_ref == output.ref
        assert _one(fx, "step_attempt")["status"] == "committed"
        assert _one(fx, "step_run")["output_ref"] == str(output.ref)
        assert len(_query(fx, "SELECT * FROM task_checkpoint WHERE tenant_id=:t")) == 2
        states = ["created", "queued", "running", "succeeded"]
    if lease:
        with pytest.raises(DomainError) as stale:
            runtime.complete(lease, output)
        assert stale.value.code == ErrorCode.STALE_FENCE
    assert runtime.schedule("recovery", 30) == []
    assert svc.get_run(run)["terminal_at"] is not None
    assert _resume(fx, svc, run, prefix) == states
