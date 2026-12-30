"""运行级人工确认的纯逻辑用例。

只验证精确版本、摘要、动作与凭证的匹配规则，不替代真实主体或数据库审批。
"""

import hashlib
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.human import HumanDecision, HumanRequest

pytestmark = pytest.mark.unit

_REQUEST = {
    "subject_ref": uuid4(),
    "subject_version": 7,
    "subject_digest": "a" * 64,
    "required_role": "reviewer",
    "expires_at": "2028-02-03T12:00:00+08:00",
    "allowed_actions": ["approve", "reject"],
}
_DECISION = {
    "expected_revision": 7,
    "subject_digest": "a" * 64,
    "decision": "approve",
    "nonce": "b" * 64,
}
_NONCE_HASH = hashlib.sha256(b"b" * 64).hexdigest()
_NOW = datetime(2028, 2, 3, 3, tzinfo=UTC)


@pytest.mark.parametrize("choice", ["approve", "reject"])
def test_validate_exact_subject_and_nonce(choice):
    """同意或拒绝都必须核验指定的版本、摘要和一次性凭证。

    凭证不参与普通对象表示或输出序列化，避免在诊断信息中回传。
    """
    item = HumanRequest.model_validate(_REQUEST)
    data = HumanDecision.model_validate({**_DECISION, "decision": choice})
    assert item.expires_at == datetime(2028, 2, 3, 4, tzinfo=UTC)
    data.verify(item, _NONCE_HASH, _NOW)
    assert data.nonce_hash() == _NONCE_HASH
    assert data.nonce not in repr(data) and "nonce" not in data.model_dump()


@pytest.mark.parametrize(
    ("override", "code"),
    [
        ({"expected_revision": 8}, ErrorCode.VERSION_CONFLICT),
        ({"subject_digest": "c" * 64}, ErrorCode.VERSION_CONFLICT),
        ({"nonce": "d" * 64}, ErrorCode.ACL_DENIED),
        ({"decision": "reject"}, ErrorCode.ACL_DENIED),
    ],
)
def test_mismatch_never_authorizes(override, code):
    """单独替换一个字段也不得沿用旧凭证放行。

    待办可进一步收窄允许动作，不能由决策者自行放宽。
    """
    item = HumanRequest.model_validate({**_REQUEST, "allowed_actions": ["approve"]})
    with pytest.raises(DomainError) as error:
        HumanDecision.model_validate({**_DECISION, **override}).verify(item, _NONCE_HASH, _NOW)
    assert error.value.code == code


def test_expiry_includes_boundary():
    """即使凭证正确，恰好到期也不得接受。

    实际写入还需在主库行锁下再次用数据库时钟判定。
    """
    item = HumanRequest.model_validate(_REQUEST)
    with pytest.raises(DomainError) as error:
        HumanDecision.model_validate(_DECISION).verify(item, _NONCE_HASH, item.expires_at)
    assert error.value.code == ErrorCode.HUMAN_EXPIRED


@pytest.mark.parametrize(
    "change",
    [
        {"allowed_actions": []},
        {"allowed_actions": ["approve", "approve"]},
        {"allowed_actions": ["publish"]},
        {"subject_type": "formal"},
        {"required_role": " admin"},
        {"required_role": ""},
        {"subject_digest": "f" * 63},
        {"subject_ref": "draft"},
        {"subject_version": True},
        {"subject_version": 2**31},
        {"expires_at": "2028-02-03T12:00:00"},
    ],
)
def test_request_rejects_ambiguous_scope(change):
    """发起者须明确提供允许的动作和受控对象版本。

    禁止将运行确认扩展成其他模块的正式发布或签字。
    """
    with pytest.raises(ValidationError):
        HumanRequest.model_validate({**_REQUEST, **change})
