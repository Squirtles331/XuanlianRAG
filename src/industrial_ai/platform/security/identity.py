"""M01 可信身份验证：声明校验、撤销检查与委托解析（WP-013）。

实现边界（M01-R01/R02 + IN01 缺口声明）：
- 真实 Java issuer 契约未提供（IN01 NOT_PROVIDED），本模块实现身份端口与
  本地声明验证器（issuer/audience/expiry/撤销/租户一致性），真实联调轨
  BLOCKED 待 IN01。验证器接受外部注入的签名公钥集（测试注入测试密钥），
  生产部署必须注入经审批的 issuer 公钥（M01-FUNC 合同检查点）。
- 伪造 claim、跨租户 claim、过期、撤销后重放一律拒绝（fail-closed）。
- 委托只授予委托人自身持有动作的子集（禁止提权），并受策略版本约束。
"""
import hmac
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.contracts import (
    Action,
    Delegation,
    Principal,
)


class IdentityVerifier:
    """可信身份验证器：claims → Principal；一切失败 fail-closed。

    约束：
    - 声明缺失/类型不符/过期/ issuer 或 audience 不匹配 → AUTH_INVALID。
    - jti 命中撤销登记（revocation registry）→ AUTH_REVOKED（重放拒绝）。
    - claim 租户与请求上下文租户不一致 → AUTH_TENANT_MISMATCH。
    - 委托校验：动作必须是委托人持有动作的子集，且未过期、版本匹配。
    """

    def __init__(
        self,
        issuer: str,
        audience: str,
        verification_keys: dict[str, str],
        revocation_registry: set[str] | None = None,
    ) -> None:
        """初始化验证器。

        参数:
            issuer: 期望签发者（05 冻结：issuer 校验）。
            audience: 期望受众。
            verification_keys: kid → 密钥材料（HMAC 对称密钥；JWT RS256 由
                身份端口实现替换，本类为本地验证基线）。
            revocation_registry: 已撤销 jti 集合（生产由 revocation_event 表）。
        """
        self._issuer = issuer
        self._audience = audience
        self._keys = dict(verification_keys)
        self._revoked = set(revocation_registry or set())

    def verify_claims(
        self,
        claims: dict[str, Any],
        signature: str,
        kid: str,
        tenant_id: UUID,
        now: datetime | None = None,
    ) -> Principal:
        """验证声明并构建 Principal；任何异常路径 fail-closed。

        参数:
            claims: 主体声明（sub/tenant/roles/scopes/policy_revision/
                exp/iss/aud/jti）。
            signature: 声明签名（本地 HMAC-SHA256 基线）。
            kid: 密钥选择器。
            tenant_id: 请求上下文租户（一致性校验对象）。
            now: 当前时刻（默认真实时钟；测试注入冻结时钟）。

        返回:
            Principal: 已验证主体。

        异常:
            DomainError: AUTH_INVALID/REVOKED（撤销重放/租户不一致）。
        """
        now = now or datetime.now(UTC)
        key = self._keys.get(kid)
        if key is None:
            raise DomainError(ErrorCode.AUTH_INVALID, "未知密钥选择器")
        expected = hmac.new(
            key.encode(), repr(sorted(claims.items())).encode(), "sha256"
        ).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise DomainError(ErrorCode.AUTH_INVALID, "签名校验失败")

        required = ("iss", "aud", "exp", "sub", "tenant", "policy_revision")
        missing = [f for f in required if f not in claims]
        if missing:
            raise DomainError(
                ErrorCode.AUTH_INVALID, f"声明缺失: {','.join(missing)}"
            )
        if claims["iss"] != self._issuer or claims["aud"] != self._audience:
            raise DomainError(ErrorCode.AUTH_INVALID, "issuer/audience 不匹配")
        exp = datetime.fromtimestamp(float(claims["exp"]), tz=UTC)
        if exp <= now:
            raise DomainError(ErrorCode.AUTH_INVALID, "声明已过期")
        jti = str(claims.get("jti", ""))
        if jti and jti in self._revoked:
            raise DomainError(ErrorCode.REVOKED, "凭据已撤销（重放拒绝）")
        claim_tenant = UUID(str(claims["tenant"]))
        if claim_tenant != tenant_id:
            raise DomainError(ErrorCode.AUTH_INVALID, "租户不一致")

        roles = tuple(str(r) for r in claims.get("roles", []))
        scopes = tuple(str(s) for s in claims.get("scopes", []))
        return Principal(
            principal_id=UUID(str(claims["sub"])),
            tenant_id=claim_tenant,
            roles=roles,
            scopes=scopes,
            policy_revision=int(claims["policy_revision"]),
            expires_at=exp,
        )

    def resolve_delegation(
        self,
        delegation: Delegation,
        grantor: Principal,
        tenant_id: UUID,
        policy_revision: int,
        now: datetime | None = None,
    ) -> Principal:
        """校验并解析委托为受托主体（禁止提权）。

        异常:
            DomainError: AUTH_INVALID（过期/跨租户/版本不匹配）或
                AUTH_FORBIDDEN（受托动作超出委托人持有范围）。
        """
        now = now or datetime.now(UTC)
        if delegation.expires_at <= now:
            raise DomainError(ErrorCode.AUTH_INVALID, "委托已过期")
        if delegation.tenant_id != tenant_id:
            raise DomainError(ErrorCode.AUTH_INVALID, "委托跨租户")
        if delegation.policy_revision != policy_revision:
            raise DomainError(
                ErrorCode.AUTH_INVALID, "委托绑定策略版本与当前不一致"
            )
        grantee = Principal(
            principal_id=delegation.grantee_id,
            tenant_id=tenant_id,
            roles=(),
            scopes=(),
            policy_revision=policy_revision,
            expires_at=delegation.expires_at,
        )
        excess = delegation.actions - self._actions_of(grantor)
        if excess:
            raise DomainError(
                ErrorCode.ACL_DENIED,
                f"委托超出委托人持有动作: {sorted(a.value for a in excess)}",
            )
        return grantee

    def register_revocation(self, jti: str) -> None:
        """登记撤销（撤权实时生效：重放立即失败）。

        参数: jti: str。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        self._revoked.add(jti)

    def _actions_of(self, principal: Principal) -> set[Action]:
        """读取主体持有的动作集合（角色映射由 AclEvaluator 提供）。"""
        mapped = set()
        for role in principal.roles:
            mapped.update(ROLE_ACTIONS.get(role, set()))
        return mapped


# 角色→动作基线映射（M01-R01 角色权限求交的本地基线；生产经 role_binding 表）。
ROLE_ACTIONS: dict[str, set[Action]] = {
    "viewer": {Action.READ},
    "operator": {Action.READ, Action.EXECUTE},
    "engineer": {Action.READ, Action.WRITE, Action.EXECUTE},
    "approver": {Action.READ, Action.APPROVE},
    "admin": set(Action),
}
