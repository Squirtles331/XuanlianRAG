"""B11 记忆、技能、工具在同一身份和真实回环服务内的完整操作。

仅使用显式专用测试库、临时签名主体和本地库存读取服务。M04 审批只作用于
虚构清单，M09 负责意图、执行回执及任务状态，不调用模型和真实业务接口。
"""

import os
import socket
import time
from threading import Thread
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.bootstrap.tool_receipts import tool_receipt_reader
from industrial_ai.capabilities.skills.service import SkillPorts
from industrial_ai.capabilities.tools.contracts import fingerprint
from industrial_ai.capabilities.tools.invocation import (
    Adapter,
    InvocationPorts,
    ToolInvocations,
)
from industrial_ai.capabilities.tools.service import ToolRegistry
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.runtime.agent_registry.contracts import ResourceRef
from industrial_ai.runtime.agent_registry.service import AgentRegistry
from industrial_ai.runtime.task_engine.contracts import CreateTask
from industrial_ai.runtime.task_engine.leases import Effect, Output
from industrial_ai.runtime.task_engine.service import TaskService
from industrial_ai.runtime.task_engine.worker import WorkerRuntime
from tests.integration.test_wp019_registry import _revision
from tests.integration.test_wp021_worker import _expire
from tests.integration.test_wp047_memory import memory as memory
from tests.integration.test_wp049_skills import _data
from tests.integration.test_wp051_invocation import local_api as local_api
from tests.unit.test_wp050_tools import call, catalog

pytestmark = [pytest.mark.integration, pytest.mark.e2e, pytest.mark.security]


@pytest.fixture
def fx(memory):
    """回环库存源和三个应用入口使用同一个合成租户。

    复用 M18 夹具已经授予的来源、内容和项目权限。
    """
    return memory[0]


def _ports(engine, access):
    """为每个请求新建独立的技能验证端口。

    发布只核验方法可用性，管理入口绝不允许直接启动方法调用。
    """
    releases = GovernedReleases(engine, access)
    agents = AgentRegistry(engine, access, frozenset(), releases=releases)

    def extract(*args):
        """若登记时意外运行方法则立即失败。

        真实方法执行由受控运行端口单独验证。
        """
        pytest.fail("管理接口不得执行技能")

    return SkillPorts(releases, agents.resolve_for_task, lambda *_: False, {"extract": extract})


@pytest.fixture
def api(memory, local_api):
    """启动独立应用进程内的真实 TCP 服务，关闭代理和请求日志。

    持有系统分配的端口直至应用退出，避免并发运行期间端口被其他服务占用。
    """
    who, svc, _ = memory
    item = local_api[0]
    # M05 本例绑定的用途为 fixture，连接器只对同一用途开放。
    entry = item.model_copy(
        update={"spec": item.spec.model_copy(update={"purposes": ("fixture",)})}
    )
    store = catalog(entry)
    settings = Settings(
        _env_file=None, environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]
    )
    app = create_app(
        settings,
        agent_access=who.authenticate,
        memory_policy=svc.policy,
        tool_catalog=store,
        skill_ports=_ports,
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_config=None, ws="none"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while thread.is_alive() and not server.started and time.monotonic() < deadline:
                time.sleep(0.01)
            assert server.started
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}/api/v1/",
                headers={"Authorization": "Bearer " + who.jti},
                trust_env=False,
                timeout=10,
            ) as client:
                yield client, entry, store
        finally:
            server.should_exit = True
            thread.join(5)
            assert not thread.is_alive()


def _send(client, path, data, *, status=200, method="POST", key=None, params=None):
    """统一核对写入的幂等合同和每次请求的独立追踪号。

    失败时核对错误主体与响应头一致，不回显业务输入或内部异常。
    """
    result = client.request(
        method, path, json=data, params=params, headers={"Idempotency-Key": key or uuid4().hex}
    )
    assert result.status_code == status
    assert result.headers["Cache-Control"] == "no-store"
    trace = UUID(result.headers["X-Trace-Id"])
    body = result.json()
    if status >= 400:
        assert UUID(body["trace_id"]) == trace and body["details"] == []
    return body


def _preference(client, memory):
    """从待审候选开始，核对可见性、纠错版本、停用和重放。

    跨智能体查询即使持有相同项目、来源和内容的权限也必须拒绝。
    """
    who, svc, proposal = memory
    candidate = svc.extract(proposal, "preference")
    scope = proposal.scope.model_dump(mode="json", exclude_none=True)
    other = {**scope, "agent_id": str(uuid4())}
    assert client.get("memory-candidates", params=other).status_code == 403
    assert client.get("memories", params=scope).json()["items"] == []
    (pending,) = client.get("memory-candidates", params=scope).json()["items"]
    assert pending["candidate_id"] == str(candidate.candidate_id)
    review = f"memory-candidates/{candidate.candidate_id}/decisions"
    decision = {"expected_revision": pending["current_revision"], "action": "confirm"}
    first = _send(client, review, decision, key="accept")
    assert first == _send(client, review, decision, key="accept")
    assert first["revision"] == 1 and first["memory_id"] == str(candidate.memory_id)
    assert client.get("memory-candidates", params=scope).json()["items"] == []
    path = f"memories/{candidate.memory_id}"
    replacement = proposal.value.model_copy(update={"value_ref": uuid4(), "value_hash": "f" * 64})
    who.grant(replacement.value_ref)
    edit = {
        "action": "correct",
        "expected_revision": 1,
        "value": replacement.model_dump(mode="json"),
    }
    assert _send(client, path, edit, method="PATCH")["revision"] == 2
    assert _send(client, path, edit, method="PATCH", status=409)["code"] == "VERSION_CONFLICT"
    (current,) = client.get("memories", params=scope).json()["items"]
    assert current["value"]["value_ref"] == str(replacement.value_ref)
    assert client.get("memories", params=other).status_code == 403
    stop = {"action": "disable", "expected_revision": 2}
    assert _send(client, path, stop, method="PATCH")["revision"] == 3
    assert client.get("memories", params=scope).json()["items"] == []
    return scope


def _skill(client, who):
    """用真实 M04 清单发布一个固定技能修订。

    项目创建权限不能代替新对象读权。校验接口必须与不可变修订对应。
    """
    payload = {"skill_key": "extract", "name": "合成提取"}
    _send(client, "skills", {**payload, "code": "forbidden"}, status=422)
    skill = _send(client, "skills", payload, status=201)
    path = f"skills/{skill['skill_id']}"
    assert not client.get("skills").json()["items"]
    who.grant(UUID(skill["skill_id"]))
    data = _data(1).model_dump(mode="json")
    version = _send(client, path + "/revisions", data, status=201)
    history = f"{path}/revisions/{version['revision_id']}"
    assert client.get(history).json()["digest"] == version["digest"]
    params = {"revision_id": version["revision_id"]}
    template = _send(client, path + "/validate", None, params=params)
    manifest = who.manifest(template)
    binding = {**params, "expected_revision": version["row_version"], "manifest_id": str(manifest)}
    published = _send(client, path + "/releases", binding, key="publish-skill")
    assert published["manifest_id"] == str(manifest) and not published["disabled"]
    assert client.get(history).json()["manifest_id"] == str(manifest)
    return history


def _tool(client, who, entry):
    """工具须经过对象授权、连接器授权和独立审批后才能进入调用路径。

    将工具目录的HTTP回执和后续运行请求绑定在同一清单上。
    """
    payload = {"tool_key": entry.tool_key}
    _send(client, "tools", {**payload, "executor": "forbidden"}, status=422)
    tool = _send(client, "tools", payload, status=201)
    path = f"tools/{tool['tool_id']}"
    assert not client.get("tools").json()["items"]
    who.grant(UUID(tool["tool_id"]))
    data = {"expected_revision": tool["row_version"], "spec": entry.spec.model_dump(mode="json")}
    _send(client, path + "/revisions", data, status=403)
    who.grant(entry.spec.connector_id)
    rev = _send(client, path + "/revisions", data, status=201)
    template = _send(client, path + "/validate", {"version": 1})
    assert template["config"]["revision_digest"] == rev["digest"]
    manifest = who.manifest(template)
    binding = {"expected_revision": rev["row_version"], "version": 1, "manifest_id": str(manifest)}
    published = _send(client, path + "/releases", binding, key="publish-tool")
    assert published == _send(client, path + "/releases", binding, key="publish-tool")
    assert published["manifest_id"] == str(manifest) and not published["revoked"]
    assert client.post(path + "/invoke", json={}).status_code == 404
    return path, published


def _run(client, who, entry, store, local_api, published, *, failure=None):
    """运行只读动作并核验实际任务查询所见的步骤与回执。

    M05 固定两类依赖版本，M09 按任务意图控制一次性执行。库存调用只能
    使用本次临时授权的输入和回环目标。管理入口不能提供自己的动作键。
    """
    _, submit, lookup, _, requests = local_api
    agent = who.agent("local-worker")
    agent_data = _revision()
    definition = agent_data.definition.model_copy(
        update={
            "skill_refs": (ResourceRef(resource_key="extract", version="1"),),
            "tool_refs": (ResourceRef(resource_key=entry.tool_key, version="1"),),
        }
    )
    release = who.release(agent, agent_data.model_copy(update={"definition": definition}))
    input_ref = uuid4()
    who.grant(input_ref)
    task = CreateTask(
        agent_id=agent,
        release_id=release,
        purpose="fixture",
        input_ref=input_ref,
        input_digest="1" * 64,
        deadline=who.expiry,
    )
    tasks = TaskService(who.engine, who.access, registry=who.service)
    run_id = UUID(tasks.create(task, "inventory-run")["run_id"])
    history = f"runs/{run_id}/steps"
    (initial,) = client.get(history).json()["items"]
    assert initial["receipts"] == 0
    request = call(
        tenant_id=who.tenant,
        project_id=who.project,
        principal_id=who.actor,
        agent_id=agent,
        release_id=release,
        trace_id=who.access.trace_id,
        purpose=task.purpose,
        run_id=run_id,
        root_run_id=run_id,
        deadline=task.deadline,
    )
    effect = Effect(
        slot="tool.inventory", args_digest=fingerprint(request.arguments), intent_ref=uuid4()
    )
    who.grant(effect.intent_ref)
    runtime = WorkerRuntime(
        tasks,
        admit=lambda conn, run, cp, proposed: cp.release_id == release and proposed == effect,
    )
    lease = runtime.claim(run_id, "inventory-reader", 30)
    assert initial["step_id"] == str(lease.step_id)
    key = runtime.begin_effect(lease, effect)
    request = request.model_copy(update={"effect_key": key})

    read = tool_receipt_reader(
        runtime,
        lease,
        who.access,
        effect,
        authorize_budget=lambda conn, c, review: (
            c.budget_ref == request.budget_ref and failure != "budget"
        ),
    )
    # 同一项目另一条已登记任务也不能借用当前意图。只改变一个维度，排除无效身份的影响。
    if failure is None:
        other = UUID(tasks.create(task, "inventory-second")["run_id"])
        for changed in (
            {"run_id": other, "root_run_id": other},
            {"root_run_id": other},
            {"agent_id": uuid4()},
            {"principal_id": uuid4()},
            {"project_id": uuid4()},
            {"tenant_id": uuid4()},
            {"release_id": uuid4()},
            {"purpose": "other"},
            {"arguments": {"part_id": "other"}},
            {"effect_key": "0" * 64},
            {"budget_ref": uuid4()},
        ):
            with who.engine.begin() as conn, pytest.raises(DomainError):
                read(conn, request.model_copy(update=changed), False)

    registry = ToolRegistry(
        who.engine,
        who.access,
        store,
        releases=who.m04,
        authorize_call=lambda conn, access, c, item, m: (
            c == request and entry == item and str(m.manifest_id) == published["manifest_id"]
        ),
    )
    invocations = ToolInvocations(
        who.engine,
        who.access,
        store,
        InvocationPorts(registry.admit, read, lambda conn, req, res: req == request),
        [Adapter("MES", entry, submit, lookup, 5000)],
    )
    if failure is not None:
        if failure == "expired":
            _expire(who, lease)
        elif failure == "revoked":
            who.remove(effect.intent_ref)
        with pytest.raises(DomainError) as denied:
            invocations.invoke(request)
        assert (
            denied.value.code
            == {
                "expired": ErrorCode.STALE_FENCE,
                "revoked": ErrorCode.ACL_DENIED,
                "budget": ErrorCode.BUDGET_PENDING,
            }[failure]
        )
        assert not requests
        return None
    result = invocations.invoke(request)
    assert result.payload == request.arguments
    output = Output(ref=uuid4(), digest=fingerprint(result.payload))
    who.grant(output.ref)
    assert runtime.complete(lease, output, effect_key=key)["status"] == "succeeded"
    assert invocations.reconcile(request).response_ref == output.ref
    with pytest.raises(DomainError) as duplicate:
        invocations.invoke(request)
    assert duplicate.value.code == ErrorCode.EFFECT_UNKNOWN
    assert requests == [("GET", "/inventory", key)]
    steps = client.get(history)
    assert steps.status_code == 200
    (final,) = steps.json()["items"]
    assert final["step_id"] == initial["step_id"]
    assert final["attempts"] == final["receipts"] == 1
    assert final["output_ref"] == str(output.ref)
    assert key not in steps.text and "part_id" not in steps.text
    who.remove(effect.intent_ref)
    with pytest.raises(DomainError) as revoked:
        invocations.reconcile(request)
    assert revoked.value.code == ErrorCode.ACL_DENIED
    assert requests == [("GET", "/inventory", key)]
    return history, registry, request


def test_b11_memory_skill_tool_operations(api, fx, memory, local_api):
    """B11-E2E 贯通偏好复核、技能版本、工具批准、只读执行和撤权。

    除执行外还验证管理接口拒绝越权、停用后不能重新准入、收回项目授权
    后三组入口和旧运行记录均不得复用先前的访问权。
    """
    client, entry, store = api
    scope = _preference(client, memory)
    fx.dependencies()
    revision = _skill(client, fx)
    path, published = _tool(client, fx, entry)
    history, registry, invocation = _run(client, fx, entry, store, local_api, published)
    revoke = {"version": 1, "expected_revision": published["row_version"]}
    assert _send(client, path + "/revoke", revoke)["revoked"]
    with pytest.raises(DomainError) as denied:
        registry.admit(invocation)
    assert denied.value.code == ErrorCode.REVOKED
    fx.remove(fx.project)
    for target in ["skills", revision, "tools", history]:
        assert client.get(target).status_code == 403
    for target in ["memory-candidates", "memories"]:
        assert client.get(target, params=scope).status_code == 403
    _send(client, "tools", {"tool_key": "inventory"}, status=403)


@pytest.mark.parametrize("failure", ["expired", "revoked", "budget"])
def test_b11_dispatch_rechecks_authority(api, fx, local_api, failure):
    """登记意图之后失去派发条件时必须拒绝实际网络请求。

    三种情形分别撤去数据库租约、意图执行权和额度准入。
    """
    client, entry, store = api
    fx.dependencies()
    _skill(client, fx)
    _, published = _tool(client, fx, entry)
    _run(client, fx, entry, store, local_api, published, failure=failure)
