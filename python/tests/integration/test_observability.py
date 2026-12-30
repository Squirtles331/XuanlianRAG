"""真实环境可观测性集成测试（TC-012-INTEGRATION-1）。

内容：依赖降级（PG 不可达→503 problem）、日志敏感字段脱敏、
队列探针（真实 Redis 可达性）、连接故障恢复（pool_pre_ping 重连）。
前提：真实 PG/Redis 实例（同 TC-009/010 集成环境）。
"""

import json
import logging
import os
from uuid import UUID

import pytest

pytestmark = pytest.mark.integration

TENANT = UUID("11111111-1111-1111-1111-111111111111")
PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:54329/s01_migration_test",
)
REDIS_URL = os.environ.get("INDUSTRIAL_TEST_REDIS_URL", "redis://localhost:6399/0")


def _pg_engine():
    """构建真实 PG 引擎；实例不可达时显式 skip（BLOCKED）。"""
    from sqlalchemy import text

    from industrial_ai.bootstrap.settings import Environment, Settings
    from industrial_ai.infrastructure.persistence.base import (
        create_engine_from_settings,
    )

    settings = Settings(environment=Environment.TEST, database_url=PG_URL)
    engine = create_engine_from_settings(settings)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"真实 PG 不可达（{type(exc).__name__}）")
    return engine


def test_dependency_degradation_readyz_problem() -> None:
    """NEG：PG 不可达时 readyz 503 problem 结构，不含原文/secret。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from fastapi.testclient import TestClient

    from industrial_ai.bootstrap.app import create_app
    from industrial_ai.bootstrap.settings import Environment, Settings

    dead = Settings(
        environment=Environment.TEST,
        database_url=("postgresql+psycopg://postgres@localhost:54390/s01_migration_test"),
    )
    client = TestClient(create_app(dead))
    resp = client.get("/readyz")
    assert resp.status_code == 503
    body = resp.json()
    assert body["code"] == "DEPENDENCY_UNAVAILABLE"
    # 不暴露内部连接串与主机端口原文（problem 结构脱敏）。
    assert "54390" not in json.dumps(body)


def test_log_sensitive_fields_masked_real_pipeline() -> None:
    """NEG：真实 logging 管道中敏感字段被掩码，无原文泄漏。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from industrial_ai.bootstrap.logging import JsonFormatter

    records: list[logging.LogRecord] = []

    class Capture(logging.Handler):
        """捕获记录以断言格式化输出（真实格式化器，非桩实现）。

        职责与不变式约束见模块级说明；不承载跨模块私有实现。
        """

        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    capture = Capture()
    capture.setFormatter(JsonFormatter(trace_id="tr-int", enabled=True))
    logger = logging.getLogger("industrial.integration")
    logger.addHandler(capture)
    logger.setLevel(logging.INFO)
    logger.warning(
        "投递失败",
        extra={
            "redis_url": REDIS_URL,
            "db_password": "should-not-appear",
            "attempt": 2,
        },
    )
    formatted = capture.format(records[0])
    assert "should-not-appear" not in formatted
    out = json.loads(formatted)
    assert out["fields"]["db_password"] == "***MASKED***"
    assert out["fields"]["attempt"] == 2


def test_queue_probe_real_redis_up_and_down() -> None:
    """POS/NEG：真实 Redis 探针可达判定与不可达分类。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    import redis as redis_lib

    ok = redis_lib.Redis.from_url(REDIS_URL, socket_connect_timeout=2)
    assert ok.ping() is True
    # 不可达的真实错误族：redis 客户端将底层 OSError/超时包装为
    # redis.exceptions.RedisError 子类（TimeoutError/ConnectionError）；
    # 未包装时为 OSError 族。断言覆盖真实分类而非盲 Exception。
    import redis.exceptions as redis_exc

    dead = redis_lib.Redis.from_url("redis://localhost:6390/0", socket_connect_timeout=1)
    with pytest.raises((redis_exc.RedisError, OSError, TimeoutError)):
        dead.ping()


def test_pg_connection_recovery_after_kill() -> None:
    """POS：连接被服务端终止后 pool_pre_ping 自动恢复（真实故障注入）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from sqlalchemy import text

    engine = _pg_engine()
    # 管理连接来自独立连接池，目标连接已归还原池。只终止自己的
    # 空闲连接，避免误伤同库的其他用例，也避免连接池复用管理连接而假通过。
    control = _pg_engine()
    try:
        with engine.connect() as conn:
            victim = conn.scalar(text("SELECT pg_backend_pid()"))
        with control.connect() as admin:
            assert (
                admin.scalar(text("SELECT pg_terminate_backend(:pid, 5000)"), {"pid": victim})
                is True
            )
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT pg_backend_pid()")) != victim
            assert conn.scalar(text("SELECT 1")) == 1
    finally:
        control.dispose()
        engine.dispose()
