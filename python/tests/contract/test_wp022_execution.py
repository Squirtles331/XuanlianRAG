"""M06 同一执行入口的独立、工作流、子运行及并行协议测试。

网关仅为本地请求记录器，使用合成授权和合成输出，不代表真实推理和费用。
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway.contracts import ModelResponse
from industrial_ai.platform.security.contracts import DataLevel, Principal
from industrial_ai.runtime.agent_registry.contracts import RevisionSpec
from industrial_ai.runtime.agent_runtime.contracts import (
    AgentInput,
    AgentResult,
    AgentSession,
    RunContext,
)
from industrial_ai.runtime.agent_runtime.service import AgentRuntime, PreparedContext, RuntimePorts

pytestmark = pytest.mark.contract


def _schema(key):
    """各代理仅接受各自显式声明的字符串字段。

    两份输入不同，交叉调用会触发契约拒绝。
    """
    return {
        "type": "object",
        "properties": {key: {"type": "string"}},
        "required": [key],
        "additionalProperties": False,
    }


def _ref(key):
    """生成不可漂移的测试引用。

    版本固定为一，便于断言组装时不会被切换。
    """
    return {"resource_key": key, "version": "1"}


class _Gateway:
    """只捕获送往 M03 的合成合同，不执行任何网络操作。

    支持在测试中更改返回格式、部分结果和费用状态以验证失败路径。
    """

    def __init__(self):
        self.requests = []
        self.override = {}

    def invoke(self, request, should_cancel):
        """返回与当前请求对应的固定结构测试数据。

        同时验证网关收到取消检测器。
        """
        assert not should_cancel()
        self.requests.append(request)
        values = {
            "request_id": request.request_id,
            "profile_id": request.profile_id,
            "model": "test-only",
            "structured": {"value": "fixture"},
            **self.override,
        }
        return ModelResponse(**values)


def _case(name="qa", mode="standalone"):
    """创建彼此隔离的项目、会话、数据级别和授权上下文。

    测试只断言装配结果和授权路径，不开启真实凭据。
    """
    run = uuid4()
    child = mode == "child"
    principal = Principal(
        principal_id=uuid4(),
        tenant_id=uuid4(),
        policy_revision=1,
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    ctx = RunContext(
        principal=principal,
        agent_id=uuid4(),
        project_id=uuid4(),
        root_run_id=uuid4() if child else run,
        parent_run_id=uuid4() if child else None,
        run_id=run,
        release_id=uuid4(),
        trace_id=uuid4(),
        budget_ref=uuid4(),
        purpose="test",
        session_id=uuid4(),
        deadline=datetime.now(UTC) + timedelta(minutes=2),
    )
    session = AgentSession(
        session_id=ctx.session_id,
        tenant_id=principal.tenant_id,
        principal_id=principal.principal_id,
        project_id=ctx.project_id,
        agent_id=ctx.agent_id,
        version=1,
        expires_at=ctx.deadline,
    )
    spec = RevisionSpec(
        type="configured",
        role_key="tester",
        execution_strategy=name,
        input_schema=_schema(name),
        output_schema=_schema("value"),
        prompt_ref=_ref("test"),
        model_profile_ref=_ref(name),
        memory_policy_ref=_ref(name),
        skill_refs=[_ref("parse")],
        tool_refs=[_ref("fetch")],
    )
    inp = AgentInput(
        payload={name: "fixture"}, invocation_mode=mode, expected_schema=spec.output_schema
    )
    prepared = PreparedContext(
        ctx.release_id,
        spec.model_profile_ref,
        uuid4(),
        spec.prompt_ref,
        "test",
        name,
        DataLevel.D2_INTERNAL,
        (uuid4(),),
    )
    gateway = _Gateway()
    ports = RuntimePorts(
        resolve=lambda c: spec,
        authorize=lambda c, refs: c == ctx,
        cancelled=lambda c: False,
        assemble=lambda c, s, i: prepared,
        begin=lambda c, slot: uuid4(),
        gateway=gateway,
        session=lambda c: session,
        receipts=lambda c, r: (r.response_id,),
    )
    return ctx, inp, ports


@pytest.mark.parametrize("mode", ["standalone", "workflow", "child"])
def test_execution_modes_have_one_protocol(mode):
    """所有运行模式使用相同网关和能力检查，保留真实层级及预算引用。

    返回值不再引入一套运行状态。
    """
    ctx, inp, ports = _case(mode=mode)
    result = AgentRuntime(ports).execute(ctx, inp)
    [request] = ports.gateway.requests
    assert request.root_run_id == ctx.root_run_id and request.reservation_id == ctx.budget_ref
    assert request.agent_ref == str(ctx.agent_id) and request.trace_id == ctx.trace_id
    assert request.json_schema == inp.expected_schema and request.object_version == str(
        ctx.release_id
    )
    assert result.structured_output == {"value": "fixture"} and len(result.usage_receipt_refs) == 1
    assert "status" not in result.model_dump()


def test_same_runtime_separates_agents_sessions_and_profiles():
    """单一服务并行执行两组范围，不共享记忆策略、证据或画像。

    测试跨项目、主体和智能体的会话替换均被拒绝。
    """
    cases = [_case("qa"), _case("extractor")]
    mapping = {c.agent_id: p for c, _, p in cases}
    initial = cases[0][2]
    ports = replace(
        initial,
        resolve=lambda c: mapping[c.agent_id].resolve(c),
        authorize=lambda c, r: mapping[c.agent_id].authorize(c, r),
        assemble=lambda c, s, i: mapping[c.agent_id].assemble(c, s, i),
        session=lambda c: mapping[c.agent_id].session(c),
    )
    runtime = AgentRuntime(ports)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda case: runtime.execute(case[0], case[1]), cases))
    for (ctx, inp, p), result in zip(cases, results, strict=True):
        [request] = [r for r in initial.gateway.requests if r.trace_id == ctx.trace_id]
        spec = p.resolve(ctx)
        assert spec.memory_policy_ref.resource_key in request.payload["messages"][1]["content"]
        prepared = p.assemble(ctx, spec, inp)
        assert prepared.profile_id == request.profile_id and result.citations == prepared.citations
    ctx, inp, p = cases[0]
    with pytest.raises(DomainError) as err:
        AgentRuntime(replace(p, session=cases[1][2].session)).execute(ctx, inp)
    assert err.value.code == ErrorCode.ACL_DENIED


@pytest.mark.parametrize("capability", ["skill", "tool"])
def test_registered_strategy_only_uses_fixed_capabilities(capability):
    """注册策略可以调用已批准版本，未装配或未绑定时不能退化成通用模型。

    只允许从服务端映射按精确键选取操作。
    """
    ctx, inp, p = _case()
    registered = p.resolve(ctx).model_copy(
        update={"type": "registered", "execution_strategy": "my_code"}
    )
    ports = replace(p, resolve=lambda c: registered)
    key = "parse" if capability == "skill" else "fetch"
    strategies = {"my_code": lambda c, i, caps: getattr(caps, capability)(key)}
    with pytest.raises(DomainError) as error:
        AgentRuntime(ports, strategies).execute(ctx, inp)
    assert error.value.code == ErrorCode.NODE_DISABLED

    def port(c, ref, i):
        """返回实际选中的受控版本引用。

        仅用于检查策略路由，测试不执行工具。
        """
        assert c == ctx and i == inp
        return AgentResult(structured_output={"value": ref.resource_key + "@" + ref.version})

    bound = replace(ports, **{capability: port})
    assert AgentRuntime(bound, strategies).execute(ctx, inp).structured_output == {
        "value": key + "@1"
    }
    with pytest.raises(DomainError):
        AgentRuntime(bound, {"my_code": lambda c, i, caps: caps.tool("unknown")}).execute(ctx, inp)
    assert not p.gateway.requests


def test_deadline_invalid_schema_cancel_policy_and_partial():
    """失败路径不允许调用网关或返回假完整结果。

    部分输出必须保留证据、用量和警告；费用待确认时禁止当作正常完成。
    """
    ctx, inp, p = _case()
    for ports, context, data, code in [
        (
            p,
            ctx,
            inp.model_copy(update={"payload": {"other": False}}),
            ErrorCode.MODEL_SCHEMA_INVALID,
        ),
        (
            p,
            ctx.model_copy(update={"deadline": datetime.now(UTC)}),
            inp,
            ErrorCode.DEADLINE_EXCEEDED,
        ),
        (replace(p, cancelled=lambda c: True), ctx, inp, ErrorCode.STALE_FENCE),
        (replace(p, authorize=lambda c, r: False), ctx, inp, ErrorCode.ACL_DENIED),
        (replace(p, begin=None), ctx, inp, ErrorCode.NODE_DISABLED),
        (p, ctx, inp.model_copy(update={"invocation_mode": "child"}), ErrorCode.DELEGATION_DENIED),
    ]:
        with pytest.raises(DomainError) as err:
            AgentRuntime(ports).execute(context, data)
        assert err.value.code == code
    assert not p.gateway.requests
    p.gateway.override = {"structured": {"value": 3}}
    with pytest.raises(DomainError) as err:
        AgentRuntime(p).execute(ctx, inp)
    assert err.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    p.gateway.override = {"partial": True, "content": "partial", "structured": None}
    result = AgentRuntime(p).execute(ctx, inp)
    assert result.partial and result.citations and result.warnings and result.usage_receipt_refs
    p.gateway.override = {"usage_status": "pending"}
    with pytest.raises(DomainError) as err:
        AgentRuntime(p).execute(ctx, inp)
    assert err.value.code == ErrorCode.BUDGET_PENDING
