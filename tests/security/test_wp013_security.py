"""S02/WP-013 安全轨验证（TC-013-SECURITY-2，SECURITY 轨，真实执行）。

按冻结安全模型（specs/contracts/05 安全模型 + M01-R02）验证可信身份与授权的安全属性：
- 拒绝路径 fail-closed 且错误码可诊断（伪造/畸形 claim 不得以裸异常冒充「拒绝」）；
- 撤权/降级后旧凭据、旧 Principal 重放必须被拒；
- 拒绝且审计：未授权读取/动作的拒绝必须自动记录脱敏审计，按租户隔离；
- 审计敏感字段脱敏，无 secret 入库。
本轨为真实执行的安全测试（无 mock 顶替），独立于离线 POS/NEG 与真实 PG 集成轨。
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
    AuditWriter,
    IdentityVerifier,
    Principal,
    ResourceAcl,
    Scope,
)

pytestmark = pytest.mark.security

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
    """按验证器算法签名（伪造/篡改测试用）。"""
    return hmac.new(
        key.encode(), repr(sorted(claims.items())).encode(), "sha256"
    ).hexdigest()


def _signed(**overrides):
    """构造「已签名 + 声明」对（先变异再签名）。"""
    claims = _claims(**overrides)
    return claims, _sign(claims)


def _verifier(revoked=None):
    """构建验证器（可注入已撤销 jti 集合）。"""
    return IdentityVerifier(
        ISSUER, AUD, {"k1": KEY}, revocation_registry=revoked or set()
    )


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
            tenant_id=TENANT, resource_id=uuid4(),
            role="operator", actions=frozenset({Action.READ}),
        )
    ]
    return ResourceAcl(
        entries=entries,
        object_version=overrides.pop("object_version", "v7"),
        policy_revision=overrides.pop("policy_revision", 3),
    )


def test_security_forged_claim_fail_closed_diagnostic() -> None:
    """TC-013-SECURITY-2：伪造签名拒绝为可诊断错误码（不泄漏堆栈/secret）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    claims = _claims()
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(claims, _sign(claims, key="evil"), "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.AUTH_INVALID
    assert "evil" not in exc.value.message


def test_security_malformed_claim_no_raw_exception() -> None:
    """TC-013-SECURITY-2：畸形 claim 必须 fail-closed（不得抛裸异常冒充「拒绝」）。

    畸形 sub 必须以可诊断的 DomainError（AUTH_INVALID）拒绝，fail-closed 不泄漏裸异常。
    """
    claims, sig = _signed(sub="not-a-uuid")
    with pytest.raises(DomainError) as exc:
        _verifier().verify_claims(claims, sig, "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.AUTH_INVALID


def test_security_revoked_jti_replay_rejected() -> None:
    """TC-013-SECURITY-2：jti 撤销后重放被拒（撤权实时生效）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    verifier = _verifier()
    claims, sig = _signed()
    verifier.verify_claims(claims, sig, "k1", TENANT, NOW)
    verifier.register_revocation("jti-1")
    with pytest.raises(DomainError) as exc:
        verifier.verify_claims(claims, sig, "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.REVOKED


def test_security_policy_revision_downgrade_replay_rejected() -> None:
    """TC-013-SECURITY-2：policy_revision 降级后旧 Principal 重放被拒。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    stale = _principal(policy_revision=2)
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(stale, _scope(), Action.READ, _acl(), now=NOW)
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_security_supervisor_cross_tenant_denied() -> None:
    """TC-013-SECURITY-2：管理角色跨租户无条件拒绝（不得绕权）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    supervisor = _principal(roles=("admin",))
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(
            supervisor, _scope(TENANT_B), Action.READ, _acl(), now=NOW
        )
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_security_egress_separated_from_read() -> None:
    """TC-013-SECURITY-2：模型可外发（EGRESS）与用户可见（READ）权限分离。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(
            _principal(), _scope(), Action.READ, _acl(), egress=True, now=NOW
        )
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_security_audit_writer_masks_sensitive() -> None:
    """TC-013-SECURITY-2：审计记录脱敏（敏感字段掩码，无 secret 入库）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    writer = AuditWriter()
    event = writer.record(
        tenant_id=TENANT, actor_id=USER, action="read", object_ref="doc/1",
        allowed=False, reason="动作未授权",
        details={"api_key": "sk-super-secret", "token": "bearer-x", "note": "尝试读取"},
    )
    serialized = str(event.details)
    assert "sk-super-secret" not in serialized
    assert "bearer-x" not in serialized
    assert event.details["note"] == "尝试读取"


def test_security_denial_auto_audited() -> None:
    """TC-013-SECURITY-2：ACL 拒绝必须自动产生脱敏审计（经注入 AuditWriter 可观测）。

    冻结验收口径（M01-R02、05 安全模型）：任何未授权读取/动作拒绝且审计；拒绝
    路径自身必须经注入的 AuditWriter 写入 audit_event（allowed=False），而非仅依赖
    调用方手工 AuditWriter.record。构造器注入审计端口，拒绝后可观测到审计已写入。
    """
    writer = AuditWriter()
    with pytest.raises(DomainError) as exc:
        AclEvaluator(audit=writer).evaluate(
            _principal(), _scope(), Action.WRITE, _acl(), now=NOW
        )
    assert exc.value.code == ErrorCode.ACL_DENIED
    events = writer.events()
    assert events != ()
    assert events[-1].allowed is False
    assert "未授权" in events[-1].reason
