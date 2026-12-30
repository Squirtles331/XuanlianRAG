"""通过已装配的 HTTP 接口验证编辑、重开和调试链路。

仅使用独立 PostgreSQL 测试库和合成项目授权，不启动任务或访问模型。
"""

import os
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.industrial import IndustrialPorts
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.compiler import Compiler
from industrial_ai.runtime.workflow_definition.release import WorkflowPublisher
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp025_workflows import example

pytestmark = pytest.mark.integration
BASE = "/api/v1/workflows"


@pytest.fixture
def editor(fx):
    """注入实际 M07 编译器和同一请求主体的 M04 读取端。

    仅启用固定的入口和出口，不生成批准或验收结果。
    """
    settings = Settings(
        _env_file=None, environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]
    )
    ports = IndustrialPorts(
        nodes=NodeCatalog(),
        publisher=lambda registry, releases: WorkflowPublisher(
            registry,
            releases,
            compiler=lambda _: Compiler(registry.catalog),
            dependencies=lambda *_: (),
            verified=lambda *_: False,
        ),
    )
    app = create_app(settings, agent_access=fx.authenticate, industrial=ports)
    with TestClient(app, headers={"Authorization": "Bearer " + fx.jti}) as client:
        yield client


def create(editor, key):
    """用正式写接口登记新定义。

    授权独立于创建，禁止把创建收据当成读权限。
    """
    response = editor.post(
        BASE, json={"workflow_key": key, "name": "资料提要"}, headers={"Idempotency-Key": key}
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["workflow_id"])


def save(editor, url, version, body):
    """追加草稿并重放请求，确认没有产生重复版本。

    布局和业务定义以同一并发条件保存。
    """
    command = {
        "json": {"expected_revision": version, "revision": body},
        "headers": {"Idempotency-Key": f"save-{version}"},
    }
    response = editor.post(url + "/revisions", **command)
    assert response.status_code == 201, response.text
    assert editor.post(url + "/revisions", **command).json() == response.json()
    return response.json()


def test_reopen_and_compile_from_visible_list(fx, editor):
    """模拟关闭编辑器后只用列表重新打开，并从修订历史还原旧布局。

    布局更新不改变执行语义，旧版读取不能被新版本或其他工作流的编译记录替代。
    """
    workflow = create(editor, "outline")
    url = f"{BASE}/{workflow}"
    for path in (url, url + "/revisions"):
        assert editor.get(path).status_code == 403
    fx.grant(workflow)
    empty = editor.get(url)
    assert empty.status_code == 200, empty.text
    assert empty.json()["latest"] is None
    assert editor.get(url + "/revisions").json()["items"] == []
    body = example()
    first = save(editor, url, empty.json()["workflow"]["row_version"], body)
    body["layout"] = {"entry": {"x": 12, "y": -24, "style": "compact"}}
    second = save(editor, url, first["row_version"], body)
    assert second["semantic_digest"] == first["semantic_digest"]
    (visible,) = editor.get(BASE).json()["items"]
    reopened = editor.get(f"{BASE}/{visible['workflow_id']}")
    assert reopened.status_code == 200, reopened.text
    assert reopened.headers["Cache-Control"] == "no-store"
    data = reopened.json()
    assert data["workflow"] == visible
    latest = data["latest"]
    assert latest["revision_id"] == second["revision_id"]
    assert latest["revision"]["layout"] == body["layout"]
    history = editor.get(url + "/revisions", params={"limit": 1}).json()
    (row,) = history["items"]
    assert row["revision_id"] == latest["revision_id"] and row["semantic_version"] == "1.0.0"
    assert "revision" not in row and history["next_cursor"] == 2
    # 分页期间有新修订，新版本不应导致旧条目重复，也不应混淆当前保存条件。
    graph = latest["revision"]
    graph["layout"] = {"done": {"x": 77, "y": 13, "style": "wide"}}
    third = save(editor, url, latest["row_version"], graph)
    older = editor.get(
        url + "/revisions", params={"limit": 1, "cursor": history["next_cursor"]}
    ).json()
    (old,) = older["items"]
    assert old["revision_id"] == first["revision_id"] and older["next_cursor"] is None
    original = editor.get(url + "/revisions/" + old["revision_id"]).json()
    assert not original["revision"]["layout"] and original["row_version"] == third["row_version"]
    assert editor.get(url).json()["latest"]["revision"]["layout"] == graph["layout"]
    selected = {"revision_id": latest["revision_id"]}
    exact = url + "/revisions/" + latest["revision_id"]
    assert editor.get(exact).json()["revision"]["layout"] == body["layout"]
    assert editor.post(url + "/validate", json=selected).status_code == 400
    assert editor.post(
        url + "/validate", json=selected, headers={"Idempotency-Key": "check"}
    ).json() == {"errors": []}
    assert editor.get(exact + "/compilation").status_code == 409
    compiled = editor.post(url + "/compile", json=selected, headers={"Idempotency-Key": "compile"})
    assert compiled.status_code == 200, compiled.text
    overview = editor.get(exact + "/compilation")
    assert overview.status_code == 200, overview.text
    assert overview.json()["ir_digest"] == compiled.json()["ir_digest"]
    assert overview.json()["order"] == ["entry", "done"]
    assert overview.json()["dependencies"] == {"entry": [], "done": ["entry"]}
    assert "graph" not in overview.json() and "permission_digests" not in overview.json()
    assert (
        editor.get(url + "/revisions/" + first["revision_id"] + "/compilation").status_code == 409
    )
    debug = editor.post(
        url + "/debug",
        json={**selected, "mode": "validate", "node_id": "done"},
        headers={"Idempotency-Key": "debug"},
    )
    assert debug.status_code == 200, debug.text
    assert debug.json()["watermark"] == "VALIDATE_ONLY"
    assert debug.json()["ir_digest"] == overview.json()["ir_digest"]
    assert not debug.json()["production_write"]
    other = create(editor, "alternate")
    fx.grant(other)
    assert editor.get(f"{BASE}/{other}/revisions/{latest['revision_id']}").status_code == 403
    fx.remove(workflow)
    fx.grant(workflow, (Action.READ,))
    assert editor.get(exact + "/compilation").status_code == 200
    assert (
        editor.post(
            url + "/compile", json=selected, headers={"Idempotency-Key": "compile"}
        ).status_code
        == 403
    )
    fx.remove(workflow)
    for path in (url, url + "/revisions", exact, exact + "/compilation"):
        assert editor.get(path).status_code == 403
    assert (
        editor.post(
            url + "/debug",
            json={**selected, "mode": "validate", "node_id": "done"},
            headers={"Idempotency-Key": "debug"},
        ).status_code
        == 403
    )


def test_reopen_draft_and_repair_without_overwriting_history(fx, editor):
    """不完整草稿可重新打开，修复后形成独立可编译版本。

    原始失败诊断保持可查，过期页面不得覆盖已保存的修改。
    """
    workflow = create(editor, "repair")
    fx.grant(workflow)
    url = f"{BASE}/{workflow}"
    draft = example()
    draft["edges"] = []
    old = save(editor, url, 1, draft)
    first = {"revision_id": old["revision_id"]}
    invalid = editor.post(url + "/validate", json=first, headers={"Idempotency-Key": "draft-check"})
    assert invalid.status_code == 200 and invalid.json()["errors"]
    reopened = editor.get(url).json()["latest"]
    fixed = reopened["revision"]
    fixed["edges"] = example()["edges"]
    fixed["semantic_version"] = "1.0.1"
    new = save(editor, url, reopened["row_version"], fixed)
    assert editor.post(
        url + "/validate",
        json={"revision_id": new["revision_id"]},
        headers={"Idempotency-Key": "repaired-check"},
    ).json() == {"errors": []}
    assert (
        editor.post(
            url + "/validate", json=first, headers={"Idempotency-Key": "draft-check"}
        ).json()
        == invalid.json()
    )
    stale = editor.post(
        url + "/revisions",
        json={"expected_revision": reopened["row_version"], "revision": fixed},
        headers={"Idempotency-Key": "stale"},
    )
    assert stale.status_code == 409
    assert editor.get(url).json()["latest"]["revision_id"] == new["revision_id"]
