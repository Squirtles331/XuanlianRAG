"""TC-010-INTEGRATION-1 的真实 PostgreSQL 与 Redis 投递回归。

每例只操作本地隔离库中新建的临时模式与随机队列，不清空现有库。
"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
import redis
from sqlalchemy import create_engine, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from industrial_ai.bootstrap.scheduler import run_scheduler
from industrial_ai.bootstrap.settings import Environment, Settings
from industrial_ai.contracts.errors import DomainError
from industrial_ai.infrastructure.outbox import OutboxRelay, payload_hash_of
from industrial_ai.infrastructure.persistence.base import make_session_factory, session_scope
from industrial_ai.infrastructure.persistence.models import (
    Base,
    InboxReceipt,
    OutboxDelivery,
    OutboxEvent,
    OutboxStatus,
)
from industrial_ai.infrastructure.queue import RedisTransport

pytestmark = pytest.mark.integration
TENANT = uuid4()
DOCUMENT = uuid4()


@pytest.fixture()
def stack():
    """只接受显式的本地测试连接。

    随机模式隔离表及历史故障记录，真实调度进程按相同搜索路径重新连接。
    """
    pg = make_url(os.environ["INDUSTRIAL_TEST_PG_URL"])
    broker = os.environ["INDUSTRIAL_TEST_REDIS_URL"]
    assert {pg.host, urlsplit(broker).hostname} <= {"localhost", "127.0.0.1", "::1"}
    schema = f"wp010_{uuid4().hex}"
    admin = create_engine(pg)
    scoped = pg.update_query_dict({"options": f"-csearch_path={schema}"})
    engine = create_engine(scoped)
    settings = Settings(
        _env_file=None,
        environment=Environment.DEV,
        database_url=scoped.render_as_string(hide_password=False),
        broker_url=broker,
    )
    with admin.begin() as conn:
        conn.execute(CreateSchema(schema))
    transport = RedisTransport(broker)
    try:
        Base.metadata.create_all(
            engine,
            tables=[model.__table__ for model in (OutboxEvent, OutboxDelivery, InboxReceipt)],
        )
        yield settings, engine, make_session_factory(engine), schema, transport
    finally:
        transport.close()
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        admin.dispose()
        with redis.Redis.from_url(broker, protocol=2) as client:
            client.delete(f"outbox:{schema}", f"outbox:{schema}_aux")


def _put(relay, session, target, version):
    """登记一个新的文档版本及其目标。

    同版本重复调用用于模拟发送方重试。
    """
    relay.enqueue(
        session,
        TENANT,
        f"doc-{version}",
        "document",
        DOCUMENT,
        version,
        "updated",
        {"version": version},
        target,
    )


def test_tc010_scheduler_restart_and_expired_lease(stack):
    """由调度入口恢复旧租约，核对真实 Redis 消息的字段和摘要。

    再次启动不重复投递已成功的目标，栅栏不能从一重新计数。
    """
    settings, engine, factory, target, transport = stack
    relay = OutboxRelay(engine, transport)
    with session_scope(factory) as session:
        _put(relay, session, target, 1)
        session.flush()
        session.execute(
            update(OutboxDelivery).values(
                status=OutboxStatus.LEASED,
                lease_owner="stopped",
                fence=52,
                lease_expires=datetime.now(UTC) - timedelta(minutes=5),
            )
        )
    for _ in range(2):
        run_scheduler(settings, max_cycles=1)
    assert transport.pop(target) == {
        "event_id": "doc-1",
        "target": target,
        "payload_hash": payload_hash_of({"version": 1}),
    }
    assert transport.pop(target) is None
    with session_scope(factory) as session:
        row = session.scalars(select(OutboxDelivery)).one()
        assert row.fence == 53 and row.lease_owner is None and row.lease_expires is None
        assert row.status == OutboxStatus.DELIVERED


def test_tc010_scheduler_real_redis_failure_isolation(stack):
    """在隔离键上触发真实 Redis 类型错误，另一目标照常获投。

    故障移除后重启调度器，只有到达重试时间的失败目标收到消息。
    """
    settings, engine, factory, target, transport = stack
    relay = OutboxRelay(engine, transport)
    aux = f"{target}_aux"
    with session_scope(factory) as session:
        _put(relay, session, target, 1)
        _put(relay, session, aux, 1)
    with redis.Redis.from_url(settings.broker_url, protocol=2) as client:
        client.set(f"outbox:{target}", "invalid-list", ex=120)
        run_scheduler(settings, max_cycles=1)
        client.delete(f"outbox:{target}")
    with session_scope(factory) as session:
        row = session.scalars(select(OutboxDelivery).where(OutboxDelivery.target == target)).one()
        assert row.status == OutboxStatus.FAILED and row.next_retry_at is not None
        assert row.last_error == "ResponseError" and row.lease_owner is None
        row.next_retry_at = datetime.now(UTC) - timedelta(seconds=10)
    assert transport.pop(aux)["event_id"] == "doc-1"
    assert transport.pop(target) is None
    run_scheduler(settings, max_cycles=1)
    assert transport.pop(target)["event_id"] == "doc-1"
    assert transport.pop(aux) is None


def test_tc010_parallel_claim_and_consume_reverse_order(stack):
    """不同连接同时领取并处理重复、倒序消息。

    每个版本只入队一次，两个投影事务只有一个接纳最新版本。
    """
    _, engine, factory, target, transport = stack
    relay = OutboxRelay(engine, transport)
    with session_scope(factory) as session:
        for version in range(1, 6):
            _put(relay, session, target, version)
    start = Barrier(2, timeout=10)

    def _claim(_):
        """并行启动两个真实投递器。

        每个线程创建独立数据库会话。
        """
        start.wait()
        return OutboxRelay(engine, transport).deliver_batch(session_scope)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(_claim, range(2))) == 5
    messages = [transport.pop(target) for _ in range(5)]
    assert transport.pop(target) is None
    assert {item["event_id"] for item in messages} == {f"doc-{i}" for i in range(1, 6)}
    messages.sort(key=lambda item: item["event_id"], reverse=True)
    first = messages[0]
    transport.dispatch(**first)
    duplicate = transport.pop(target)

    def _consume(item):
        """在两个真实事务内竞争写入同一回执。

        提交后另一事务只能观察到已处理状态。
        """
        with session_scope(factory) as session:
            start.wait()
            return relay.consume_dedup(session, TENANT, **item)

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(_consume, [first, duplicate])) == [False, True]
    with session_scope(factory) as session:
        for item in messages[1:]:
            assert not relay.consume_dedup(session, TENANT, **item)
        assert session.scalars(select(InboxReceipt.event_id)).all() == ["doc-5"]
    with pytest.raises(DomainError), session_scope(factory) as session:
        relay.consume_dedup(session, TENANT, target, "unknown", "a" * 64)


def test_tc010_pg_skip_locked_and_projection_rollback(stack):
    """已有事务锁住的事件不会阻塞其他目标，业务失败回滚回执。

    从真实队列重读同一消息，只有业务提交后的重放被判为重复。
    """
    _, engine, factory, target, transport = stack
    with pytest.raises(RuntimeError):
        OutboxRelay(engine)
    relay = OutboxRelay(engine, transport)
    aux = f"{target}_aux"
    with session_scope(factory) as session:
        _put(relay, session, target, 1)
        _put(relay, session, aux, 1)
    # 保持一个独立事务持锁，另一连接只能投给未被锁定的目标。
    # 给独立投递器设置超时，避免错误实现等待本用例持有的锁而挂死。
    with session_scope(factory) as blocker:
        blocker.scalar(
            select(OutboxDelivery.id).where(OutboxDelivery.target == target).with_for_update()
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(relay.deliver_batch, session_scope)
            try:
                assert result.result(timeout=5) == 1
            finally:
                blocker.rollback()
    assert transport.pop(aux, timeout=1)["event_id"] == "doc-1"
    assert transport.pop(target) is None
    assert relay.deliver_batch(session_scope) == 1
    message = transport.pop(target)
    with pytest.raises(RuntimeError, match="投影回滚"), session_scope(factory) as session:
        assert relay.consume_dedup(session, TENANT, **message)
        raise RuntimeError("投影回滚")
    transport.dispatch(**message)
    repeated = transport.pop(target)
    with session_scope(factory) as session:
        assert relay.consume_dedup(session, TENANT, **repeated)
    with session_scope(factory) as session:
        assert not relay.consume_dedup(session, TENANT, **message)


def test_tc010_pg_late_ack_after_reclaim(stack):
    """同一次崩溃恢复可能导致传输重复，但旧持有者不再写入状态。

    以两次真实 Redis 入队验证重复消费不再次提交业务效果。
    """
    settings, engine, factory, target, transport = stack
    relay = OutboxRelay(engine, transport)
    with session_scope(factory) as session:
        _put(relay, session, target, 1)

    class Interrupted:
        """在已送达和写回之间模拟调度进程长时间挂起。

        新调度器根据过期租约重新投递。
        """

        def dispatch(self, event_id, target, payload_hash):
            """发送到真实队列，提前结束本轮租约。

            新实例完成接管后才允许旧调用返回。
            """
            transport.dispatch(event_id, target, payload_hash)
            with session_scope(factory) as session:
                session.execute(
                    update(OutboxDelivery).values(
                        lease_expires=datetime.now(UTC) - timedelta(minutes=5)
                    )
                )
            run_scheduler(settings, max_cycles=1)

    assert OutboxRelay(engine, Interrupted()).deliver_batch(session_scope) == 0
    first, second = transport.pop(target), transport.pop(target)
    assert first == second and first is not None
    with session_scope(factory) as session:
        row = session.scalars(select(OutboxDelivery)).one()
        assert row.status == OutboxStatus.DELIVERED and row.fence == 2
        assert row.attempt_count == 2
        assert relay.consume_dedup(session, TENANT, **first)
        assert not relay.consume_dedup(session, TENANT, **second)
