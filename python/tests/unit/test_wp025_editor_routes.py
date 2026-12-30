"""编辑器读取端的认证、分页和文档合同。

使用真实路由和请求校验，非法请求不得访问业务工厂。
"""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from industrial_ai.interfaces.workflow_releases import workflow_releases_router
from industrial_ai.interfaces.workflows import workflows_router

pytestmark = pytest.mark.unit


@pytest.fixture
def editor_routes():
    """绑定生产路由但不接数据库。

    本组只验证请求边界，需要业务数据的流程在数据库集成用例中执行。
    """
    app = FastAPI()
    app.include_router(workflows_router(lambda *_: pytest.fail("非法请求不能查询工作流")))
    app.include_router(workflow_releases_router(lambda *_: pytest.fail("非法请求不能查询编译件")))
    with TestClient(app) as client:
        yield client


def test_read_contracts_need_authentication(editor_routes):
    """重开、分页和编译概览属于受保护的只读操作。

    每个路径可在 OpenAPI 查询，拒绝响应不能在浏览器缓存。
    """
    paths = editor_routes.get("/openapi.json").json()["paths"]
    for action in ("validate", "debug", "compile"):
        operation = paths[f"/api/v1/workflows/{{workflow_id}}/{action}"]["post"]
        assert any(
            p["name"] == "Idempotency-Key" and p["required"] for p in operation["parameters"]
        )
    for suffix in ("", "/revisions", "/revisions/{revision_id}/compilation"):
        pattern = "/api/v1/workflows/{workflow_id}" + suffix
        assert "get" in paths.get(pattern, {})
        response = editor_routes.get(pattern.format(workflow_id=uuid4(), revision_id=uuid4()))
        assert response.status_code == 401
        assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize(
    "query",
    [
        "limit=0",
        "limit=51",
        "cursor=0",
        "cursor=-1",
        "cursor=2147483648",
        "cursor=5&cursor=9",
        "tenant_id=1",
    ],
)
def test_history_rejects_bad_query_before_lookup(editor_routes, query):
    """不可通过分页参数覆盖项目或放宽范围。

    非法边界和重复游标在查询授权前拒绝。
    """
    response = editor_routes.get(
        f"/api/v1/workflows/{uuid4()}/revisions?{query}",
        headers={"Authorization": "Bearer example"},
    )
    assert response.status_code in (400, 422)
