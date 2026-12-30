"""WP-049 使用专用 PostgreSQL 的发布及技能升级演练。

使用 WP-019 的虚构身份、ACL 与真实 M04/M05 服务，不连接模型或业务系统。
执行器只在测试中登记，不能产生外部副作用。
"""

import os
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.capabilities.skills.contracts import (
    AppendSkill,
    CreateSkill,
    SkillRelease,
    SkillSpec,
)
from industrial_ai.capabilities.skills.service import SkillPorts, SkillRegistry
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.agent_registry.contracts import ResourceRef
from industrial_ai.runtime.agent_registry.service import AgentRegistry
from industrial_ai.runtime.agent_runtime.contracts import AgentInput, AgentResult, RunContext
from tests.integration.test_wp019_registry import _revision
from tests.integration.test_wp019_registry import fx as fx

pytestmark = pytest.mark.integration


def _service(fx, action) -> SkillRegistry:
    """复用合成登记主体和实际版本服务。

    只允许拥有指定测试用途的技能进入本地纯函数。
    """
    return SkillRegistry(
        fx.engine,
        fx.access,
        SkillPorts(
            releases=fx.m04,
            resolve_agent=fx.service.resolve_for_task,
            authorize=lambda _, ctx, ticket, inp: (
                ctx.purpose == "fixture" and ticket.run_id == ctx.run_id
            ),
            methods={"extract": action},
        ),
    )


def _data(version: int) -> AppendSkill:
    """创建具有固定结构的合成业务方法。

    版本之间使用不同的步骤说明，核实旧任务不会自动升级。
    """
    return AppendSkill(
        expected_revision=version,
        spec=SkillSpec(
            method="extract",
            steps=(f"方法说明{version}",),
            purposes=("fixture",),
            industries=("示例",),
            scenarios=("提取",),
            input_schema=_revision().definition.input_schema,
            output_schema={
                "type": "object",
                "properties": {"method": {"type": "string"}},
                "required": ["method"],
            },
        ),
    )


def test_application_uses_request_identity_for_skills(fx):
    """沿用统一身份链，验证技能路由对配置和项目撤权的处理。

    只登记技能元信息，未经批准不能通过请求体声明可执行代码。
    """
    calls = []

    def ports(engine, access):
        """按本次授权建立受控发布端口。

        不复用夹具原有访问主体，也不开放任何方法调用。
        """
        calls.append(access.trace_id)
        releases = GovernedReleases(engine, access)
        registry = AgentRegistry(engine, access, frozenset(), releases=releases)
        return SkillPorts(releases, registry.resolve_for_task, lambda *args: False, {})

    settings = Settings(
        _env_file=None, environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]
    )
    app = create_app(settings, agent_access=fx.authenticate, skill_ports=ports)
    with TestClient(app, headers={"Authorization": "Bearer " + fx.jti}) as client:
        path = "/api/v1/skills"
        data = {"skill_key": "inspect", "name": "合成技能"}
        headers = {"Idempotency-Key": "fixed-test-key"}
        assert (
            client.post(path, json={**data, "code": "not-allowed"}, headers=headers).status_code
            == 422
        )
        assert not calls
        receipt = client.post(path, json=data, headers=headers)
        assert receipt.status_code == 201
        assert client.post(path, json=data, headers=headers).json() == receipt.json()
        assert len(set(calls)) == 2
        fx.remove(fx.project)
        assert client.post(path, json=data, headers=headers).status_code == 403


def test_idempotency_and_real_revocation(fx) -> None:
    """TC-049-POS 和 NEG 覆盖并发创建、同键异载、草稿版本与撤权。

    项目授权不自动转换为新增技能的访问权限。
    """
    service = _service(fx, lambda *_: AgentResult())
    data = CreateSkill(skill_key="private", name="私有技能")
    with ThreadPoolExecutor(3) as pool:
        copies = list(pool.map(lambda _: service.create(data, "same"), range(3)))
    assert copies.count(copies[0]) == 3
    ref = copies[0].skill_id
    assert service.page(None, 10).items == ()
    fx.grant(ref)
    first = service.append(ref, _data(1), "first")
    assert first == service.append(ref, _data(1), "first")
    with pytest.raises(DomainError) as exc:
        service.append(ref, _data(2), "first")
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(DomainError):
        service.append(ref, _data(1), "stale")
    assert service.page(None, 10).items[0].latest_revision == 1
    fx.remove(ref)
    with pytest.raises(DomainError):
        service.append(ref, _data(1), "first")
    with pytest.raises(DomainError):
        service.read(ref, first.revision_id)


def test_fixed_invocation_and_rollback(fx) -> None:
    """以实际 M04 发布两版技能，验证固定运行、回退和停用。

    额外撤销传递依赖清单，确认旧版和幂等回执都不能替代实时授权。
    """
    fx.dependencies()
    service = _service(
        fx,
        lambda ctx, ticket, inp: AgentResult(
            structured_output={"method": ticket.revision.spec.steps[0]}
        ),
    )
    ref = service.create(CreateSkill(skill_key="extract", name="提取"), "skill").skill_id
    fx.grant(ref)

    def publish(version: int, expected: int) -> SkillRelease:
        """由联合发布实际生成清单审批和版本绑定。

        仅演练临时测试租户的逻辑。
        """
        revision = service.append(ref, _data(version), uuid4().hex)
        candidate = service.validate(ref, revision.revision_id)
        release = fx.manifest(candidate.model_dump(mode="json"), expected)
        cmd = SkillRelease(
            expected_revision=revision.row_version,
            revision_id=revision.revision_id,
            manifest_id=release,
        )
        key = uuid4().hex
        receipt = service.bind(ref, cmd, key, "release")
        assert service.bind(ref, cmd, key, "release") == receipt
        return cmd

    old = publish(1, 0)
    agent = fx.agent("extractor")
    target = ResourceRef(resource_key="extract", version="1")
    registration = _revision()
    registration = registration.model_copy(
        update={"definition": registration.definition.model_copy(update={"skill_refs": (target,)})}
    )
    release = fx.release(agent, registration)
    run_id = uuid4()
    run = RunContext(
        principal=fx.access.principal,
        project_id=fx.project,
        agent_id=agent,
        run_id=run_id,
        root_run_id=run_id,
        parent_run_id=None,
        release_id=release,
        trace_id=fx.access.trace_id,
        budget_ref=uuid4(),
        deadline=fx.expiry,
        purpose="fixture",
    )
    inp = AgentInput(
        payload={"small": "x"}, expected_schema={"type": "object"}, invocation_mode="standalone"
    )
    assert service.invoke(run, target, inp).structured_output == {"method": "方法说明1"}

    def upgrade_during_call(ctx, ticket, inp):
        """在旧版本调用与交付间发布另一版。

        模拟独立管理员事务切换活跃指针，在途旧版仍须能完成。
        """
        publish(3, 1)
        return AgentResult(structured_output={"method": ticket.revision.spec.steps[0]})

    assert _service(fx, upgrade_during_call).invoke(run, target, inp).structured_output == {
        "method": "方法说明1"
    }
    assert service.invoke(run, target, inp).structured_output == {"method": "方法说明1"}
    with pytest.raises(DomainError):
        service.invoke(run, target.model_copy(update={"version": "2"}), inp)
    with pytest.raises(DomainError):
        service.invoke(run, target, inp.model_copy(update={"payload": {}}))
    disabled = service.bind(
        ref, old.model_copy(update={"expected_revision": 5}), "disable", "disable"
    )
    assert disabled.disabled
    with pytest.raises(DomainError):
        service.invoke(run, target, inp)
    fx.m04.rollback(old.manifest_id, expected_row_version=2)
    rollback = old.model_copy(update={"expected_revision": 6})
    assert not service.bind(ref, rollback, "back", "rollback").disabled
    assert service.invoke(run, target, inp).structured_output == {"method": "方法说明1"}
    fx.remove(old.manifest_id)
    with pytest.raises(DomainError):
        service.invoke(run, target, inp)
    with pytest.raises(DomainError):
        service.bind(ref, rollback, "back", "rollback")


def test_private_upgrade_is_hidden_from_other_granted_actor(fx):
    """M19-EDGE：同项目另一主体即使持有同一对象 ACL，仍不能读取或升版私有技能。

    同时使用项目共享技能证明第二个身份确实有效，避免把身份校验失败误判成私有隔离。
    """
    owner = _service(fx, lambda *_: AgentResult())
    private = owner.create(CreateSkill(skill_key="restricted", name="个人技能"), "private")
    shared = owner.create(
        CreateSkill(skill_key="shared", name="共享技能", visibility="project"), "shared"
    )
    fx.grant(private.skill_id)
    fx.grant(shared.skill_id)
    first = owner.append(private.skill_id, _data(1), "first")
    second = owner.append(private.skill_id, _data(2), "upgrade")
    visible = owner.append(shared.skill_id, _data(1), "shared-revision")
    other = copy(fx)
    other.actor, other.jti = uuid4(), uuid4().hex
    other.access = other.authenticate(fx.engine, other.jti, uuid4())
    other.m04 = GovernedReleases(other.engine, other.access)
    for ref in (other.project, private.skill_id, shared.skill_id):
        other.grant(ref)
    client = _service(other, lambda *_: AgentResult())
    assert client.read(shared.skill_id, visible.revision_id).digest == visible.digest
    assert [x.skill_id for x in client.page(None, 10).items] == [shared.skill_id]
    for snapshot in first, second:
        with pytest.raises(DomainError) as hidden:
            client.read(private.skill_id, snapshot.revision_id)
        assert hidden.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(DomainError) as update:
        client.append(private.skill_id, _data(3), "other-upgrade")
    assert update.value.code == ErrorCode.ACL_DENIED


def _publish_skill(fx, registry, skill_id, expected, children=(), prior=0):
    """实际走技能登记、M04 审批、发布和回绑。

    由调用方提供管理行的并发版本，子技能始终以精确引用登记。
    """
    item = _data(expected)
    item = item.model_copy(update={"spec": item.spec.model_copy(update={"skill_refs": children})})
    receipt = registry.append(skill_id, item, uuid4().hex)
    template = registry.validate(skill_id, receipt.revision_id)
    manifest = fx.manifest(template.model_dump(mode="json"), prior)
    cmd = SkillRelease(
        expected_revision=receipt.row_version, revision_id=receipt.revision_id, manifest_id=manifest
    )
    return registry.bind(skill_id, cmd, uuid4().hex, "release")


@pytest.fixture
def skill_chain(fx):
    """智能体只登记主技能，嵌套技能通过主技能的依赖清单进入固定链。

    运行后变更依赖时不能通过最新别名自动切换。
    """
    fx.dependencies()
    svc = _service(fx, lambda *_: AgentResult())
    leaf = svc.create(CreateSkill(skill_key="leaf", name="子方法"), "leaf")
    main = svc.create(CreateSkill(skill_key="main", name="主方法"), "main")
    for ref in (leaf.skill_id, main.skill_id):
        fx.grant(ref)
    child = ResourceRef(resource_key="leaf", version="1")
    first = _publish_skill(fx, svc, leaf.skill_id, 1)
    published = _publish_skill(fx, svc, main.skill_id, 1, (child,))
    root = ResourceRef(resource_key="main", version="1")
    agent = fx.agent("method-agent")
    revision = _revision()
    release = fx.release(
        agent,
        revision.model_copy(
            update={"definition": revision.definition.model_copy(update={"skill_refs": (root,)})}
        ),
    )
    run_id = uuid4()
    run = RunContext(
        principal=fx.access.principal,
        project_id=fx.project,
        agent_id=agent,
        run_id=run_id,
        root_run_id=run_id,
        parent_run_id=None,
        release_id=release,
        trace_id=fx.access.trace_id,
        budget_ref=uuid4(),
        deadline=fx.expiry,
        purpose="fixture",
    )
    inp = AgentInput(
        payload={"small": "x"}, expected_schema={"type": "object"}, invocation_mode="standalone"
    )
    return run, inp, root, child, first, published


def test_reauthorize_nested_dependency_on_return(fx, skill_chain):
    """M19-FUNC、EDGE：升版不会改变已固定的子方法，撤权必须实时生效。

    受信执行器运行时撤销子对象权限，交付前必须复核，不得二次调度。
    """
    run, inp, root, child, first, _ = skill_chain
    calls = []

    def action(ctx, ticket, data):
        """仅在首次合法调用中撤权，结果仍满足输出合同。

        失败应来自权限重检而非结果格式。
        """
        calls.append(ticket.dependencies[0].revision_id)
        fx.remove(first.skill_id)
        return AgentResult(structured_output={"method": "合成输出"})

    svc = _service(fx, action)
    updated = _publish_skill(fx, svc, first.skill_id, first.row_version, prior=1)
    assert updated.version == 2 and updated.revision_id != first.revision_id
    with pytest.raises(DomainError) as indirect:
        svc.invoke(run, child, inp)
    assert indirect.value.code == ErrorCode.ACL_DENIED and not calls
    for _ in range(2):
        with pytest.raises(DomainError) as revoked:
            svc.invoke(run, root, inp)
        assert revoked.value.code == ErrorCode.ACL_DENIED
        assert calls == [first.revision_id]


def test_project_action_is_required_for_existing_skills(fx, skill_chain):
    """M19-EDGE：项目权限降到只读后对象写入、执行和管理权限不能单独生效。

    先确认读操作有效，避免将项目整体失效误判为动作检查通过。
    """
    run, inp, root, _, _, current = skill_chain
    executor = Mock(return_value=AgentResult(structured_output={"method": "正常返回"}))
    svc = _service(fx, executor)
    fx.remove(fx.project)
    fx.grant(fx.project, (Action.READ,))
    assert svc.read(current.skill_id, current.revision_id).digest == current.digest
    disable = SkillRelease(
        expected_revision=current.row_version,
        revision_id=current.revision_id,
        manifest_id=current.manifest_id,
    )
    for attempt in (
        lambda: svc.append(current.skill_id, _data(current.row_version), "write"),
        lambda: svc.bind(current.skill_id, disable, "disable", "disable"),
        lambda: svc.invoke(run, root, inp),
    ):
        with pytest.raises(DomainError) as refused:
            attempt()
        assert refused.value.code == ErrorCode.ACL_DENIED
    executor.assert_not_called()


@pytest.mark.parametrize("deny_on_call", [1, 2])
def test_invocation_requires_authorized_ticket_before_and_after(fx, skill_chain, deny_on_call):
    """M19-EDGE：方法登记不等于拥有本次 M09 调用授权。

    入口拒绝时不执行，运行期间授权失效则不交付已生成的正文。
    """
    run, inp, root, _, child, _ = skill_chain
    seen = []

    def allowed(conn, ctx, ticket, data):
        """核对本次调用收到的根任务、租约上下文与已固定的依赖。

        在指定检查点返回拒绝，不模拟运行状态或操作回执。
        """
        seen.append(ticket.run_id)
        assert conn.in_transaction() and ctx == run and ticket.ref == root and data == inp
        assert ticket.dependencies[0].revision_id == child.revision_id
        return len(seen) != deny_on_call

    method = Mock(return_value=AgentResult(structured_output={"method": "受保护正文"}))
    svc = SkillRegistry(
        fx.engine,
        fx.access,
        SkillPorts(
            releases=fx.m04,
            resolve_agent=fx.service.resolve_for_task,
            authorize=allowed,
            methods={"extract": method},
        ),
    )
    with pytest.raises(DomainError) as denied:
        svc.invoke(run, root, inp)
    assert denied.value.code == ErrorCode.DELEGATION_DENIED
    assert seen == [run.run_id] * deny_on_call and method.call_count == deny_on_call - 1
    assert "受保护正文" not in str(denied.value)
