"""验证记忆能力按需装配和请求级身份隔离。

在离线应用上核对公开合同，不创建业务账户或访问真实服务。
"""

from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from industrial_ai.bootstrap.memory import install_memory
from industrial_ai.platform.security.pg_access import PgAccess

pytestmark = pytest.mark.contract


def test_memory_router_rejects_cached_identity():
    """缺凭据不能调用解析器，上一请求的追踪号不得穿透边界。

    申请本次请求时再次解析，且不在错误响应里泄露凭据。
    """
    app = FastAPI()
    prior = Mock(spec=PgAccess, trace_id=uuid4(), project_id=uuid4())
    authenticate = Mock(return_value=prior)
    install_memory(app, Mock(), authenticate, Mock())
    paths = app.openapi()["paths"]
    assert sum(len(methods) for methods in paths.values()) == 5
    assert "get" in paths["/api/v1/memories"]
    url = "/api/v1/memories?agent_id=00000000-0000-4000-8000-000000000001&kind=project&purpose=qa"
    with TestClient(app) as client:
        assert client.get(url).status_code == 401
        authenticate.assert_not_called()
        reply = client.get(url, headers={"Authorization": "Bearer offline-only"})
    assert reply.status_code == 401
    assert "offline-only" not in reply.text
    authenticate.assert_called_once()
    assert str(authenticate.call_args.args[-1]) == reply.headers["X-Trace-Id"]
