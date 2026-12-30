"""WP-051 业务接口与回执的一致性用例。

只构造内存合同，不连接真实 MES 或 ERP。
"""

from uuid import uuid4

import pytest
from tests.unit.test_wp050_tools import call, sample_connector

from industrial_ai.capabilities.tools.contracts import EffectReceipt, ToolCall, fingerprint
from industrial_ai.capabilities.tools.invocation import Adapter, RuntimeReceipt, match_receipt
from industrial_ai.contracts.errors import DomainError, ErrorCode


def _current(request: ToolCall) -> RuntimeReceipt:
    """根据测试参数生成同一工作范围的意图。

    已承诺、未提交状态在具体用例中分别断言。
    """
    return RuntimeReceipt(
        receipt=EffectReceipt(
            receipt_id=uuid4(), effect_key=request.effect_key, run_id=request.run_id
        ),
        tenant_id=request.tenant_id,
        project_id=request.project_id,
        root_run_id=request.root_run_id,
        slot="tool." + request.tool_key,
        args_digest=fingerprint(request.arguments),
        status="intent",
    )


def test_exact_effect() -> None:
    """TC-051-POS 仅同一动作、参数、项目和根运行可以匹配。

    提交后的回执必须含结果引用。
    """
    request = call()
    current = _current(request)
    assert match_receipt(request, current) == current
    complete = current.model_copy(update=dict(status="committed", response_ref=uuid4()))
    assert match_receipt(request, complete) == complete


@pytest.mark.parametrize(
    "change",
    [
        {"tenant_id": uuid4()},
        {"project_id": uuid4()},
        {"root_run_id": uuid4()},
        {"slot": "tool.another"},
        {"status": "committed"},
        {"response_ref": uuid4()},
        {"args_digest": "1" * 64},
    ],
)
def test_ambiguous_receipt(change: dict[str, object]) -> None:
    """M20-EDGE 拒绝错配权限、槽位、参数和未提交的结果。

    只允许原始回执的精确绑定。
    """
    request = call()
    with pytest.raises(DomainError) as exc:
        match_receipt(request, _current(request).model_copy(update=change))
    assert exc.value.code == ErrorCode.VERSION_CONFLICT


def test_read_only_adapters() -> None:
    """TC-051-NEG 禁止外部写和外部连接器冒充内部候选处理器。

    受信调用只允许固定目标、固定操作和有界超时。
    """
    item = sample_connector()

    def forbidden(request):
        """登记校验不能发起真实动作。

        一旦错误地调用立即使测试失败。
        """
        raise AssertionError

    for system in ("MES", "ERP"):
        adapter = Adapter(system, item, forbidden)
        assert adapter.connector.digest() == item.digest()
        with pytest.raises(DomainError):
            Adapter(system, item, forbidden, timeout_ms=0)
        with pytest.raises(DomainError):
            Adapter(
                system,
                item.model_copy(
                    update={"spec": item.spec.model_copy(update={"risk": "candidate_write"})}
                ),
                forbidden,
            )
    with pytest.raises(DomainError):
        Adapter("internal", item, forbidden)
