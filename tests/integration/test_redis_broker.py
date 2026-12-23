"""真实 Redis broker 集成测试（TC-010-INTEGRATION-1）。

内容：真实 Redis 传输投递/消费、重复投递幂等去重、broker 不可达
失败退避、Celery 应用对接真实 broker 的消息投递。
前提：INDUSTRIAL_TEST_REDIS_URL 指向可达的真实 Redis 实例。
"""

import os
from uuid import UUID

import pytest

from industrial_ai.bootstrap.settings import Environment, Settings
from industrial_ai.bootstrap.worker import create_celery_app
from industrial_ai.infrastructure.outbox import OutboxRelay
from industrial_ai.infrastructure.persistence.base import (
    create_engine_from_settings,
    session_scope,
)
from industrial_ai.infrastructure.persistence.models import Base
from industrial_ai.infrastructure.queue import RedisTransport

# 本文件全部用例属 INTEGRATION 轨（默认离线门禁不执行）。
pytestmark = pytest.mark.integration


def _clean_tables(engine) -> None:
    """清空运行时与投递表：集成库跨运行持久，保证用例幂等可重跑。"""
    from sqlalchemy import text

    with engine.begin() as conn:
        for table in (
            "inbox_receipt",
            "outbox_delivery",
            "outbox_event",
            "execution_receipt",
            "human_action_request",
            "task_event",
            "runtime_variable",
            "step_attempt",
            "step_run",
            "task_run",
            "task",
        ):
            conn.execute(text(f"TRUNCATE TABLE {table} CASCADE"))


REDIS_URL = os.environ.get("INDUSTRIAL_TEST_REDIS_URL", "redis://localhost:6399/0")
TENANT = UUID("11111111-1111-1111-1111-111111111111")


def _redis_client():
    """构建真实 Redis 客户端；实例不可达时显式 skip（BLOCKED）。"""
    import redis as redis_lib

    client = redis_lib.Redis.from_url(REDIS_URL, socket_connect_timeout=2)
    try:
        client.ping()
    except Exception as exc:
        pytest.skip(f"真实 Redis 实例不可达（{type(exc).__name__}），集成轨 BLOCKED")
    return client


def test_redis_transport_real_dispatch_and_pop() -> None:
    """POS：真实 Redis 投递后可按原序消费，载荷仅含标识与摘要。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    client = _redis_client()
    client.flushdb()
    transport = RedisTransport(REDIS_URL)
    transport.dispatch("evt-r1", "interactive", "a" * 64)
    transport.dispatch("evt-r2", "interactive", "b" * 64)
    first = transport.pop("interactive")
    second = transport.pop("interactive")
    assert first == {"event_id": "evt-r1", "target": "interactive", "payload_hash": "a" * 64}
    assert second["event_id"] == "evt-r2"
    assert transport.pop("interactive") is None


def test_redis_relay_end_to_end_with_dedup() -> None:
    """POS：outbox→真实 Redis→inbox 去重全链路（至少一次+幂等消费）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    _redis_client().flushdb()
    pg_settings = Settings(
        environment=Environment.TEST,
        database_url=os.environ.get(
            "INDUSTRIAL_TEST_PG_URL",
            "postgresql+psycopg://postgres@localhost:54329/s01_migration_test",
        ),
    )
    engine = create_engine_from_settings(pg_settings)
    _clean_tables(engine)
    _clean_tables(engine)
    Base.metadata.create_all(engine)
    relay = OutboxRelay(engine, RedisTransport(REDIS_URL))
    factory_pg = __import__(
        "industrial_ai.infrastructure.persistence.base",
        fromlist=["make_session_factory"],
    ).make_session_factory(engine)
    with session_scope(factory_pg) as session:
        relay.enqueue(
            session,
            tenant_id=TENANT,
            event_id="evt-redis-1",
            aggregate_type="task_run",
            aggregate_id=TENANT,
            aggregate_version=1,
            operation="run.created",
            payload={"k": "v"},
            target="interactive",
        )
    assert relay.deliver_batch(session_scope) == 1
    # 消费侧：首次消费执行投影，broker 重复投递被 inbox 去重拒绝。
    item = RedisTransport(REDIS_URL).pop("interactive")
    assert item is not None and item["event_id"] == "evt-redis-1"
    with session_scope(factory_pg) as session:
        assert (
            relay.consume_dedup(
                session, TENANT, "interactive", item["event_id"], item["payload_hash"]
            )
            is True
        )
        assert (
            relay.consume_dedup(
                session, TENANT, "interactive", item["event_id"], item["payload_hash"]
            )
            is False
        )


def test_redis_unreachable_marks_failure_with_backoff() -> None:
    """NEG：broker 不可达时投递失败并记录退避，不伪装成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    pg_settings = Settings(
        environment=Environment.TEST,
        database_url=os.environ.get(
            "INDUSTRIAL_TEST_PG_URL",
            "postgresql+psycopg://postgres@localhost:54329/s01_migration_test",
        ),
    )
    engine = create_engine_from_settings(pg_settings)
    Base.metadata.create_all(engine)
    # 指向必然不可达端口，触发真实失败路径。
    dead_transport = RedisTransport("redis://localhost:6390/0")
    relay = OutboxRelay(engine, dead_transport)
    factory_pg = __import__(
        "industrial_ai.infrastructure.persistence.base",
        fromlist=["make_session_factory"],
    ).make_session_factory(engine)
    with session_scope(factory_pg) as session:
        relay.enqueue(
            session,
            tenant_id=TENANT,
            event_id="evt-dead-1",
            aggregate_type="task_run",
            aggregate_id=TENANT,
            aggregate_version=1,
            operation="run.created",
            payload={"k": "v"},
            target="interactive",
        )
    assert relay.deliver_batch(session_scope) == 0
    from sqlalchemy import select

    from industrial_ai.infrastructure.persistence.models import OutboxDelivery

    with session_scope(factory_pg) as session:
        row = session.execute(
            select(OutboxDelivery).where(OutboxDelivery.event_id == "evt-dead-1")
        ).scalar_one()
        # PG 返回原生 str，sqlite 可能返回枚举；统一按值断言。
        status = getattr(row.status, "value", row.status)
        assert status == "failed"
        assert row.next_retry_at is not None


def test_celery_app_accepts_real_redis_broker() -> None:
    """POS：Celery 应用对接真实 broker 并投递真实消息（队列可见）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    client = _redis_client()
    client.flushdb()
    settings = Settings(environment=Environment.TEST, broker_url=REDIS_URL)
    app = create_celery_app(settings)

    @app.task(name="s01.integration.noop")
    def noop() -> str:
        return "ok"

    noop.apply_async()
    # 真实 broker 上消息可见（无 worker 消费时滞留在队列，验证传输真实生效）。
    keys = client.keys("celery*")
    assert keys, "消息未进入真实 broker 队列"
