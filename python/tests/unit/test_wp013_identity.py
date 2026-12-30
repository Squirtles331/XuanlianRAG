"""S02/WP-013 身份与授权验证测试（TC-013-POS / TC-013-NEG，OFFLINE 轨）。

本文件按冻结检查口径（execution/TEST_CASES.json + specs/contracts/05 安全模型）
逐条验证 WP-013「可信身份与授权」的本地算法/合同/控制分支：
- POS：认证、scope、ACL、delegation、版本撤权、权限端口正向通过并携带 policy_revision；
- NEG：伪造 claim、跨 tenant/id、权限降级/撤权、主体/委托标识错配、畸形类型 fail-closed。
验收口径：任何未授权读取/动作拒绝且审计；拒绝必须为可诊断的 fail-closed 错误，
不得出现未处理异常冒充「拒绝」。本文件不证明真实容器/模型/客户/审批（IN01 缺失）。
"""

import hmac
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security import (
    AclEntry,
    AclEvaluator,
    Action,
    Delegation,
    IdentityVerifier,
    Principal,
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
    """构造合法声明基线（变异测试用）。"""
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
    """按验证器算法签名（伪造/篡改测试用错误密钥或错误载荷）。"""
    return hmac.new(key.encode(), repr(sorted(claims.items())).encode(), "sha256").hexdigest()


def _signed(**overrides):
    """构造「已签名 + 声明」对（先变异再签名，保证签名与载荷一致）。"""
    claims = _claims(**overrides)
    return claims, _sign(claims)


def _verifier(revoked=None):
    """构建验证器（可注入已撤销 jti 集合）。"""
    return IdentityVerifier(ISSUER, AUD, {"k1": KEY}, revocation_registry=revoked or set())


def _principal(**overrides):
    """构造已验证主体基线（支持覆盖任意字段）。"""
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
    """构造请求范围（默认同租户）。"""
    return Scope(tenant_id=tenant)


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


def test_pos_valid_claim_verified_with_revision() -> None:
    """TC-013-POS：合法声明验证通过并携带正确 policy_revision 与主体标识。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims, sig = _signed()
    principal = _verifier().verify_claims(claims, sig, "k1", TENANT, NOW)
    assert principal.principal_id == USER
    assert principal.tenant_id == TENANT
    assert principal.policy_revision == 3
    assert "operator" in principal.roles


def test_pos_acl_intersection_allowed_with_revision() -> None:
    """TC-013-POS：合法角色∩ACL 条目求交放行并携带 policy_revision。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    decision = AclEvaluator().evaluate(_principal(), _scope(), Action.READ, _acl(), now=NOW)
    assert decision.allowed
    assert decision.policy_revision == 3


def test_pos_delegation_valid_subset_resolves_grantee() -> None:
    """TC-013-POS：合法子集委托解析为受托主体（不提权）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    verifier = _verifier()
    grantor = _principal(roles=("engineer",))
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
    assert grantee.tenant_id == TENANT


def test_pos_egress_requires_and_satisfies_egress_permission() -> None:
    """TC-013-POS：持有 EGRESS 权限位的主体外发路径放行（权限端口正向）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    admin = _principal(roles=("admin",))
    acl = _acl(
        entries=[
            AclEntry(
                tenant_id=TENANT,
                resource_id=uuid4(),
                role="admin",
                actions=frozenset({Action.READ, Action.EGRESS}),
            )
        ]
    )
    decision = AclEvaluator().evaluate(admin, _scope(), Action.READ, acl, egress=True, now=NOW)
    assert decision.allowed


def test_neg_forged_signature_rejected() -> None:
    """TC-013-NEG：伪造签名（错误密钥）拒绝且错误码可诊断。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims = _claims()
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(claims, _sign(claims, key="evil"), "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.AUTH_INVALID


def test_neg_unknown_kid_rejected() -> None:
    """TC-013-NEG：未知 kid 拒绝（fail-closed）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims, sig = _signed()
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(claims, sig, "unknown-kid", TENANT, NOW)
    assert exc.value.code == ErrorCode.AUTH_INVALID


def test_neg_tampered_claim_rejected() -> None:
    """TC-013-NEG：篡改 claim（签名与载荷不一致）拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    _, sig = _signed()
    tampered = _claims(sub=str(uuid4()))  # 篡改 sub，签名仍为原始载荷
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(tampered, sig, "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.AUTH_INVALID


def test_neg_wrong_issuer_rejected() -> None:
    """TC-013-NEG：issuer 不匹配拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims, sig = _signed(iss="https://evil.example")
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(claims, sig, "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.AUTH_INVALID


def test_neg_wrong_audience_rejected() -> None:
    """TC-013-NEG：audience 不匹配拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims, sig = _signed(aud="other-audience")
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(claims, sig, "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.AUTH_INVALID


def test_neg_expired_claim_rejected() -> None:
    """TC-013-NEG：过期声明拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims, sig = _signed(exp=NOW.timestamp() - 10)
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(claims, sig, "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.AUTH_INVALID


@pytest.mark.parametrize("field", ["iss", "aud", "exp", "sub", "tenant", "policy_revision"])
def test_neg_missing_required_claim_rejected(field) -> None:
    """TC-013-NEG：缺失必需声明拒绝，错误消息可诊断缺失字段。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims, _ = _signed()
    del claims[field]
    sig = _sign(claims)  # 按缺失后载荷重签，绕过签名检查直达字段校验
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(claims, sig, "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.AUTH_INVALID
    assert field in exc.value.message


@pytest.mark.parametrize(
    "field,bad",
    [
        ("sub", "not-a-uuid"),
        ("tenant", "not-a-uuid"),
        ("policy_revision", "not-an-int"),
        ("exp", "not-a-number"),
    ],
)
def test_neg_malformed_claim_fail_closed(field, bad) -> None:
    """TC-013-NEG：畸形类型/标识必须 fail-closed（可诊断 DomainError，非裸异常）。

    冻结口径（M01-R02）：错误以统一 TypedError 返回；本断言暴露当前实现对畸形
    sub/tenant/policy_revision/exp 抛出未处理 ValueError/TypeError 的缺陷。
    """
    claims, sig = _signed(**{field: bad})
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(claims, sig, "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.AUTH_INVALID


def test_neg_cross_tenant_claim_rejected() -> None:
    """TC-013-NEG：声明租户与请求上下文租户不一致拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims, sig = _signed(tenant=str(TENANT_B))
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(claims, sig, "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.AUTH_INVALID


def test_neg_cross_tenant_acl_entry_denied() -> None:
    """TC-013-NEG：ACL 条目跨租户（条目属租户 B，主体属租户 A）拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    acl = _acl(
        entries=[
            AclEntry(
                tenant_id=TENANT_B,
                resource_id=uuid4(),
                role="operator",
                actions=frozenset({Action.READ}),
            )
        ]
    )
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(_principal(), _scope(), Action.READ, acl, now=NOW)
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_neg_cross_tenant_delegation_rejected() -> None:
    """TC-013-NEG：委托跨租户拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    verifier = _verifier()
    delegation = Delegation(
        delegation_id=uuid4(),
        grantor_id=USER,
        grantee_id=uuid4(),
        tenant_id=TENANT_B,
        actions=frozenset({Action.READ}),
        expires_at=NOW + timedelta(hours=1),
        policy_revision=3,
    )
    with pytest.raises(DomainError) as exc:
        verifier.resolve_delegation(delegation, _principal(roles=("admin",)), TENANT, 3, NOW)
    assert exc.value.code == ErrorCode.AUTH_INVALID


def test_neg_supervisor_cross_tenant_denied() -> None:
    """TC-013-NEG：管理角色（supervisor/admin）跨租户无条件拒绝（不得绕权）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    supervisor = _principal(roles=("admin",))
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(supervisor, _scope(TENANT_B), Action.READ, _acl(), now=NOW)
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_neg_delegation_grantor_mismatch_rejected() -> None:
    """TC-013-NEG：主体/委托标识错配（delegation.grantor_id 与提供主体不一致）拒绝。

    冻结口径：委托只能由 grantor_id 所示委托人签发，校验须绑定委托人标识；
    当前 resolve_delegation 未校验 grantor_id，本断言暴露该提权风险缺陷。
    """
    verifier = _verifier()
    admin = _principal(roles=("admin",))
    delegation = Delegation(
        delegation_id=uuid4(),
        grantor_id=uuid4(),  # 与 admin.principal_id 不一致
        grantee_id=uuid4(),
        tenant_id=TENANT,
        actions=frozenset({Action.READ}),
        expires_at=NOW + timedelta(hours=1),
        policy_revision=3,
    )
    with pytest.raises(DomainError) as exc:
        verifier.resolve_delegation(delegation, admin, TENANT, 3, NOW)
    assert exc.value.code in (ErrorCode.AUTH_INVALID, ErrorCode.ACL_DENIED)


def test_neg_policy_revision_change_invalidates_old_principal() -> None:
    """TC-013-NEG：policy_revision 变更后旧 Principal 立即失效（实时二次校验）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    stale = _principal(policy_revision=2)
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(stale, _scope(), Action.READ, _acl(), now=NOW)
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_neg_role_downgrade_denies_previous_action() -> None:
    """TC-013-NEG：角色降级（operator→viewer）后越权动作被拒。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    downgraded = _principal(roles=("viewer",))
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(downgraded, _scope(), Action.EXECUTE, _acl(), now=NOW)
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_neg_jti_revoked_replay_rejected() -> None:
    """TC-013-NEG：jti 撤销后重放被拒（撤权实时生效）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    verifier = _verifier()
    claims, sig = _signed()
    verifier.verify_claims(claims, sig, "k1", TENANT, NOW)
    verifier.register_revocation("jti-1")
    with pytest.raises(DomainError) as exc:
        verifier.verify_claims(claims, sig, "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.REVOKED


def test_neg_expired_principal_rejected() -> None:
    """TC-013-NEG：过期主体凭据拒绝（主体有效期二次校验）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    expired = _principal(expires_at=NOW - timedelta(minutes=1))
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(expired, _scope(), Action.READ, _acl(), now=NOW)
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_neg_expired_delegation_rejected() -> None:
    """TC-013-NEG：过期委托拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    verifier = _verifier()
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


def test_neg_delegation_cannot_escalate() -> None:
    """TC-013-NEG：委托超出委托人持有动作拒绝（不提权）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    verifier = _verifier()
    grantor = _principal(roles=("viewer",))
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
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_neg_old_object_version_replay_rejected() -> None:
    """TC-013-NEG：授权绑定对象版本与请求版本不一致拒绝（旧对象版本重放防线）。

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
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_neg_egress_separated_from_read() -> None:
    """TC-013-NEG：外发路径要求独立 EGRESS 权限位（仅 READ 不可外发）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(_principal(), _scope(), Action.READ, _acl(), egress=True, now=NOW)
    assert exc.value.code == ErrorCode.ACL_DENIED
