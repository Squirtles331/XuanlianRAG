"""同一 FastAPI 应用内的跨工作包路由合同。

不提供任何默认凭据或执行器。验签前不得构造业务服务。
"""

from uuid import uuid4

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.industrial import IndustrialPorts
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog


def unavailable(*args):
    """任何意外服务调用都导致测试失败。

    无凭据或身份不合法时不得进入业务边界。
    """
    pytest.fail("意外构造了业务服务")


def settings():
    """创建只用于枚举 HTTP 合同的测试配置。

    不实际连接数据库或外部服务。
    """
    return Settings(
        _env_file=None, environment="test", database_url="postgresql+psycopg://127.0.0.1:1/unused"
    )


def all_ports():
    """提供显式的服务工厂，验证所有路由能共同注册。

    未经认证的请求只能观察到统一错误结构。
    """
    return IndustrialPorts(
        nodes=NodeCatalog(),
        publisher=unavailable,
        facts=unavailable,
        snapshots=unavailable,
        workbench=unavailable,
        delivery=unavailable,
        experience=unavailable,
    )


def test_missing_dependencies_close_routes():
    """缺失依赖时不引入冒用其他身份的备用服务。

    快照、发布、工业任务以及已有的任务中心分别检查。
    """
    with pytest.raises(ValueError):
        IndustrialPorts(snapshots=unavailable)
    with pytest.raises(ValueError):
        IndustrialPorts(publisher=unavailable)
    with pytest.raises(ValueError):
        create_app(settings(), industrial=all_ports())
    app = create_app(
        settings(), agent_access=unavailable, industrial=IndustrialPorts(workbench=unavailable)
    )
    paths = app.openapi()["paths"]
    assert "/api/v1/workbench" in paths
    assert "/api/v1/runs/{run_id}/events" in paths
    assert "/api/v1/analyses/runs" not in paths
    assert "/api/v1/workflows" not in paths
    assert "/api/v1/fact-snapshots" not in paths
    assert "/api/v1/workbench" not in create_app(settings()).openapi()["paths"]


def test_openapi_has_one_route_per_operation():
    """完整组合中 SSE 和所有业务操作只有一个生产者。

    同时比对实际路由表与 OpenAPI，避免重复路径被字典覆盖。
    """
    app = create_app(
        settings(), agent_access=unavailable, agent_runs=unavailable, industrial=all_ports()
    )
    routes = [
        (r.path, m)
        for r in iter_route_contexts(app.routes)
        if r.path and r.path.startswith("/api/v1/")
        for m in r.original_route.methods
    ]
    assert len(routes) == len(set(routes))
    paths = app.openapi()["paths"]
    ops = [
        op["operationId"]
        for path, verbs in paths.items()
        if path.startswith("/api/v1/")
        for op in verbs.values()
    ]
    assert len(ops) == len(set(ops)) == len(routes)
    for suffix in (
        "node-types",
        "workflows",
        "workflows/{workflow_id}/compile",
        "fact-candidates",
        "fact-snapshots",
        "materials",
        "artifacts/{artifact_id}/download",
        "workbench",
        "experience-candidates",
        "runs/{run_id}/events",
        "analyses/runs",
        "diagnoses/runs",
        "plans/runs",
        "materials/runs",
    ):
        assert "/api/v1/" + suffix in paths


@pytest.mark.parametrize(
    "path",
    [
        "node-types",
        "workflows",
        "fact-candidates",
        "materials/{id}",
        "workbench",
        "experience-candidates/{id}",
    ],
)
def test_auth_required_before_service_construction(path):
    """没有可信身份不得创建领域服务或泄露认证原文。

    使用无效身份对象还原服务端凭据解析误配。
    """
    app = create_app(
        settings(), agent_access=lambda *_: object(), agent_runs=unavailable, industrial=all_ports()
    )
    with TestClient(app) as client:
        url = "/api/v1/" + path.format(id=uuid4())
        for headers in ({}, {"Authorization": "Bearer rejected-example"}):
            result = client.get(url, headers=headers)
            assert result.status_code == 401
            assert result.json()["trace_id"] == result.headers["X-Trace-Id"]
            assert "rejected-example" not in result.text
