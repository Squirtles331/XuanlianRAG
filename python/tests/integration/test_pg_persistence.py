"""真实 PostgreSQL 集成测试（TC-009-INTEGRATION-1）。

内容：真实 PG 迁移升级/降级/再升级演练、并发 session 与 CAS 竞争、
租户隔离约束、真实 PG 上的 Outbox 投递。
前提：INDUSTRIAL_TEST_PG_URL 指向可达的真实 PG 实例；不可达时显式 skip。
"""

import os
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from industrial_ai.bootstrap import app as bootstrap
from industrial_ai.bootstrap.settings import Environment, Settings
from industrial_ai.infrastructure.outbox import MemoryTransport, OutboxRelay
from industrial_ai.infrastructure.persistence.base import (
    create_engine_from_settings,
    make_session_factory,
    session_scope,
)
from industrial_ai.infrastructure.persistence.models import (
    Base,
    OutboxDelivery,
    OutboxStatus,
    RunStatus,
    Task,
    TaskRun,
)
from industrial_ai.infrastructure.persistence.uow import RunStateCAS

# 本文件全部用例属 INTEGRATION 轨（默认离线门禁不执行）。
pytestmark = pytest.mark.integration


PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:54329/s01_migration_test",
)
TENANT = UUID("11111111-1111-1111-1111-111111111111")
OWNER = UUID("22222222-2222-2222-2222-222222222222")


def test_shutdown_releases_only_owned_postgres_pool(monkeypatch):
    """同时启动两个应用，关闭其中一个时只回收自己的真实连接。

    保留驱动对象以验证物理连接状态，避免由垃圾回收碰巧释放资源。
    """
    settings = Settings(environment=Environment.TEST, database_url=PG_URL)
    first = create_engine_from_settings(settings)
    second = create_engine_from_settings(settings)
    engines = iter((first, second))
    monkeypatch.setattr(bootstrap, "create_engine_from_settings", lambda _: next(engines))
    try:
        with TestClient(bootstrap.create_app(settings)) as outer:
            assert outer.get("/readyz").status_code == 200
            with first.connect() as conn:
                primary = conn.connection.driver_connection
            with TestClient(bootstrap.create_app(settings)) as inner:
                assert inner.get("/readyz").status_code == 200
                with second.connect() as conn:
                    secondary = conn.connection.driver_connection
                assert not secondary.closed
            assert secondary.closed and not primary.closed
            assert outer.get("/readyz").status_code == 200
        assert primary.closed
    finally:
        first.dispose()
        second.dispose()


def _pg_engine():
    """构建真实 PG 引擎；实例不可达时显式 skip（等价 BLOCKED，不假成功）。"""
    settings = Settings(environment=Environment.TEST, database_url=PG_URL)
    engine = create_engine_from_settings(settings)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"真实 PG 实例不可达（{type(exc).__name__}），集成轨 BLOCKED")
    return engine


@pytest.fixture
def isolated_pg(monkeypatch):
    """为本例分配全新命名空间，迁移演练只触及当前测试创建的表。

    早期集成用例清理公共表会影响其他工作包，且无法安全回退已有会话。
    这里同时固定应用引擎和 Alembic 实际读取的地址，保留真实主库全部回退保护。
    """
    admin = _pg_engine()
    schema = "migration_" + uuid4().hex
    with admin.begin() as conn:
        conn.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    try:
        url = make_url(PG_URL).update_query_dict({"options": "-csearch_path=" + schema})
        scoped_url = url.render_as_string(hide_password=False)
        monkeypatch.setenv("INDUSTRIAL_DATABASE_URL", scoped_url)
        engine = create_engine_from_settings(
            Settings(environment=Environment.TEST, database_url=scoped_url)
        )
        try:
            with engine.connect() as conn:
                assert conn.scalar(text("SELECT current_schema()")) == schema
            yield engine
        finally:
            engine.dispose()
    finally:
        # 名字只由本例随机生成，CREATE 成功后才允许清理，绝不使用请求或环境提供的表名。
        with admin.begin() as conn:
            conn.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
        admin.dispose()


def test_pg_migration_upgrade_downgrade_upgrade(isolated_pg: Engine) -> None:
    """POS：真实 PG 上执行完整迁移演练（升级→降级→再升级）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from alembic import command
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")
    with isolated_pg.connect() as conn:
        assert conn.scalar(text("SELECT to_regclass('task_run')")) is not None
    command.downgrade(cfg, "base")
    with isolated_pg.connect() as conn:
        assert conn.scalar(text("SELECT to_regclass('task_run')")) is None
    command.upgrade(cfg, "head")
    # 升级后校验 alembic 版本与权威表真实存在。
    with isolated_pg.connect() as conn:
        version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        tables = {
            row[0]
            for row in conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname=current_schema()")
            )
        }
    # 从本次迁移使用的脚本目录独立读取预期版本，避免新增迁移后断言过期。
    # 空目录或多个头版本都应失败，不能用数据库自身的版本作为预期值。
    expected_head = ScriptDirectory.from_config(cfg).get_current_head()
    assert expected_head is not None
    assert version == expected_head
    assert {
        "task",
        "task_run",
        "step_run",
        "step_attempt",
        "outbox_delivery",
        "inbox_receipt",
    } <= tables


def test_pg_concurrent_cas_single_winner(isolated_pg: Engine) -> None:
    """NEG：两个并发 session 对同一 run 的 CAS 竞争只有一方成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = isolated_pg
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    with session_scope(factory) as s:
        task = Task(
            tenant_id=TENANT,
            idempotency_key="pg-cas-1",
            payload_hash="0" * 64,
            owner=OWNER,
            request_type="qa",
        )
        s.add(task)
        s.flush()
        s.add(
            TaskRun(
                tenant_id=TENANT,
                task_id=task.id,
                root_run_id=task.id,
                run_kind="workflow",
                status=RunStatus.CREATED,
            )
        )
    run_id = None
    with session_scope(factory) as s:
        run_id = s.execute(select(TaskRun.id)).scalars().first()
    # 会话 A 成功转移 CREATED→QUEUED。
    with session_scope(factory) as a:
        ok_a = RunStateCAS.transition(a, run_id, RunStatus.CREATED, RunStatus.QUEUED)
        assert ok_a is True
    # 会话 B 携带过期期望状态（CREATED）必须失败（乐观锁拒绝）。
    with session_scope(factory) as b:
        ok_b = RunStateCAS.transition(b, run_id, RunStatus.CREATED, RunStatus.QUEUED)
        assert ok_b is False


def test_pg_tenant_unique_constraint_real(isolated_pg: Engine) -> None:
    """NEG：真实 PG 唯一索引拒绝同租户重复幂等键。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = isolated_pg
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    with session_scope(factory) as s:
        s.add(
            Task(
                tenant_id=TENANT,
                idempotency_key="pg-idem-1",
                payload_hash="0" * 64,
                owner=OWNER,
                request_type="qa",
            )
        )
    with session_scope(factory) as s:
        with pytest.raises(IntegrityError):
            s.add(
                Task(
                    tenant_id=TENANT,
                    idempotency_key="pg-idem-1",
                    payload_hash="0" * 64,
                    owner=OWNER,
                    request_type="qa",
                )
            )
            s.flush()
        s.rollback()


def test_pg_outbox_relay_real_delivery(isolated_pg: Engine) -> None:
    """POS：真实 PG 上的 outbox 领取/投递/状态写回。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = isolated_pg
    Base.metadata.create_all(engine)
    transport = MemoryTransport()
    relay = OutboxRelay(engine, transport)
    factory = make_session_factory(engine)
    with session_scope(factory) as session:
        relay.enqueue(
            session,
            tenant_id=TENANT,
            event_id="pg-evt-1",
            aggregate_type="task_run",
            aggregate_id=TENANT,
            aggregate_version=1,
            operation="run.created",
            payload={"k": "v"},
            target="interactive",
        )
    count = relay.deliver_batch(session_scope)
    assert count == 1
    assert transport.delivered == [("pg-evt-1", "interactive")]
    with session_scope(factory) as session:
        row = session.execute(
            select(OutboxDelivery).where(OutboxDelivery.event_id == "pg-evt-1")
        ).scalar_one()
        assert row.status == OutboxStatus.DELIVERED
