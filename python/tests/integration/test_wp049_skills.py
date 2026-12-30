"""WP-049 使用专用 PostgreSQL 的发布及技能升级演练。

使用 WP-019 的虚构身份、ACL 与真实 M04/M05 服务，不连接模型或业务系统。
执行器只在测试中登记，不能产生外部副作用。
"""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from industrial_ai.capabilities.skills.contracts import (
    AppendSkill,
    CreateSkill,
    SkillRelease,
    SkillSpec,
)
from industrial_ai.capabilities.skills.service import SkillPorts, SkillRegistry
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.agent_registry.contracts import ResourceRef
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
