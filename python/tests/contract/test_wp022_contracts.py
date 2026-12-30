"""M06 智能体输入、可信上下文、输出和会话明细的边界。

使用虚构标识检查独立、工作流、子任务三种协议和无权注入的字段。
运行状态和引用访问权仍由相应的权威端口提供。
"""

from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.platform.security.contracts import Principal
from industrial_ai.runtime.agent_runtime.contracts import (
    AgentInput,
    AgentResult,
    AgentRunDetail,
    AgentSession,
    RunContext,
)

pytestmark = pytest.mark.contract
_WHEN = datetime(2031, 1, 1, 8, tzinfo=timezone(timedelta(hours=8)))
_ROOT = uuid4()
_CHILD = uuid4()
_SUBJECT = Principal(principal_id=uuid4(), tenant_id=uuid4(), policy_revision=2, expires_at=_WHEN)
_CONTEXT = {
    "principal": _SUBJECT,
    "project_id": uuid4(),
    "agent_id": uuid4(),
    "root_run_id": _ROOT,
    "parent_run_id": None,
    "run_id": _ROOT,
    "release_id": uuid4(),
    "trace_id": uuid4(),
    "budget_ref": uuid4(),
    "deadline": _WHEN,
    "purpose": "设备咨询",
}


@pytest.mark.parametrize("mode", ["standalone", "workflow", "child"])
def test_shared_input_and_output_expectation(mode: str) -> None:
    """三类调用共享输入契约，预期输出与输入的字段独立。

    原始载荷和预期结构事后改变不能影响这次已通过验证的输入。
    """
    payload = {"rows": [{"question": "虚构的设备问题"}]}
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
    item = AgentInput.model_validate(
        {
            "payload": payload,
            "expected_schema": schema,
            "attachments": [uuid4()],
            "context_refs": [uuid4()],
            "invocation_mode": mode,
        }
    )
    payload["rows"].clear()
    schema.clear()
    assert item.payload["rows"][0]["question"] == "虚构的设备问题"
    assert "answer" in item.expected_schema["properties"]
    assert "虚构的设备问题" not in repr(item)
    assert AgentInput.model_validate_json(item.model_dump_json()) == item
    forged = item.model_copy(update={"payload": {"rows": [{"tenantId": "不应回显"}]}})
    with pytest.raises(ValidationError) as caught:
        AgentInput.model_validate(forged)
    assert "不应回显" not in str(caught.value)


@pytest.mark.parametrize(
    "override",
    [
        {"invocation_mode": "direct"},
        {"principal": _SUBJECT},
        {"context_refs": [_ROOT, _ROOT]},
        {"attachments": ["文件原文"]},
        {"expected_schema": {"type": "array"}},
        {"payload": {"rows": [{"principal_id": str(uuid4())}]}},
    ],
)
def test_input_rejects_invalid_or_unauthorized_fields(override: dict[str, Any]) -> None:
    """只接收已知调用模式、有效业务对象和唯一的标识引用。

    顶层或嵌套的身份声明不得进入运行服务。
    """
    data = {"invocation_mode": "standalone", "payload": {}, "expected_schema": {"type": "object"}}
    with pytest.raises(ValidationError):
        AgentInput.model_validate({**data, **override})


def test_trusted_context_and_nested_relationship() -> None:
    """根与子任务共享同一可信主体和根标识，截止时刻转换到 UTC。

    主体不能由请求体反序列化得到，跨端口传递必须再次检查模型。
    """
    root = RunContext.model_validate(_CONTEXT)
    child = RunContext.model_validate({**_CONTEXT, "parent_run_id": _ROOT, "run_id": _CHILD})
    assert root.deadline == datetime(2031, 1, 1, tzinfo=UTC)
    assert root.deadline.tzinfo == UTC
    assert child.root_run_id == child.parent_run_id == root.run_id
    assert child.principal == root.principal == _SUBJECT
    assert RunContext.model_validate(root) == root
    # 主体契约允许缺省过期时间，缺失时由执行服务按身份失效处理。
    no_expiry = _SUBJECT.model_copy(update={"expires_at": None})
    assert RunContext.model_validate({**_CONTEXT, "principal": no_expiry}).principal == no_expiry
    with pytest.raises(ValidationError):
        RunContext.model_validate_json(root.model_dump_json())


@pytest.mark.parametrize(
    "override",
    [
        {"principal": _SUBJECT.model_dump()},
        {"principal": _SUBJECT.model_copy(update={"policy_revision": True})},
        {"principal": _SUBJECT.model_copy(update={"expires_at": _WHEN.replace(tzinfo=None)})},
        {"run_id": _CHILD},
        {"parent_run_id": _CHILD},
        {"run_id": _CHILD, "parent_run_id": _CHILD},
        {"purpose": " 设备咨询"},
        {"purpose": "设备\n咨询"},
        {"purpose": "Bearer " + "x" * 18},
        {"deadline": 1234567890},
        {"deadline": "2031-01-01T00:00:00"},
        {"deadline": datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=8)))},
    ],
)
def test_invalid_context_is_refused(override: dict[str, Any]) -> None:
    """拒绝外部主体字典、无时区时间、不一致的运行关系和不合法的用途。

    过小的时间在归一到 UTC 后也不得越界。
    """
    with pytest.raises(ValidationError):
        RunContext.model_validate({**_CONTEXT, **override})


def test_partial_result_keeps_receipts_and_candidate_refs() -> None:
    """部分结果及其错误码保留引用，不直接声明成功或失败。

    置信度和候选事实不代表已确认，展示对象也不能包含业务原文。
    """
    item = AgentResult(
        answer="虚构的回答",
        structured_output={"items": ["虚构的内容"]},
        warnings=("虚构的警告",),
        confidence=0.5,
        citations=(uuid4(),),
        fact_candidates=(uuid4(),),
        artifact_refs=(uuid4(),),
        usage_receipt_refs=(uuid4(),),
        partial=True,
        error=ErrorCode.DEADLINE_EXCEEDED,
    )
    assert AgentResult.model_validate_json(item.model_dump_json()) == item
    assert "虚构" not in repr(item) and "status" not in item.model_dump()
    assert AgentResult(structured_output=None).confidence is None
    assert not AgentResult().partial


@pytest.mark.parametrize(
    "override",
    [
        {"status": "SUCCEEDED"},
        {"partial": "false"},
        {"confidence": True},
        {"confidence": -0.01},
        {"confidence": 1.01},
        {"confidence": float("nan")},
        {"error": "UNREGISTERED"},
        {"warnings": ["Bearer " + "z" * 18]},
        {"structured_output": {"nested": [{"budget_ref": "虚构"}]}},
        {"usage_receipt_refs": [_ROOT, _ROOT]},
    ],
)
def test_result_rejects_state_and_unsafe_values(override: dict[str, Any]) -> None:
    """结果不能写入运行状态、附加身份、假冒费用回执或带出凭据。

    禁止宽松转换布尔值及超出有效区间的置信度。
    """
    with pytest.raises(ValidationError):
        AgentResult.model_validate(override)


def test_session_and_run_detail_use_only_fixed_references() -> None:
    """会话保留完整归属和过期时刻，明细只持有已固定的资源标识。

    版本必须为正整数，结果引用可暂缺，运行状态不能从明细回写。
    """
    ctx = RunContext.model_validate(_CONTEXT)
    session = AgentSession(
        session_id=uuid4(),
        tenant_id=ctx.principal.tenant_id,
        project_id=ctx.project_id,
        principal_id=ctx.principal.principal_id,
        agent_id=ctx.agent_id,
        version=1,
        expires_at=_WHEN,
    )
    assert AgentSession.model_validate_json(session.model_dump_json()) == session
    for invalid in ({"version": True}, {"version": 0}, {"expires_at": "2031-01-01"}):
        with pytest.raises(ValidationError):
            AgentSession.model_validate({**session.model_dump(), **invalid})
    detail = AgentRunDetail(
        run_id=ctx.run_id,
        release_id=ctx.release_id,
        input_ref=uuid4(),
        session_id=session.session_id,
    )
    assert detail.result_ref is None
    assert AgentRunDetail.model_validate_json(detail.model_dump_json()) == detail
    for invalid in ({"status": "RUNNING"}, {"payload": {}}):
        with pytest.raises(ValidationError):
            AgentRunDetail.model_validate({**detail.model_dump(), **invalid})
