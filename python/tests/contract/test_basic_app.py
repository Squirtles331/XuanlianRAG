"""基础组合根的最小可用合同。

不加载客户配置，不以假认证或默认许可打开写入功能。
"""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from tests.contract.test_compat_app import settings, unavailable

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.industrial import IndustrialPorts
from industrial_ai.runtime.agent_runtime.workbench import Entry

pytestmark = pytest.mark.contract


def test_designer_and_workbench_require_explicit_identity():
    """基础版不依赖额外执行器即可设计流程和查看任务。

    身份缺失时阻止装配，不提供默认用户或开放匿名访问。
    """
    ports = IndustrialPorts.basic()
    with pytest.raises(ValueError):
        create_app(settings(), industrial=ports)
    app = create_app(settings(), agent_access=unavailable, industrial=ports)
    routes = app.openapi()["paths"]
    root = "/api/v1/workflows/{workflow_id}"
    for key in ("validate", "compile"):
        assert root + "/" + key in routes
    for key in ("debug", "releases", "rollback"):
        assert root + "/" + key not in routes
    assert "/api/v1/workbench" in routes
    assert "/api/v1/feedback" not in routes
    assert "/api/v1/materials/runs" not in routes
    assert "/api/v1/sessions/{session_id}/summaries" not in routes
    with TestClient(app) as client:
        for path in ("workbench", "node-types", "workflows"):
            response = client.get("/api/v1/" + path)
            assert response.status_code == 401
            assert response.headers["cache-control"] == "no-store"


def test_basic_rejects_ambiguous_entry():
    """相同智能体、发布和用途不能同时指向不同业务场景。

    入口仅由服务端提供，项目授权仍在每次请求读取时校验。
    """
    entry = Entry(
        scene="writing",
        agent_id=uuid4(),
        release_id=uuid4(),
        purpose="write",
        profile_digest="a" * 64,
        label="材料",
    )
    with pytest.raises(ValueError):
        IndustrialPorts.basic(entries=(entry, entry.model_copy(update={"scene": "analysis"})))
    with pytest.raises(ValueError):
        IndustrialPorts.basic(entries=(entry.model_copy(update={"scene": "other"}),))


def test_no_execution_provider_cannot_advertise_active_entry():
    """配置了需要提交的场景就必须有相应的运行工厂。

    没有运行工厂时仍可单独提供纯设计和最近活动视图。
    """
    entry = Entry(
        scene="analysis",
        agent_id=uuid4(),
        release_id=uuid4(),
        purpose="analysis",
        profile_digest="f" * 64,
        label="分析",
    )
    with pytest.raises(ValueError):
        create_app(
            settings(), agent_access=unavailable, industrial=IndustrialPorts.basic(entries=(entry,))
        )
