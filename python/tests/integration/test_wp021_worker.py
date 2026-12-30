"""WP-021 验证从队列通知到提交、未知动作与过期恢复的持久化结果。

只使用合成引用、隔离 PG 和 Redis，不向外部系统发送业务请求。
"""

import os
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import OutboxRelay
from industrial_ai.infrastructure.queue import RedisTransport
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.task_engine.contracts import ControlRun
from industrial_ai.runtime.task_engine.leases import Effect, Output
from industrial_ai.runtime.task_engine.worker import WorkerRuntime
from tests.integration.test_wp020_tasks import setup_task as setup_task

pytestmark = [pytest.mark.integration, pytest.mark.recovery]


def _worker(fx, svc, req):
    """为合成动作提供严格限于本测试输入的准入检查。

    仅允许已授权项目的零外发演练，不生成预算、审批或费用。
    """

    def _admit(conn, run, cp, effect):
        """核对本事务的主体、项目、固定发布与动作范围。

        该端口从未调用真实工具或网络。
        """
        fx.access.authorize(conn, fx.project, Action.ADMIN, "1")
        return bool(run and cp.release_id == req.release_id and effect.slot == "local")

    return WorkerRuntime(svc, admit=_admit)


def _effect(fx):
    """创建当前项目中的合成动作授权引用。

    仅持久化摘要，不存原文参数。
    """
    effect = Effect(slot="local", intent_ref=uuid4(), args_digest="c" * 64)
    fx.grant(effect.intent_ref)
    return effect


def _output(fx):
    """为本次演练单独授权一个输出对象。

    这里不读取客户材料或对外发送内容。
    """
    output = Output(ref=uuid4(), digest="f" * 64)
    fx.grant(output.ref)
    return output


def _expire(fx, lease):
    """只提前本测试租户内自己的租约到期时间。

    不触动服务器时钟，保留其他运行状态和所有审计记录。
    """
    with fx.engine.begin() as conn:
        changed = conn.execute(
            text(
                "UPDATE step_attempt SET lease_expires=clock_timestamp() "
                "WHERE tenant_id=:tenant AND id=:id"
            ),
            {"tenant": fx.tenant, "id": lease.attempt_id},
        )
        assert changed.rowcount == 1


def _receipt(fx):
    """读取本例唯一一条持久动作记录。

    用于核对状态、响应引用和实际提交时间。
    """
    with fx.engine.connect() as conn:
        return (
            conn.execute(
                text("SELECT * FROM execution_receipt WHERE tenant_id=:tenant"),
                {"tenant": fx.tenant},
            )
            .mappings()
            .one()
        )


@pytest.mark.parametrize("reason", ["timeout", "cancel", "expired"])
def test_unknown_stops_retries_and_precedes_cancellation(setup_task, reason):
    """X-EFFECT-UNKNOWN 在超时、租约过期和取消时都优先进入待对账状态。

    即使先前进程晚到或用户申请重试，也不得发起第二次动作。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "run")["run_id"])
    runtime = _worker(fx, svc, req)
    lease = runtime.claim(run, "owner", 10)
    effect = _effect(fx)
    with pytest.raises(DomainError) as denied:
        WorkerRuntime(svc).begin_effect(lease, effect)
    assert denied.value.code == ErrorCode.BUDGET_PENDING
    key = runtime.begin_effect(lease, effect)
    with pytest.raises(DomainError) as error:
        runtime.begin_effect(lease, effect)
    assert error.value.code == ErrorCode.EFFECT_UNKNOWN
    if reason == "timeout":
        runtime.unknown(lease)
    elif reason == "cancel":
        svc.control(run, "cancel", ControlRun(expected_revision=3), "cancel")
    else:
        _expire(fx, lease)
        assert runtime.recover(run)
    detail = svc.get_run(run)
    assert detail["status"] == "waiting_reconciliation"
    assert detail["error_code"] == "EFFECT_UNKNOWN" and detail["terminal_at"] is None
    assert svc.list_steps(run, None, 1)["items"][0]["status"] == "waiting_reconciliation"
    assert _receipt(fx)["effect_status"] == "unknown" and _receipt(fx)["committed_at"] is None
    assert not runtime.recover(run)
    assert runtime.claim(run, "again", 10) is None
    assert runtime.schedule("fallback", 30) == []
    with pytest.raises(DomainError):
        svc.control(run, "retry", ControlRun(expected_revision=4), "retry")
    with pytest.raises(DomainError) as stale:
        runtime.complete(lease, _output(fx), effect_key=key)
    assert stale.value.code == ErrorCode.STALE_FENCE


def test_scanner_recovery_heartbeat_and_effect_receipt(setup_task):
    """主库可独立找回缺失的队列通知，续租保持栅栏，结果和回执只提交一次。

    错误动作键、尚未授权的输出和已过期的凭据都不得改变检查点。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "run")["run_id"])
    runtime = _worker(fx, svc, req)
    [first] = runtime.schedule("scanner", 5)
    assert not runtime.recover(run)
    assert runtime.schedule("scanner", 5) == []
    _expire(fx, first)
    with pytest.raises(DomainError):
        runtime.renew(first, 10)
    [lease] = runtime.schedule("scanner", 5)
    assert lease.fence > first.fence and lease.attempt_no == 2
    extended = runtime.renew(lease, 30)
    assert extended.fence == lease.fence and lease.expires_at < extended.expires_at <= req.deadline
    key = runtime.begin_effect(extended, _effect(fx))
    output = _output(fx)
    with pytest.raises(DomainError):
        runtime.complete(lease, output, effect_key="broken")
    assert _receipt(fx)["effect_status"] == "intent"
    fx.remove(output.ref)
    with pytest.raises(DomainError):
        runtime.complete(lease, output, effect_key=key)
    assert svc.checkpoint(run).output_ref is None
    fx.grant(output.ref)
    assert runtime.complete(lease, output, effect_key=key)["status"] == "succeeded"
    receipt = _receipt(fx)
    assert receipt["response_ref"] == str(output.ref)
    assert receipt["effect_status"] == "committed" and receipt["committed_at"]
    assert svc.checkpoint(run).output_digest == output.digest
    with pytest.raises(DomainError):
        runtime.complete(extended, output, effect_key=key)


@pytest.mark.security
def test_revoked_intent_cannot_commit_or_restart(setup_task):
    """外部调用后撤销意图授权，不得用原有动作键提交候选结果。

    原意图仍须交给对账，恢复时不能冒充未执行过的纯计算。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "intent-revoked")["run_id"])
    runtime = _worker(fx, svc, req)
    lease = runtime.claim(run, "owner", 30)
    effect = _effect(fx)
    key = runtime.begin_effect(lease, effect)
    output = _output(fx)
    fx.remove(effect.intent_ref)
    with pytest.raises(DomainError) as denied:
        runtime.complete(lease, output, effect_key=key)
    assert denied.value.code == ErrorCode.ACL_DENIED
    assert _receipt(fx)["effect_status"] == "intent"
    assert svc.checkpoint(run).output_ref is None
    assert svc.get_run(run)["status"] == "running"
    _expire(fx, lease)
    assert runtime.recover(run)
    assert svc.get_run(run)["status"] == "waiting_reconciliation"
    assert _receipt(fx)["effect_status"] == "unknown"
    assert runtime.claim(run, "new-owner", 30) is None


def test_real_broker_duplicate_and_tampered_notification(setup_task):
    """从真实 Redis 读取投递包，篡改的摘要不能抢占任务或污染收件表。

    同一通知即使跨进程重投也只能产生一次有效领取。
    """
    fx, svc, req = setup_task
    url = os.getenv("INDUSTRIAL_TEST_REDIS_URL")
    if not url:
        pytest.skip("缺少指定 Redis 测试实例")
    run = UUID(svc.create(req, "run")["run_id"])
    with fx.engine.connect() as conn:
        row = (
            conn.execute(
                text("SELECT * FROM outbox_event WHERE tenant_id=:tenant AND aggregate_id=:run"),
                {"tenant": fx.tenant, "run": run},
            )
            .mappings()
            .one()
        )
    broker = RedisTransport(url)
    relay = OutboxRelay(fx.engine, broker)
    try:
        for _ in range(2):
            broker.dispatch(row["event_id"], "Interactive", row["payload_hash"])
        one, two = broker.pop("Interactive"), broker.pop("Interactive")
        assert one == two and one["event_id"] == row["event_id"]
        runtime = WorkerRuntime(svc)
        with pytest.raises(DomainError) as error:
            runtime.claim_message(relay, {**one, "payload_hash": "e" * 64}, "owner", 20)
        assert error.value.code == ErrorCode.VERSION_CONFLICT
        lease = runtime.claim_message(relay, one, "owner", 20)
        assert lease.run_id == run and lease.fence == 1
        assert runtime.claim_message(relay, two, "owner2", 20) is None
        assert runtime.complete(lease, _output(fx))["status"] == "succeeded"
        with fx.engine.connect() as conn:
            assert (
                conn.scalar(
                    text("SELECT count(*) FROM inbox_receipt WHERE tenant_id=:tenant"),
                    {"tenant": fx.tenant},
                )
                == 1
            )
    finally:
        broker.close()


def test_bounded_recovery_and_live_permission(setup_task):
    """撤权后禁止提交或重领，达到尝试上限的纯计算进入失败终态。

    不可因为主库补偿扫描就自动延长原来的时限。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "run")["run_id"])
    runtime = WorkerRuntime(svc, max_attempts=1)
    lease = runtime.claim(run, "owner", 10)
    fx.remove(req.input_ref)
    with pytest.raises(DomainError) as error:
        runtime.complete(lease, _output(fx))
    assert error.value.code == ErrorCode.ACL_DENIED
    fx.grant(req.input_ref)
    _expire(fx, lease)
    assert runtime.recover(run)
    result = svc.get_run(run)
    assert result["status"] == "failed" and result["error_code"] == "PLAN_LIMIT"
    assert not runtime.recover(run)
    assert runtime.schedule("scanner", 15) == []


def test_expired_queued_run_does_not_stay_ready(setup_task):
    """调度前即超时的运行未发生外部动作，取消后必须保留具体原因。

    仅调整本次合成任务的截止时间，不修改主机时间或其他租户。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "timeout")["run_id"])
    with fx.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE task_run SET deadline=clock_timestamp() WHERE id=:run AND tenant_id=:tenant"
            ),
            {"run": run, "tenant": fx.tenant},
        )
    assert WorkerRuntime(svc).schedule("scanner", 10) == []
    result = svc.get_run(run)
    assert result["status"] == "cancelled" and result["error_code"] == "DEADLINE_EXCEEDED"
    assert svc.list_steps(run, None, 20)["items"][0]["status"] == "cancelled"
