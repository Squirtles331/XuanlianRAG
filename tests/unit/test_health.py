"""WP-007 API 骨架测试：健康/就绪探针（TC-007-POS/NEG）。

覆盖：存活/就绪语义、依赖故障 503 problem 结构、文档入口收缩。
"""

import pytest
from fastapi.testclient import TestClient

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Environment, Settings

# 本文件全部用例属 UNIT 轨（离线，禁公网）。
pytestmark = pytest.mark.unit


def _offline_test_settings() -> Settings:
    """构建离线 test 配置（探针检查仅涉及本地 sqlite）。

    返回:
        Settings: test 环境配置。
    """
    return Settings(environment=Environment.TEST)


def test_healthz_always_alive() -> None:
    """POS：存活探针不依赖外部依赖，始终 200。

    返回:
        None: 断言失败时输出响应内容。
    """
    client = TestClient(create_app(_offline_test_settings()))
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "alive"}


def test_readyz_with_local_db_ready() -> None:
    """POS：本地 sqlite 可连通时返回就绪。

    返回:
        None: 断言失败时输出响应内容。
    """
    client = TestClient(create_app(_offline_test_settings()))
    resp = client.get("/readyz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready"}


def test_readyz_dependency_down_returns_503_problem() -> None:
    """NEG：依赖不可用返回 503 + 稳定 problem 结构，绝不假就绪。

    返回:
        None: 断言失败时输出响应内容。
    """
    broken = Settings(
        environment=Environment.TEST,
        database_url="sqlite://////nonexistent/db.db",
    )
    client = TestClient(create_app(broken))
    resp = client.get("/readyz")
    assert resp.status_code == 503
    body = resp.json()
    # 稳定错误结构：code 分类、retryable 标记、脱敏明细（不暴露内部路径原文）。
    assert body["code"] == "DEPENDENCY_UNAVAILABLE"
    assert body["retryable"] is True
    assert isinstance(body["details"], list)


def test_app_documentation_endpoints_disabled() -> None:
    """POS：OpenAPI 文档入口默认关闭（避免暴露内部协议细节）。

    返回:
        None: 断言失败时输出状态码。
    """
    client = TestClient(create_app(_offline_test_settings()))
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
