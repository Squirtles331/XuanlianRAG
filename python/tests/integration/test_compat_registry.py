"""组合根与真实 PG 授权、工作流及工业任务的联合验证。

只使用现有签名夹具和库内发布，测试不触发外部推理或企业调用。
"""

import os
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.industrial import IndustrialPorts
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.engines.fact.service import FactService
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.runtime.agent_registry.service import AgentRegistry
from industrial_ai.runtime.agent_runtime.workbench import Entry, Workbench
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.service import WorkflowRegistry
from tests.integration.test_wp020_tasks import setup_task as setup_task
from tests.integration.test_wp024_agent_runs import _Fixture

pytestmark = pytest.mark.integration


def config():
    """限定使用当前进程的专用 PG 库。

    不能加载其他环境的应用配置。
    """
    return Settings(
        _env_file=None, environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]
    )


def test_workflow_and_facts_share_fresh_identity(setup_task):
    """工作流和事实读写均使用本次请求的身份。

    首次创建不会自动发放对象权限，项目权限撤销后拒绝旧命令和其他域查询。
    """
    fx, _, _ = setup_task
    headers = {"Authorization": "Bearer " + fx.jti}
    ports = IndustrialPorts(
        nodes=NodeCatalog(),
        facts=lambda engine, access: FactService(
            engine, access, lambda *_: pytest.fail(), lambda *_: pytest.fail(), lambda *_: False
        ),
    )
    with TestClient(
        create_app(config(), agent_access=fx.authenticate, industrial=ports), headers=headers
    ) as client:
        root = "/api/v1/workflows"
        send = {
            "headers": {"Idempotency-Key": "same"},
            "json": {"workflow_key": "sample", "name": "合成测试"},
        }
        assert len(client.get("/api/v1/node-types").json()) == 20
        first = client.post(root, **send)
        assert first.status_code == 201, first.text
        assert client.post(root, **send).json() == first.json()
        assert not client.get(root).json()["items"]
        fx.grant(UUID(first.json()["workflow_id"]))
        assert len(client.get(root).json()["items"]) == 1
        assert client.get("/api/v1/fact-candidates").json() == []
        fx.remove(fx.project)
        assert client.post(root, **send).status_code == 403
        assert client.get("/api/v1/fact-candidates").status_code == 403


def test_stale_service_is_rejected(setup_task):
    """工厂错误复用了同一用户的旧服务也必须失败。

    仅比较用户编号无法确保本次请求真的被重新绑定。
    """
    fx, _, _ = setup_task
    old = FactService(
        fx.engine, fx.access, lambda *_: pytest.fail(), lambda *_: pytest.fail(), lambda *_: False
    )
    ports = IndustrialPorts(facts=lambda *_: old)
    with TestClient(create_app(config(), agent_access=fx.authenticate, industrial=ports)) as client:
        result = client.get(
            "/api/v1/fact-candidates", headers={"Authorization": "Bearer " + fx.jti}
        )
        assert result.status_code == 403 and result.json()["code"] == "ACL_DENIED"


def test_workbench_to_task_has_one_identity_and_fixed_release(setup_task):
    """从工业入口到 M05、M06 和 M09 保持请求身份与用途，重放不重复创建。

    读取旧发布的实际绑定，在创建任务后撤销入口执行权限。
    """
    _check_task_entry(setup_task, "analysis", "analyses")


@pytest.mark.parametrize(
    ("scene", "resource"),
    [("writing", "materials"), ("diagnosis", "diagnoses"), ("planning", "plans")],
)
def test_industrial_fixed_entry_replay_and_revocation(setup_task, scene, resource):
    """各工业入口均须按本次授权受理，相同幂等键不能跨场景重放。

    复用受控任务夹具，只提交并查询任务，不执行外部生成或业务签核。
    """
    _check_task_entry(setup_task, scene, resource)


def _check_task_entry(setup_task, scene, resource):
    """从工作台场景经过当前请求绑定的注册、运行和任务服务。

    确认路径选择不能把同一发布解释为另一场景。
    """
    fx, _, task = setup_task
    runner = _Fixture(fx)
    source = fx.service.resolve(task.agent_id, task.purpose, task.release_id)
    entry = Entry(
        scene=scene,
        label="合成业务",
        agent_id=task.agent_id,
        release_id=task.release_id,
        purpose=task.purpose,
        profile_digest=source["digest"],
    )
    authenticated = []
    bound = []

    def authenticate(engine, token, trace):
        """核对每次 HTTP 请求只验签一次。

        业务重放不会复用上次请求的访问对象。
        """
        access = fx.authenticate(engine, token, trace)
        authenticated.append(access)
        return access

    def workbench(engine, access):
        """组合真实目录服务的固定发布解析器。

        只启用本例入口，不允许走问答降级路径。
        """
        definitions = WorkflowRegistry(engine, access, NodeCatalog())
        agents = AgentRegistry(
            engine, access, frozenset(), releases=GovernedReleases(engine, access)
        )
        bound.append(access)
        return Workbench(
            access,
            definitions.transaction,
            (entry,),
            agents.resolve_for_task,
            lambda *_: (),
            lambda *_: False,
            lambda *_: False,
            lambda *_: pytest.fail(),
        )

    def submitter(engine, access, registry, tasks):
        """复用 M06 真实任务受理服务。

        验证 M05 入口和 M09 的组合根没有切换主体。
        """
        assert access is bound[-1] is authenticated[-1]
        return runner.create(engine, access, registry, tasks)

    app = create_app(
        config(),
        agent_access=authenticate,
        agent_runs=submitter,
        industrial=IndustrialPorts(workbench=workbench),
    )
    headers = {"Authorization": "Bearer " + fx.jti, "Idempotency-Key": scene}
    with TestClient(app, headers=headers) as client:
        body = runner.request(task) | {"agent_id": str(task.agent_id)}
        url = f"/api/v1/{resource}/runs"
        first = client.post(url, json=body)
        assert first.status_code == 202, first.text
        assert len(authenticated) == 1
        assert client.post(url, json=body).json() == first.json()
        assert len(authenticated) == 2 and authenticated[0] is not authenticated[1]
        receipt = first.json()
        assert client.get(receipt["status_url"]).status_code == 200
        for other in {"analyses", "diagnoses", "plans", "materials"} - {resource}:
            assert client.post(f"/api/v1/{other}/runs", json=body).status_code == 403
        if scene == "writing":
            for field in ("approve", "body", "publish"):
                assert client.post(url, json=body | {field: True}).status_code == 422
        fx.remove(task.agent_id)
        assert client.post(url, json=body).status_code == 403
        assert not runner.requests
