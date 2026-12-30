"""S02/WP-013 安全治理测试：身份/ACL/委托/撤销（TC-013-POS/NEG/SECURITY-2 离线部分）。

覆盖（TC-013 检查口径：任何未授权读取/动作拒绝且审计）：
伪造签名、跨租户、过期、撤销重放、默认拒绝、策略版本二次校验、
对象版本绑定、双权限分离、委托不提权、supervisor 跨租户防线。
"""

import hmac
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError
from industrial_ai.platform.security import (
    AclEntry,
    AclEvaluator,
    Action,
    AuditWriter,
    DataLevel,
    IdentityVerifier,
    ResourceAcl,
    Scope,
)

pytestmark = pytest.mark.unit

TENANT = uuid4()
TENANT_B = uuid4()
USER = uuid4()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
KEY = "test-secret-key"
ISSUER = "https://auth.test"
AUD = "industrial-ai"


def _claims(**overrides):
    """构造合法声明基线（测试变异用）。"""
    base = {
        "iss": ISSUER,
        "aud": AUD,
        "exp": NOW.timestamp() + 3600,
        "sub": str(USER),
        "tenant": str(TENANT),
        "policy_revision": 3,
        "roles": ["operator"],
        "scopes": [],
        "jti": "jti-1",
    }
    base.update(overrides)
    return base


def _sign(claims, key=KEY):
    """按验证器算法签名（伪造测试用错误密钥）。"""
    return hmac.new(key.encode(), repr(sorted(claims.items())).encode(), "sha256").hexdigest()


def _verifier(revoked=None):
    """构建验证器。"""
    return IdentityVerifier(ISSUER, AUD, {"k1": KEY}, revocation_registry=revoked or set())


def _acl(**overrides):
    """构造资源 ACL（operator 对资源持 read）。"""
    entries = overrides.pop("entries", None) or [
        AclEntry(
            tenant_id=TENANT,
            resource_id=uuid4(),
            role="operator",
            actions=frozenset({Action.READ}),
        )
    ]
    return ResourceAcl(
        entries=entries,
        object_version=overrides.pop("object_version", "v7"),
        policy_revision=overrides.pop("policy_revision", 3),
    )


def _principal(**overrides):
    """构造已验证主体基线（支持覆盖任意字段）。"""
    from industrial_ai.platform.security import Principal

    base = dict(
        principal_id=USER,
        tenant_id=TENANT,
        roles=("operator",),
        scopes=(),
        policy_revision=3,
        expires_at=NOW + timedelta(hours=1),
    )
    base.update(overrides)
    return Principal(**base)


def _scope(tenant=TENANT):
    """构造请求范围。"""
    return Scope(tenant_id=tenant)


def test_verify_claims_valid() -> None:
    """POS：合法声明验证通过并携带策略版本。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    principal = _verifier().verify_claims(_claims(), _sign(_claims()), "k1", TENANT, NOW)
    assert principal.principal_id == USER
    assert principal.policy_revision == 3


def test_forged_signature_rejected() -> None:
    """NEG：伪造签名拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims = _claims()
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(claims, _sign(claims, key="evil"), "k1", TENANT, NOW)
    assert exc.value.code.value == "AUTH_INVALID"


def test_cross_tenant_claim_rejected() -> None:
    """NEG：声明租户与上下文租户不一致拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims = _claims(tenant=str(TENANT_B))
    with pytest.raises(DomainError):
        _verifier().verify_claims(claims, _sign(claims), "k1", TENANT, NOW)


def test_expired_claims_rejected() -> None:
    """NEG：过期声明拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims = _claims(exp=NOW.timestamp() - 10)
    with pytest.raises(DomainError):
        _verifier().verify_claims(claims, _sign(claims), "k1", TENANT, NOW)


def test_revoked_replay_rejected() -> None:
    """NEG：撤销后重放拒绝（撤权实时生效）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    verifier = _verifier()
    claims = _claims()
    verifier.verify_claims(claims, _sign(claims), "k1", TENANT, NOW)
    verifier.register_revocation("jti-1")
    with pytest.raises(DomainError) as exc:
        verifier.verify_claims(claims, _sign(claims), "k1", TENANT, NOW)
    assert exc.value.code.value == "REVOKED"


def test_wrong_issuer_audience_rejected() -> None:
    """NEG：issuer/audience 不匹配拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims = _claims(iss="https://evil.example")
    with pytest.raises(DomainError):
        _verifier().verify_claims(claims, _sign(claims), "k1", TENANT, NOW)


def test_missing_required_claim_rejected() -> None:
    """NEG：必需声明缺失拒绝（fail-closed）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims = _claims()
    del claims["exp"]
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(claims, _sign(claims), "k1", TENANT, NOW)
    assert "exp" in exc.value.message


def test_acl_positive_intersection() -> None:
    """POS：operator 读权限（角色∩条目）判定通过且携带版本。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    decision = AclEvaluator().evaluate(_principal(), _scope(), Action.READ, _acl(), now=NOW)
    assert decision.allowed and decision.policy_revision == 3


def test_acl_default_deny_unknown_action() -> None:
    """NEG：未显式授权动作默认拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(_principal(), _scope(), Action.WRITE, _acl(), now=NOW)
    assert exc.value.code.value == "ACL_DENIED"


def test_supervisor_cross_tenant_denied() -> None:
    """NEG：管理角色跨租户无条件拒绝（不得绕权）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    supervisor = _principal(roles=("admin",))
    with pytest.raises(DomainError):
        AclEvaluator().evaluate(supervisor, _scope(TENANT_B), Action.READ, _acl(), now=NOW)


def test_policy_revision_mismatch_denied() -> None:
    """NEG：策略版本变更后旧主体实时失效（二次校验）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    stale = _principal(policy_revision=2)
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(stale, _scope(), Action.READ, _acl(), now=NOW)
    assert "策略版本" in exc.value.message


def test_object_version_binding_mismatch_denied() -> None:
    """NEG：授权绑定对象版本与请求版本不一致拒绝（旧版本重放防线）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    acl = _acl(
        entries=[
            AclEntry(
                tenant_id=TENANT,
                resource_id=uuid4(),
                role="operator",
                actions=frozenset({Action.READ}),
                required_object_version="v7",
            )
        ]
    )
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(
            _principal(), _scope(), Action.READ, acl, object_version="v6", now=NOW
        )
    assert "版本" in exc.value.message


def test_egress_permission_separate() -> None:
    """NEG：外发路径要求独立 EGRESS 权限位（仅 read 不可外发）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(_principal(), _scope(), Action.READ, _acl(), egress=True, now=NOW)
    assert "外发" in exc.value.message


def test_delegation_cannot_escalate() -> None:
    """NEG：委托超出委托人持有动作拒绝（不提权）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    verifier = _verifier()
    grantor = _principal(roles=("viewer",))
    from industrial_ai.platform.security import Delegation

    delegation = Delegation(
        delegation_id=uuid4(),
        grantor_id=USER,
        grantee_id=uuid4(),
        tenant_id=TENANT,
        actions=frozenset({Action.ADMIN}),
        expires_at=NOW + timedelta(hours=1),
        policy_revision=3,
    )
    with pytest.raises(DomainError) as exc:
        verifier.resolve_delegation(delegation, grantor, TENANT, 3, NOW)
    assert exc.value.code.value == "ACL_DENIED"


def test_delegation_valid_subset() -> None:
    """POS：合法子集委托解析为受托主体。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    verifier = _verifier()
    grantor = _principal(roles=("engineer",))
    from industrial_ai.platform.security import Delegation

    delegation = Delegation(
        delegation_id=uuid4(),
        grantor_id=USER,
        grantee_id=uuid4(),
        tenant_id=TENANT,
        actions=frozenset({Action.READ, Action.WRITE}),
        expires_at=NOW + timedelta(hours=1),
        policy_revision=3,
    )
    grantee = verifier.resolve_delegation(delegation, grantor, TENANT, 3, NOW)
    assert grantee.principal_id == delegation.grantee_id


def test_delegation_expired_denied() -> None:
    """NEG：过期委托拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    verifier = _verifier()
    from industrial_ai.platform.security import Delegation

    delegation = Delegation(
        delegation_id=uuid4(),
        grantor_id=USER,
        grantee_id=uuid4(),
        tenant_id=TENANT,
        actions=frozenset({Action.READ}),
        expires_at=NOW - timedelta(minutes=1),
        policy_revision=3,
    )
    with pytest.raises(DomainError):
        verifier.resolve_delegation(delegation, _principal(roles=("admin",)), TENANT, 3, NOW)


def test_denials_are_audited_masked() -> None:
    """POS/SECURITY：拒绝与放行均写入审计且敏感字段掩码（无 secret）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    writer = AuditWriter()
    writer.record(
        tenant_id=TENANT,
        actor_id=USER,
        action="read",
        object_ref="doc/1",
        allowed=False,
        reason="动作未授权",
        details={"api_key": "sk-super-secret", "token": "bearer-x", "note": "尝试读取"},
    )
    events = writer.events()
    assert len(events) == 1 and events[0].allowed is False
    serialized = str(events[0].details)
    assert "sk-super-secret" not in serialized and "bearer-x" not in serialized
    assert events[0].details["note"] == "尝试读取"
    _ = DataLevel  # 分级常量由 egress 测试覆盖
