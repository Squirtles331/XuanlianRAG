"""M01 在配置发布与智能体注册前的身份、委派与对象授权回归。

仅使用虚构的本地身份和资源，不访问企业身份服务。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from tests.unit.test_security import _claims, _sign, _verifier

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security import (
    AclEntry,
    AclEvaluator,
    Action,
    Delegation,
    Principal,
    ResourceAcl,
    Scope,
)

pytestmark = pytest.mark.security


@pytest.mark.parametrize(
    "field,value",
    [
        ("nbf", 2**32),
        ("exp", float("inf")),
        ("exp", True),
        ("policy_revision", 0),
        ("policy_revision", 3.2),
        ("roles", {"admin": True}),
        ("scopes", "project"),
    ],
)
def test_invalid_identity_is_typed(field, value):
    """TC-013-SECURITY-2 验证声明的时间、角色、范围和策略版本。

    所有畸形值必须在转换为 Principal 前返回稳定的身份错误。
    """
    from tests.unit.test_security import NOW, TENANT

    claims = _claims(**{field: value})
    with pytest.raises(DomainError) as error:
        _verifier().verify_claims(claims, _sign(claims), "k1", TENANT, NOW)
    assert error.value.code == ErrorCode.AUTH_INVALID


def test_only_matching_versioned_resource_authorizes_action():
    """M01-EDGE 已获准的资源不能给同租户其他对象授权。

    不相干对象绑定的版本也不能阻断当前对象合法访问。
    """
    tenant, actor, first, second = uuid4(), uuid4(), uuid4(), uuid4()
    user = Principal(principal_id=actor, tenant_id=tenant, roles=("admin",), policy_revision=3)
    entry = AclEntry(
        tenant_id=tenant,
        subject_id=actor,
        resource_id=first,
        actions={Action.READ},
        required_object_version="v1",
    )
    scope = Scope(tenant_id=tenant, resource_id=second)
    evaluator = AclEvaluator()
    with pytest.raises(DomainError):
        evaluator.evaluate(user, scope, Action.READ, ResourceAcl([entry], "v1", 3))
    other = entry.model_copy(update={"resource_id": second, "required_object_version": "v2"})
    assert evaluator.evaluate(
        user, scope, Action.READ, ResourceAcl([entry, other], "v2", 3)
    ).allowed
    with pytest.raises(DomainError):
        evaluator.evaluate(user, scope, Action.READ, ResourceAcl([entry, other], "v1", 3), "v2")


def test_grantor_must_be_current_and_bound_delegated_lifetime():
    """TC-013-NEG 委派必须与当前可信主体同租户、同策略版本。

    委派有效期受到委托人剩余有效期限制，拒绝过期主体。
    """
    now = datetime.now(UTC)
    tenant, actor = uuid4(), uuid4()
    live = Principal(
        principal_id=actor,
        tenant_id=tenant,
        roles=("operator",),
        policy_revision=3,
        expires_at=now + timedelta(minutes=1),
    )
    grant = Delegation(
        delegation_id=uuid4(),
        grantor_id=actor,
        grantee_id=uuid4(),
        tenant_id=tenant,
        actions={Action.READ},
        expires_at=now + timedelta(hours=1),
        policy_revision=3,
    )
    for change in [{"tenant_id": uuid4()}, {"expires_at": now}, {"policy_revision": 2}]:
        with pytest.raises(DomainError):
            _verifier().resolve_delegation(grant, live.model_copy(update=change), tenant, 3, now)
    assert _verifier().resolve_delegation(grant, live, tenant, 3, now).expires_at == live.expires_at
