"""WP-023 SSE 的历史授权、实时撤权和事件脱敏专项。

使用独立的合成租户和任务，通过真实 ASGI 路由、验签、项目及资源权限验证拒绝。
没有上游凭据或网络执行，变化仅作用于本例创建的记录。
"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from industrial_ai.runtime.task_engine.contracts import RunStatus
from industrial_ai.runtime.task_engine.human import HumanActions, HumanDecision, HumanRequest
from tests.integration.test_wp019_registry import _RegistryFixture
from tests.integration.test_wp020_tasks import setup_task as setup_task
from tests.integration.test_wp023_sse_pg import _app, _cancel, _frames, _subscribe, _url

pytestmark = [pytest.mark.integration, pytest.mark.security]


def _denied(raw, status, fx, req):
    """拒绝时不提供资源存在性、令牌、用户输入或内部异常详情。

    无论首次接入还是游标重放，均采用 HTTP 统一问题结构。
    """
    assert status == 403
    body = json.loads(raw)
    assert body["code"] in {"REVOKED", "ACL_DENIED"} and body["details"] == []
    for marker in (str(req.input_ref), req.input_digest, str(req.release_id), fx.jti, "private"):
        assert marker not in raw


@pytest.mark.parametrize("cause", ["input", "project", "jti", "policy"])
def test_revoke_after_first_frame_closes_stream_and_denies_replay(setup_task, cause):
    """X-SSE-REVOKE 第一个输出块已送达时撤销授权，不得继续发送已排队的数据。

    旧游标、超前游标和快照访问均重新判权，不能先返回游标冲突泄漏当前进度。
    """
    fx, svc, req = setup_task
    run = svc.create(req, "create")["run_id"]
    _cancel(svc, run)
    app = _app(fx)

    def _revoke():
        """在订阅事务外独立提交授权变更。

        数据库删除、权限版本升级和签发令牌撤销覆盖不同的检查层。
        """
        if cause in {"input", "project"}:
            fx.remove(req.input_ref if cause == "input" else fx.project)
            return
        with fx.engine.begin() as conn:
            if cause == "jti":
                conn.execute(
                    text(
                        "INSERT INTO revocation_event(id,tenant_id,jti,reason) "
                        "VALUES (:id,:t,:j,'test')"
                    ),
                    {"id": uuid4(), "t": fx.tenant, "j": fx.jti},
                )
            else:
                conn.execute(
                    text(
                        "UPDATE resource_acl SET policy_revision=2 "
                        "WHERE tenant_id=:t AND resource_id=:r"
                    ),
                    {"t": fx.tenant, "r": req.input_ref},
                )

    async def _after_first(chunks):
        assert len(chunks) == 1
        await asyncio.to_thread(_revoke)
        return False

    start, raw = asyncio.run(_subscribe(app, fx, run, on_chunk=_after_first))
    assert start["status"] == 200
    assert [f["seq"] for f in _frames(raw)] == [1]
    for last in (f"{run}:1", f"{run}:999"):
        start, raw = asyncio.run(_subscribe(app, fx, run, after=last))
        _denied(raw, start["status"], fx, req)
    with TestClient(app, headers={"Authorization": "Bearer " + fx.jti}) as client:
        snapshot = client.get(_url(run) + "/snapshot")
        _denied(snapshot.text, snapshot.status_code, fx, req)


def test_cross_tenant_identifier_and_identity_change_are_denied(setup_task):
    """其他已验签租户无法探测事件或快照，原连接也不能中途换人。

    在可信解析器指向另一个有效上下文时，订阅必须立即关闭。
    """
    fx, svc, req = setup_task
    run = svc.create(req, "create")["run_id"]
    _cancel(svc, run)
    other = _RegistryFixture(fx.engine)
    foreign = _app(other)
    for target in (run, str(uuid4())):
        start, raw = asyncio.run(_subscribe(foreign, other, target, after=f"{run}:1"))
        _denied(raw, start["status"], other, req)
        assert target not in raw
        with TestClient(foreign, headers={"Authorization": "Bearer " + other.jti}) as client:
            result = client.get(_url(target) + "/snapshot")
            _denied(result.text, result.status_code, other, req)
    order = []

    def _switch(engine, token, trace):
        actor = other if order else fx
        order.append(actor.actor)
        return actor.authenticate(engine, actor.jti, trace)

    start, raw = asyncio.run(_subscribe(_app(fx, _switch), fx, run))
    assert start["status"] == 200 and order == [fx.actor, other.actor]
    assert [f["seq"] for f in _frames(raw)] == [1]


@pytest.mark.parametrize("cause", ["acl", "expired"])
def test_idle_subscription_rechecks_auth_even_without_events(setup_task, monkeypatch, cause):
    """空闲订阅在没有新事件时也必须检测授权撤销或已过期的签名身份。

    收到第一次心跳后变更权限，不允许第二次心跳，更不能通过空闲等待保留旧权限。
    """
    fx, svc, req = setup_task
    run = svc.create(req, "create")["run_id"]
    monkeypatch.setattr("industrial_ai.interfaces.run_events._IDLE_POLL", 0.03)
    monkeypatch.setattr("industrial_ai.interfaces.run_events._HEARTBEAT", 0.01)

    async def _revoke(chunks):
        assert chunks == [": heartbeat\n\n"]
        if cause == "acl":
            await asyncio.to_thread(fx.remove, req.input_ref)
        else:
            fx.expiry = datetime.now(UTC) - timedelta(seconds=1)
        return False

    start, raw = asyncio.run(_subscribe(_app(fx), fx, run, after=f"{run}:3", on_chunk=_revoke))
    assert start["status"] == 200 and raw == ": heartbeat\n\n"


def test_unassigned_role_does_not_receive_human_action_identifier(setup_task):
    """运行发起者可见等待状态，但并不自动拥有处理其他角色待办的权限。

    读取待办事件后立即断开，禁止从 SSE 取得越权待办标识或一次性凭证。
    """
    fx, svc, req = setup_task
    run = svc.create(req, "create")["run_id"]
    svc.transition(UUID(run), 2, RunStatus.RUNNING)
    subject = uuid4()
    fx.grant(subject)
    item = HumanRequest(
        subject_ref=subject,
        subject_version=1,
        subject_digest="a" * 64,
        required_role="independent_reviewer",
        allowed_actions=("reject",),
        expires_at=datetime.now(UTC) + timedelta(minutes=2),
    )
    pending = HumanActions(svc).request(UUID(run), 3, item)

    async def _disconnect(chunks):
        assert len(chunks) == 1
        return True

    start, raw = asyncio.run(_subscribe(_app(fx), fx, run, after=f"{run}:5", on_chunk=_disconnect))
    assert start["status"] == 200 and _frames(raw)[0]["type"] == "human.waiting"
    assert pending["action_id"] not in raw and pending["nonce"] not in raw
    assert str(subject) not in raw and item.required_role not in raw


def test_human_events_redacted_and_historical_subject_rechecked(setup_task):
    """公开人工等待和决定的时间顺序，不向订阅者转发审批原始信息。

    通过正常待办服务产生虚构的拒绝决定后撤销对象读取权限，旧游标也不得重放。
    """
    fx, svc, req = setup_task
    run = svc.create(req, "create")["run_id"]
    svc.transition(UUID(run), 2, RunStatus.RUNNING)
    human = HumanActions(svc)
    subject = uuid4()
    fx.grant(subject)
    item = HumanRequest(
        subject_ref=subject,
        subject_version=1,
        subject_digest="a" * 64,
        required_role="admin",
        allowed_actions=("reject",),
        expires_at=datetime.now(UTC) + timedelta(minutes=2),
    )
    pending = human.request(UUID(run), 3, item)
    decision = HumanDecision(
        expected_revision=1,
        subject_digest=item.subject_digest,
        decision="reject",
        nonce=pending["nonce"],
    )
    human.decide(UUID(pending["action_id"]), decision, "reject")
    app = _app(fx)
    start, raw = asyncio.run(_subscribe(app, fx, run, after=f"{run}:5"))
    assert start["status"] == 200
    history = [e for e in _frames(raw) if e["type"].startswith("human.")]
    assert [e["type"] for e in history] == ["human.waiting", "human.decision"]
    assert all(e["data"]["action_id"] == pending["action_id"] for e in history)
    for secret in (
        pending["nonce"],
        str(subject),
        item.subject_digest,
        str(fx.actor),
        '"decision":',
        '"reject"',
        fx.jti,
    ):
        assert secret not in raw
    fx.remove(subject)
    start, raw = asyncio.run(_subscribe(app, fx, run, after=f"{run}:5"))
    _denied(raw, start["status"], fx, req)
    assert pending["action_id"] not in raw


@pytest.mark.parametrize("change", ["extra", "foreign", "oversize"])
def test_history_is_revalidated_and_never_forwarded_verbatim(setup_task, change):
    """只向合成租户注入错误历史记录，验证跨根标识和超限正文被拒绝。

    可解析但夹带额外原文的事件仍只展示枚举和已核验的标识。
    """
    fx, svc, req = setup_task
    run = svc.create(req, "create")["run_id"]
    other = svc.create(req, "other")["run_id"]
    _cancel(svc, run)
    raw = json.dumps(
        {
            "status": "created",
            "row_version": 1,
            "internal_prompt": "private",
            "token": "private",
            "text": "x" * (17000 if change == "oversize" else 1),
        }
    )
    with fx.engine.begin() as conn:
        changed = conn.execute(
            text(
                "UPDATE task_event SET sanitized_data=:body,run_id=:target "
                "WHERE tenant_id=:tenant AND root_run_id=:root AND seq=1"
            ),
            {
                "body": raw,
                "tenant": fx.tenant,
                "root": UUID(run),
                "target": UUID(other if change == "foreign" else run),
            },
        )
        assert changed.rowcount == 1
    start, result = asyncio.run(_subscribe(_app(fx), fx, run))
    assert "private" not in result and other not in result
    if change == "extra":
        assert start["status"] == 200 and len(_frames(result)) == 5
    elif change == "foreign":
        _denied(result, start["status"], fx, req)
    else:
        assert start["status"] == 503 and json.loads(result)["code"] == "RECOVERY_REQUIRED"
