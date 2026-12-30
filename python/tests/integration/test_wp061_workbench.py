"""真实 PG 的受控反馈持久化。

模拟答复端口仅处理合成对象，不触发模型调用。
"""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.service import AssetCatalog, AssetPorts
from industrial_ai.runtime.agent_runtime.workbench import Feedback, Workbench
from tests.integration.test_wp019_registry import fx as fx

pytestmark = pytest.mark.integration


def test_feedback(fx) -> None:
    """反馈幂等、冲突与撤权重放。

    同键不同评级必须拒绝并保留首次反馈。
    """
    catalog = AssetCatalog(
        fx.engine,
        fx.access,
        AssetPorts(fx.m04, lambda *_: False, lambda *_: False, lambda *_: False),
    )
    result = uuid4()
    allowed = {result}
    work = Workbench(
        fx.access,
        catalog.transaction,
        (),
        lambda *_: {},
        lambda *_: (),
        lambda *_: False,
        lambda c, a, data: data.result_id in allowed,
        lambda *_: {},
    )
    data = Feedback(
        run_id=uuid4(), result_id=result, expected_revision=1, rating=3, category="wrong"
    )
    # 内部适配器复制时可绕过入站模式。禁止先写坏数据再返回成功，
    # 同一幂等键随后的有效命令仍然必须能正常写入。
    for invalid in ({"rating": 6}, {"expected_revision": True}, {"category": "approve"}):
        with pytest.raises(ValidationError):
            work.feedback(data.model_copy(update=invalid), "same")
    saved = work.feedback(data, "same")
    assert saved == work.feedback(data, "same")
    with pytest.raises(DomainError) as exc:
        work.feedback(data.model_copy(update={"rating": 2}), "same")
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    allowed.clear()
    with pytest.raises(DomainError) as exc:
        work.feedback(data, "same")
    assert exc.value.code == ErrorCode.ACL_DENIED
