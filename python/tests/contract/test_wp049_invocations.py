"""M19 受信方法调用的同步边界。

这里仅替换权限读取以隔离执行器测试，真实授权另在独占 PG 中验证。
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import Mock
from uuid import uuid4

import pytest
from tests.unit.test_wp049_skills import _item

from industrial_ai.capabilities.skills.contracts import SkillInvocation
from industrial_ai.capabilities.skills.service import SkillPorts, SkillRegistry
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.contracts import Principal
from industrial_ai.runtime.agent_registry.contracts import ResourceRef
from industrial_ai.runtime.agent_runtime.contracts import AgentInput, AgentResult, RunContext

pytestmark = pytest.mark.contract


@pytest.fixture
def caller():
    """构造隔离的受信调用端。

    每次装配都创建新的注册服务，防止仅在同一实例内检测递归。
    """
    actor = Principal(principal_id=uuid4(), tenant_id=uuid4(), policy_revision=1)
    root = uuid4()
    ctx = RunContext(
        principal=actor,
        project_id=uuid4(),
        agent_id=uuid4(),
        root_run_id=root,
        run_id=root,
        parent_run_id=None,
        trace_id=uuid4(),
        budget_ref=uuid4(),
        release_id=uuid4(),
        deadline=datetime.now(UTC) + timedelta(minutes=5),
        purpose="fixture",
    )
    ref = ResourceRef(resource_key="extract", version="1")
    inp = AgentInput(
        payload={"value": 1}, expected_schema={"type": "object"}, invocation_mode="standalone"
    )
    revision = _item()

    def make(method):
        """只模拟已核对的固定修订，不触发网络或任务入口。

        工厂返回的实例共享当前请求和根运行，不共享可变执行器映射。
        """
        access = Mock(principal=actor, project_id=ctx.project_id, trace_id=ctx.trace_id)
        ports = SkillPorts(Mock(principal=actor), Mock(), Mock(), {"extract": method})
        svc = SkillRegistry(Mock(), access, ports)
        svc._authorize = Mock(
            side_effect=lambda run, target, data: SkillInvocation(
                run_id=run.run_id,
                trace_id=run.trace_id,
                ref=target,
                revision=revision,
                dependencies=(),
            )
        )
        return svc

    return ctx, ref, inp, make


def test_dynamic_recursion_across_versions_cannot_reenter(caller):
    """M19-EDGE：跨子运行、服务实例和版本的递归不能越过固定根运行。

    外层失败后再次调用同一技能必须正常，避免污染后续请求。
    """
    ctx, ref, inp, make = caller
    nested = Mock(return_value=AgentResult(structured_output={"ok": True}))

    def recursive(run, ticket, data):
        """模拟执行器错误地绕回已进入的同名方法。

        端口已接收过一次调用，不能再次调度。
        """
        child = run.model_copy(update={"run_id": uuid4(), "parent_run_id": run.run_id})
        return make(nested).invoke(child, ref.model_copy(update={"version": "2"}), data)

    with pytest.raises(DomainError) as loop:
        make(recursive).invoke(ctx, ref, inp)
    assert loop.value.code == ErrorCode.FLOW_INVALID
    nested.assert_not_called()
    assert make(nested).invoke(ctx, ref, inp).structured_output == {"ok": True}
    nested.assert_called_once()


def test_parallel_siblings_and_unrelated_roots(caller):
    """M19-FUNC：并发兄弟任务与不同根运行不能误判为递归。

    两个线程必须同时进入同一方法，再分别准备不同根运行。
    """
    ctx, ref, inp, make = caller
    barrier = Barrier(2)

    def sibling(run, ticket, data):
        """等待两条并发路径实际重叠。

        独立根运行有自己的调用范围。
        """
        barrier.wait(timeout=4)
        other = uuid4()
        separate = run.model_copy(
            update={"root_run_id": other, "run_id": other, "parent_run_id": None}
        )
        return make(lambda *_: AgentResult(structured_output={"ok": True})).invoke(
            separate, ref, data
        )

    runs = [
        ctx.model_copy(update={"run_id": uuid4(), "parent_run_id": ctx.run_id}) for _ in range(2)
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda run: make(sibling).invoke(run, ref, inp), runs))
    assert [r.structured_output for r in results] == [{"ok": True}] * 2


def test_dynamic_call_depth_has_a_hard_limit(caller):
    """M19-EDGE：改用不同技能键也不能超过已批准的调用深度。

    允许首层加十五个下层，进入第十七层之前必须停止。
    """
    ctx, ref, inp, make = caller
    seen = []

    def forward(run, ticket, data):
        """每次转交给不同方法，模拟受信端口意外产生长链。

        测试自身另设上限，确保回归时也不造成无限递归。
        """
        seen.append(ticket.ref.resource_key)
        if len(seen) == 17:
            return AgentResult(structured_output={"ok": True})
        target = ref.model_copy(update={"resource_key": f"step{len(seen)}"})
        return make(forward).invoke(run, target, data)

    with pytest.raises(DomainError) as overflow:
        make(forward).invoke(ctx, ref, inp)
    assert overflow.value.code == ErrorCode.PLAN_LIMIT and len(seen) == 16


def test_port_failure_never_retries_or_exposes_data(caller):
    """M19-EDGE：未知执行失败不能自动重做，也不能暴露异常原文。

    部分结果只返回状态和实际用量引用。
    """
    ctx, ref, inp, make = caller
    failed = Mock(side_effect=TimeoutError("private-detail"))
    with pytest.raises(DomainError) as unknown:
        make(failed).invoke(ctx, ref, inp)
    assert unknown.value.code == ErrorCode.EFFECT_UNKNOWN and not unknown.value.retryable
    assert "private-detail" not in str(unknown.value)
    failed.assert_called_once()
    partial = AgentResult(partial=True, answer="候选", structured_output={"candidate": True})
    result = make(lambda *_: partial).invoke(ctx, ref, inp)
    assert result.partial and result.answer is None and result.structured_output is None
    assert result.warnings == ("SKILL_PARTIAL",)
