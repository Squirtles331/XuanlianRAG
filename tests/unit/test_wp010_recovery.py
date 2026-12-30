"""WP-010 的离线投递与消费回归。

SQLite 事务覆盖 TC-010-POS/NEG，真实调度器和并发另走集成轨。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, update

from industrial_ai.bootstrap.scheduler import run_scheduler
from industrial_ai.bootstrap.settings import Environment, Settings
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import MemoryTransport, OutboxRelay, payload_hash_of
from industrial_ai.infrastructure.persistence.base import make_session_factory, session_scope
from industrial_ai.infrastructure.persistence.models import (
    Base,
    InboxReceipt,
    OutboxDelivery,
    OutboxEvent,
    OutboxStatus,
)

pytestmark = pytest.mark.unit
TENANT, AGGREGATE = uuid4(), uuid4()


@pytest.fixture()
def store(tmp_path):
    """为每例创建独立的文件数据库。

    投递中的另一连接可以真实更改租约，退出时释放所有文件句柄。
    """
    engine = create_engine(f"sqlite:///{tmp_path / 'relay.db'}")
    Base.metadata.create_all(engine)
    try:
        yield engine, make_session_factory(engine)
    finally:
        engine.dispose()


def _enqueue(relay, session, event="e1", target="index", version=1, value=1, tenant=TENANT):
    """写入同一虚构聚合的指定版本。

    独立控制事件、目标和内容，便于区分重放与冲突。
    """
    relay.enqueue(
        session, tenant, event, "document", AGGREGATE, version, "updated", {"v": value}, target
    )


def test_tc010_pos_fanout_and_retry_separation(store):
    """同一事件多目标共享原始摘要，重放不重置已成功目标。

    仅失败目标进入退避，到期后由新实例继续投递。
    """
    engine, factory = store
    sent = []

    class SelectedFailure:
        """只使索引队列失败一次。

        同时记录传输边界收到的摘要，防止把事件号当成摘要。
        """

        def dispatch(self, event_id, target, payload_hash):
            """在独立连接已可见领取记录后模拟一次断连。

            故障信息不应以原文写入持久化错误列。
            """
            sent.append((event_id, target, payload_hash))
            if target == "index" and len(sent) == 1:
                raise ConnectionError("不可写入持久记录的虚构文本")

    relay = OutboxRelay(engine, SelectedFailure())
    with session_scope(factory) as session:
        for target in ["index", "cache", "index"]:
            _enqueue(relay, session, target=target)
    assert relay.deliver_batch(session_scope) == 1
    assert sent == [("e1", name, payload_hash_of({"v": 1})) for name in ["index", "cache"]]
    with session_scope(factory) as session:
        _enqueue(relay, session, target="cache")
        failed, done = session.scalars(select(OutboxDelivery).order_by(OutboxDelivery.id))
        assert failed.status == OutboxStatus.FAILED and failed.next_retry_at
        assert failed.last_error == "ConnectionError"
        assert done.status == OutboxStatus.DELIVERED
        assert all(d.lease_owner is None and d.lease_expires is None for d in [failed, done])
        failed.next_retry_at = datetime.now(UTC) + timedelta(hours=1)
    assert relay.deliver_batch(session_scope) == 0
    with session_scope(factory) as session:
        session.execute(update(OutboxDelivery).values(next_retry_at=None))
    assert OutboxRelay(engine, relay.transport).deliver_batch(session_scope) == 1
    assert sent[-1] == sent[0] and len(sent) == 3
    with session_scope(factory) as session:
        rows = session.scalars(select(OutboxDelivery).order_by(OutboxDelivery.id)).all()
        assert [(d.fence, d.attempt_count) for d in rows] == [(2, 2), (1, 1)]
        assert all(d.status == OutboxStatus.DELIVERED and not d.last_error for d in rows)


@pytest.mark.parametrize("change", [{"tenant": uuid4()}, {"value": 2}, {"version": 2}])
def test_tc010_neg_event_reuse_conflict(store, change):
    """不同租户、内容或版本不可复用相同事件标识。

    冲突事务不能给原事件追加新的目标。
    """
    engine, factory = store
    relay = OutboxRelay(engine)
    with session_scope(factory) as session:
        _enqueue(relay, session)
    with pytest.raises(DomainError) as conflict, session_scope(factory) as session:
        _enqueue(relay, session, target="other", **change)
    assert conflict.value.code == ErrorCode.VERSION_CONFLICT
    with session_scope(factory) as session:
        assert session.scalars(select(OutboxDelivery.target)).all() == ["index"]


@pytest.mark.parametrize("failed", [True, False])
def test_tc010_neg_old_fence_cannot_finish(store, failed):
    """租约过期后重启接手，迟到成功和失败均不可覆盖新结果。

    用真实第二次事务领取，检验栅栏值不依赖进程内计数器。
    """
    engine, factory = store
    successor = MemoryTransport()

    class LateTransport:
        """传输未结束时由新进程回收租约。

        将真实时间等待替换为修改虚构记录的到期时间。
        """

        def dispatch(self, event_id, target, payload_hash):
            """让前一任持有者的回执迟于新租约完成。

            模拟已发送后网络阻塞的两种结果。
            """
            with session_scope(factory) as session:
                session.execute(
                    update(OutboxDelivery).values(lease_expires=datetime.now(UTC) - timedelta(1))
                )
            OutboxRelay(engine, successor).deliver_batch(session_scope)
            if failed:
                raise ConnectionError()

    relay = OutboxRelay(engine, LateTransport())
    with session_scope(factory) as session:
        _enqueue(relay, session)
    assert relay.deliver_batch(session_scope) == 0
    assert successor.delivered == [("e1", "index")]
    with session_scope(factory) as session:
        row = session.scalars(select(OutboxDelivery)).one()
        assert row.status == OutboxStatus.DELIVERED and row.fence == 2
        assert row.last_error is None and row.next_retry_at is None
        assert row.lease_expires is None and row.lease_owner is None


def test_tc010_neg_unexpired_lease_and_expired_ack(store):
    """仍有效的租约不能抢占，过期回执即使尚未被接管也无效。

    超时后下一轮重新投递，逐行增加栅栏。
    """
    engine, factory = store

    class ExpiringTransport:
        """在发送完成前令租约过期。

        不通过等待实际超时测试时序。
        """

        def dispatch(self, event_id, target, payload_hash):
            """将本次租约过期时间移动到过去。

            必须在回写时重新判断有效期。
            """
            with session_scope(factory) as session:
                session.execute(
                    update(OutboxDelivery).values(lease_expires=datetime.now(UTC) - timedelta(1))
                )

    relay = OutboxRelay(engine, ExpiringTransport())
    with session_scope(factory) as session:
        _enqueue(relay, session)
        session.flush()
        session.execute(
            update(OutboxDelivery).values(
                status=OutboxStatus.LEASED,
                lease_owner="previous",
                lease_expires=datetime.now(UTC) + timedelta(1),
                fence=70,
            )
        )
    assert relay.deliver_batch(session_scope) == 0
    with session_scope(factory) as session:
        session.execute(
            update(OutboxDelivery).values(lease_expires=datetime.now(UTC) - timedelta(1))
        )
    assert relay.deliver_batch(session_scope) == 0
    assert OutboxRelay(engine).deliver_batch(session_scope) == 1
    with session_scope(factory) as session:
        assert session.scalar(select(OutboxDelivery.fence)) == 72


def test_tc010_neg_receipt_replay_and_out_of_order(store):
    """新版本先到时旧版本和相同版本同摘要均不再产生投影。

    同版本不同摘要、错租户、错目标或伪造摘要必须明确失败。
    """
    engine, factory = store
    relay = OutboxRelay(engine)
    digest = payload_hash_of({"v": 2})
    with session_scope(factory) as session:
        _enqueue(relay, session)
        for name in ["e2", "duplicate"]:
            _enqueue(relay, session, name, version=2, value=2)
        _enqueue(relay, session, "conflict", version=2, value=3)
        _enqueue(relay, session, "e2", target="cache", version=2, value=2)
        assert relay.consume_dedup(session, TENANT, "index", "e2", digest)
        assert not relay.consume_dedup(session, TENANT, "index", "e2", digest)
        assert not relay.consume_dedup(session, TENANT, "index", "duplicate", digest)
        assert not relay.consume_dedup(session, TENANT, "index", "e1", payload_hash_of({"v": 1}))
        assert relay.consume_dedup(session, TENANT, "cache", "e2", digest)
    for tenant, target, event, value in [
        (TENANT, "index", "conflict", 3),
        (TENANT, "index", "e2", 5),
        (uuid4(), "index", "e2", 2),
        (TENANT, "secret", "e2", 2),
    ]:
        with pytest.raises(DomainError), session_scope(factory) as session:
            relay.consume_dedup(session, tenant, target, event, payload_hash_of({"v": value}))
    with session_scope(factory) as session:
        assert session.scalars(select(InboxReceipt.event_id)).all() == ["e2", "e2"]
        assert len(session.scalars(select(OutboxEvent)).all()) == 4


def test_tc010_neg_scheduler_rejects_memory_in_dev(store):
    """非测试调度器拒绝把投递记到进程内。

    无可用真实传输时禁止把事件置为已投递。
    """
    engine, factory = store
    settings = Settings(
        _env_file=None,
        environment=Environment.DEV,
        database_url=str(engine.url),
        broker_url="memory://",
    )
    with session_scope(factory) as session:
        _enqueue(OutboxRelay(engine), session)
    with pytest.raises(RuntimeError):
        run_scheduler(settings, max_cycles=1)
    with session_scope(factory) as session:
        assert session.scalar(select(OutboxDelivery.status)) == OutboxStatus.PENDING
