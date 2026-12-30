"""WP-023 人工决定的身份、授权、撤销和防重放检查。

离线用例只检查合同，真实项目授权在数据库集成用例单独验证。
"""

import pytest
from pydantic import ValidationError

from industrial_ai.runtime.task_engine.human import HumanDecision

pytestmark = pytest.mark.security


@pytest.mark.parametrize("field", ["actor", "signature", "formal", "approved_by", "role"])
def test_model_cannot_supply_privileged_fields(field):
    """决策合同不接受模型、工具或客户端声明的身份与签字。

    即使其他字段形态完全合法，额外的可信字段也必须使整个请求失败。
    """
    with pytest.raises(ValidationError) as error:
        HumanDecision.model_validate(
            {
                "nonce": "a" * 64,
                "expected_revision": 1,
                "subject_digest": "b" * 64,
                "decision": "approve",
                field: "不应回显的签字内容",
            }
        )
    assert "不应回显" not in str(error.value)
