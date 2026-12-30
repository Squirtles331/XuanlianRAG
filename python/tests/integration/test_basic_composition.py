"""面向基础版装配的 HTTP 到 PostgreSQL 联合验证。

不注入额外工作台和编译器，只使用测试库的合成身份和固定发布。
"""

from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.industrial import IndustrialPorts
from industrial_ai.runtime.agent_runtime.workbench import Entry
from industrial_ai.runtime.task_engine.contracts import ControlRun
from tests.integration.test_compat_registry import config
from tests.integration.test_wp020_tasks import setup_task as setup_task
from tests.integration.test_wp024_agent_runs import _Fixture
from tests.integration.test_wp025_editor import BASE, create, save
from tests.unit.test_wp025_workflows import example

pytestmark = pytest.mark.integration
DASH = "/api/v1/workbench"


def client_for(fx, entries=(), runs=None):
    """入口只来自服务端，实际认证按请求重新绑定。

    工厂未配运行服务时只查看已有任务与编辑流程。
    """
    app = create_app(
        config(),
        agent_access=fx.authenticate,
        industrial=IndustrialPorts.basic(entries=entries),
        agent_runs=runs,
    )
    return TestClient(app, headers={"Authorization": "Bearer " + fx.jti})


def test_read_activity_retry_and_revoke(setup_task):
    """在重试后只显示最新根运行，且不透传输入或任务正文。

    撤销来源和项目访问权时分别隐藏该项和拒绝整个请求。
    """
    fx, svc, task = setup_task
    with client_for(fx) as client:
        empty = {"project_id": str(fx.project), "entries": [], "items": []}
        assert client.get(DASH).json() == empty
        first = svc.create(task, "one")
        run = UUID(first["run_id"])
        reply = client.get(DASH)
        assert reply.status_code == 200, reply.text
        item = {
            "kind": "task",
            "ref": first["task_id"],
            "run_id": str(run),
            "revision": svc.get_run(run)["row_version"],
        }
        assert reply.json() == empty | {"items": [item]}
        cancelled = svc.control(
            run, "cancel", ControlRun(expected_revision=item["revision"]), "cancel"
        )
        retry = svc.control(
            run, "retry", ControlRun(expected_revision=cancelled["row_version"]), "retry"
        )
        (visible,) = client.get(DASH).json()["items"]
        assert visible["run_id"] == retry["run_id"] != str(run)
        second = svc.create(task, "two")
        assert client.get(DASH, params={"limit": 1}).json()["items"][0]["ref"] == second["task_id"]
        fx.remove(task.input_ref)
        assert client.get(DASH).json() == empty
        fx.remove(fx.project)
        assert client.get(DASH).status_code == 403


@pytest.mark.parametrize("withdraw", ["agent", "release", "suspended"])
def test_submit_once_from_registered_scene(setup_task, withdraw):
    """提交受理即能回到工作台查看同一任务。

    重放不调用模型，未配置场景不向用户展示。
    """
    fx, _, task = setup_task
    runner = _Fixture(fx)
    entry = Entry(
        scene="writing",
        label="编写",
        agent_id=task.agent_id,
        release_id=task.release_id,
        purpose=task.purpose,
        profile_digest=fx.service.resolve(task.agent_id, task.purpose, task.release_id)["digest"],
    )
    with client_for(fx, (entry,), runner.create) as client:
        assert not any(
            path in client.get("/openapi.json").json()["paths"]
            for path in ("/api/v1/analyses/runs", "/api/v1/plans/runs")
        )
        assert client.get(DASH).json()["entries"] == [entry.model_dump(mode="json")]
        body = runner.request(task) | {"agent_id": str(task.agent_id)}
        url = "/api/v1/materials/runs"
        headers = {"Idempotency-Key": "material"}
        reply = client.post(url, json=body, headers=headers)
        assert reply.status_code == 202, reply.text
        assert client.post(url, json=body, headers=headers).json() == reply.json()
        (shortcut,) = client.get(DASH).json()["items"]
        assert shortcut["run_id"] == reply.json()["run_id"] and not runner.requests
        if withdraw == "suspended":
            fx.m04.suspend(task.release_id)
            hidden = client.get(DASH)
            assert hidden.status_code == 200
            assert hidden.json()["items"] == hidden.json()["entries"] == []
            assert client.post(url, json=body, headers=headers).status_code == 409
            fx.m04.resume(task.release_id)
            assert client.get(DASH).json()["items"] == [shortcut]
            return
        if withdraw == "release":
            fx.m04.revoke(task.release_id)
        else:
            fx.remove(task.agent_id)
        revoked = client.get(DASH)
        assert revoked.json()["items"] == revoked.json()["entries"] == []
        assert client.post(url, json=body, headers=headers).status_code == 403


def test_feedback_target_bound_to_live_request(setup_task):
    """有反馈来源端口时，写入和回读必须使用各自的实时主体。

    旧的写入凭证不能保证在反馈对象撤权后继续访问。
    """
    from industrial_ai.platform.security.contracts import Action
    from tests.integration.test_basic_workbench import _submit
    from tests.unit.test_wp066_experience import proposal

    fx, _, _ = setup_task
    traces = set()

    def target(conn, access, data):
        """在同一连接核对本次请求的合成答复引用。

        记录请求追踪号以验证未复用写入身份。
        """
        traces.add(access.trace_id)
        access.authorize(conn, data.result_id, Action.READ, str(data.expected_revision))
        return True

    app = create_app(
        config(),
        agent_access=fx.authenticate,
        industrial=IndustrialPorts.basic(feedback_target=target),
    )
    with TestClient(app, headers={"Authorization": "Bearer " + fx.jti}) as client:
        ref, data = _submit(client, fx, proposal().source)
        path = "/api/v1/feedback/" + ref
        assert client.get(path).status_code == 200
        assert len(traces) == 2
        fx.remove(data.result_id)
        assert client.get(path).status_code == 403


def test_save_reopen_and_compile_with_control_nodes(setup_task):
    """使用内置控制节点从空白工作流走到可读取的编译版本。

    真实业务节点保持关闭，撤权后不返回已编译信息。
    """
    fx, _, _ = setup_task
    with client_for(fx) as client:
        nodes = client.get("/api/v1/node-types").json()
        assert len(nodes) == 20 and sum(item["enabled"] for item in nodes) == 6
        workflow = create(client, "basic")
        fx.grant(workflow)
        url = f"{BASE}/{workflow}"
        saved = save(client, url, client.get(url).json()["workflow"]["row_version"], example())
        selected = {"revision_id": saved["revision_id"]}
        assert client.get(url).json()["latest"]["revision_id"] == selected["revision_id"]
        for operation in ("validate", "compile"):
            result = client.post(
                url + "/" + operation, json=selected, headers={"Idempotency-Key": operation}
            )
            assert result.status_code == 200, result.text
        path = url + "/revisions/" + selected["revision_id"] + "/compilation"
        assert client.get(path).json()["ir_digest"] == result.json()["ir_digest"]
        fx.remove(workflow)
        assert client.get(path).status_code == 403
