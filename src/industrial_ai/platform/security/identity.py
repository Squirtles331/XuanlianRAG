"""M01 可信身份验证：声明校验、撤销检查与委托解析（WP-013）。

实现边界（M01-R01/R02 + IN01 缺口声明）：
- 真实 Java issuer 契约待 IN01。此处仅提供本地 HMAC 声明验证，
  真实联调需按获批契约注入身份端口，禁止把测试凭据用于生产。
- 伪造 claim、跨租户 claim、过期、撤销后重放一律拒绝（fail-closed）。
- 畸形 claim 字段（exp/tenant/sub/policy_revision）fail-closed 为统一
  DomainError(AUTH_INVALID)，不泄漏原文/secret，不抛裸异常冒充「拒绝」。
- 委托只授予委托人自身持有动作的子集（禁止提权），并受策略版本约束；
  先校验委托签发主体（grantor_id）与提供主体标识一致，杜绝标识错配提权。
- 拒绝决策经可注入审计端口（AuditWriter）记录；审计为 best-effort，审计
  失败不得吞掉或替换原始 fail-closed 拒绝。
"""

import hmac
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any, NoReturn
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.audit import AuditWriter
from industrial_ai.platform.security.contracts import (
    Action,
    Delegation,
    Principal,
)


class IdentityVerifier:
    """可信身份验证器：claims → Principal；一切失败 fail-closed。

    约束：
    - 声明缺失/类型不符/过期/ issuer 或 audience 不匹配 → AUTH_INVALID。
    - 畸形字段（exp/tenant/sub/policy_revision）→ AUTH_INVALID（不抛裸异常）。
    - jti 命中撤销登记（revocation registry）→ AUTH_REVOKED（重放拒绝）。
    - claim 租户与请求上下文租户不一致 → AUTH_TENANT_MISMATCH。
    - 委托校验：grantor_id 与提供主体一致、动作必须是委托人持有动作的子集，
      且未过期、版本匹配。
    - 可选审计端口：拒绝决策经 AuditWriter.record 记录（best-effort）。
    """

    def __init__(
        self,
        issuer: str,
        audience: str,
        verification_keys: dict[str, str],
        revocation_registry: set[str] | None = None,
        audit: AuditWriter | None = None,
    ) -> None:
        """初始化验证器。

        参数:
            issuer: 期望签发者（05 冻结：issuer 校验）。
            audience: 期望受众。
            verification_keys: kid → 密钥材料（HMAC 对称密钥；JWT RS256 由
                身份端口实现替换，本类为本地验证基线）。
            revocation_registry: 已撤销 jti 集合（生产由 revocation_event 表）。
            audit: 可选审计端口；None 时不审计（向后兼容）。
        """
        self._issuer = issuer
        self._audience = audience
        self._keys = dict(verification_keys)
        self._revoked = set(revocation_registry or set())
        self._audit = audit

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
            self._reject_verify(tenant_id, claims, "未知密钥选择器", str(kid))
        expected = hmac.new(
            key.encode(), repr(sorted(claims.items())).encode(), "sha256"
        ).hexdigest()
        if not signature.isascii() or not hmac.compare_digest(signature, expected):
            self._reject_verify(tenant_id, claims, "签名校验失败", str(kid))

        required = ("iss", "aud", "exp", "sub", "tenant", "policy_revision")
        missing = [f for f in required if f not in claims]
        if missing:
            self._reject_verify(tenant_id, claims, f"声明缺失: {','.join(missing)}")
        if claims["iss"] != self._issuer or claims["aud"] != self._audience:
            self._reject_verify(tenant_id, claims, "issuer/audience 不匹配")

        # 转换与比较均在受控边界内完成。非法时间戳、无穷大和布尔值
        # 都不能变成无期限授权，也不能把底层日期异常传到 HTTP 层。
        def timestamp(field: str) -> datetime:
            """把声明时间规范为 UTC，越界时统一拒绝并审计。

            调用方已检查字段存在，日志只包含字段名。
            """
            value = claims[field]
            if isinstance(value, bool):
                self._reject_verify(tenant_id, claims, f"声明字段格式非法: {field}")
            try:
                return datetime.fromtimestamp(float(value), tz=UTC)
            except (ValueError, TypeError, OverflowError, OSError):
                self._reject_verify(tenant_id, claims, f"声明字段格式非法: {field}")

        exp = timestamp("exp")
        if "nbf" in claims and timestamp("nbf") > now:
            self._reject_verify(tenant_id, claims, "凭据尚未生效")
        if exp <= now:
            self._reject_verify(tenant_id, claims, "声明已过期")
        jti = str(claims.get("jti", ""))
        if jti and jti in self._revoked:
            self._audit_record(
                action="identity.verify",
                tenant_id=tenant_id,
                actor_id=self._actor_from_claims(claims),
                object_ref="claims",
                allowed=False,
                reason="凭据已撤销（重放拒绝）",
            )
            raise DomainError(ErrorCode.REVOKED, "凭据已撤销（重放拒绝）")
        try:
            claim_tenant = UUID(str(claims["tenant"]))
        except (ValueError, TypeError):
            self._reject_verify(tenant_id, claims, "声明字段格式非法: tenant")
        if claim_tenant != tenant_id:
            self._reject_verify(tenant_id, claims, "租户不一致")

        # 拒绝映射和单个字符串，防止迭代键名或字符产生额外角色。
        for name in ("roles", "scopes"):
            items = claims.get(name, ())
            if not isinstance(items, (list, tuple)) or not all(
                isinstance(item, str) and item.strip() for item in items
            ):
                self._reject_verify(tenant_id, claims, f"声明字段格式非法: {name}")
        roles = tuple(claims.get("roles", ()))
        scopes = tuple(claims.get("scopes", ()))
        try:
            principal_id = UUID(str(claims["sub"]))
        except (ValueError, TypeError):
            self._reject_verify(tenant_id, claims, "声明字段格式非法: sub")
        raw_revision = claims["policy_revision"]
        if not isinstance(raw_revision, (int, str)) or isinstance(raw_revision, bool):
            self._reject_verify(tenant_id, claims, "声明字段格式非法: policy_revision")
        try:
            policy_revision = int(raw_revision)
        except ValueError:
            self._reject_verify(tenant_id, claims, "声明字段格式非法: policy_revision")
        if policy_revision < 1:
            self._reject_verify(tenant_id, claims, "声明字段格式非法: policy_revision")
        return Principal(
            principal_id=principal_id,
            tenant_id=claim_tenant,
            roles=roles,
            scopes=scopes,
            policy_revision=policy_revision,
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
            DomainError: AUTH_INVALID（过期/跨租户/版本不匹配/grantor 错配）或
                AUTH_FORBIDDEN（受托动作超出委托人持有范围）。
        """
        now = now or datetime.now(UTC)
        if delegation.grantor_id != grantor.principal_id:
            self._reject_delegation(delegation, grantor, tenant_id, "委托签发主体与提供主体不一致")
        if delegation.expires_at.tzinfo is None or delegation.expires_at <= now:
            self._reject_delegation(delegation, grantor, tenant_id, "委托已过期")
        if delegation.tenant_id != tenant_id or grantor.tenant_id != tenant_id:
            self._reject_delegation(delegation, grantor, tenant_id, "委托跨租户")
        if (
            delegation.policy_revision != policy_revision
            or grantor.policy_revision != policy_revision
        ):
            self._reject_delegation(delegation, grantor, tenant_id, "委托绑定策略版本与当前不一致")
        # 受托方有效期只能缩短。授权人的版本或有效期发生变化后，
        # 旧凭据不得凭一条更长的委派记录恢复权限。
        expires = delegation.expires_at
        if grantor.expires_at is not None:
            if grantor.expires_at.tzinfo is None or grantor.expires_at <= now:
                self._reject_delegation(delegation, grantor, tenant_id, "委托人凭据已过期")
            expires = min(expires, grantor.expires_at)
        grantee = Principal(
            principal_id=delegation.grantee_id,
            tenant_id=tenant_id,
            roles=(),
            scopes=(),
            policy_revision=policy_revision,
            expires_at=expires,
        )
        excess = delegation.actions - self._actions_of(grantor)
        if excess:
            self._reject_delegation(
                delegation,
                grantor,
                tenant_id,
                f"委托超出委托人持有动作: {sorted(a.value for a in excess)}",
                code=ErrorCode.ACL_DENIED,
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

    def _reject_verify(
        self,
        tenant_id: UUID,
        claims: dict[str, Any],
        reason: str,
        object_ref: str = "claims",
    ) -> NoReturn:
        """审计并拒绝 verify_claims 决策（fail-closed）。

        边界：先经审计端口记录（best-effort），再抛 AUTH_INVALID；审计失败
        不影响拒绝。actor_id 取 claims["sub"]，解析失败用零 UUID 哨兵。
        """
        self._audit_record(
            action="identity.verify",
            tenant_id=tenant_id,
            actor_id=self._actor_from_claims(claims),
            object_ref=object_ref,
            allowed=False,
            reason=reason,
        )
        raise DomainError(ErrorCode.AUTH_INVALID, reason)

    def _reject_delegation(
        self,
        delegation: Delegation,
        grantor: Principal,
        tenant_id: UUID,
        reason: str,
        code: ErrorCode = ErrorCode.AUTH_INVALID,
    ) -> NoReturn:
        """审计并拒绝委托解析决策（fail-closed）。

        边界：审计失败不影响拒绝；默认 AUTH_INVALID，提权路径用 ACL_DENIED。
        """
        self._audit_record(
            action="identity.delegation",
            tenant_id=tenant_id,
            actor_id=grantor.principal_id,
            object_ref=str(delegation.delegation_id),
            allowed=False,
            reason=reason,
        )
        raise DomainError(code, reason)

    @staticmethod
    def _actor_from_claims(claims: dict[str, Any]) -> UUID:
        """解析 claims["sub"] 为审计 actor_id（失败用零 UUID 哨兵）。

        边界：审计自身不得抛异常，故解析失败统一回退 UUID(int=0)，保证
        fail-closed 拒绝不因审计被干扰。
        """
        try:
            return UUID(str(claims.get("sub", "")))
        except (ValueError, TypeError, AttributeError):
            return UUID(int=0)

    def _audit_record(
        self,
        *,
        action: str,
        tenant_id: UUID,
        actor_id: UUID,
        object_ref: str,
        allowed: bool,
        reason: str,
    ) -> None:
        """经注入审计端口记录事件（best-effort）。

        边界：audit 未注入（None）时跳过；audit.record 异常被隔离，不得吞掉
        或替换原始 fail-closed 拒绝（M01-R02 安全优先）。
        """
        if self._audit is None:
            return
        with suppress(Exception):
            self._audit.record(
                tenant_id=tenant_id,
                actor_id=actor_id,
                action=action,
                object_ref=object_ref,
                allowed=allowed,
                reason=reason,
            )


# 角色→动作基线映射（M01-R01 角色权限求交的本地基线；生产经 role_binding 表）。
ROLE_ACTIONS: dict[str, set[Action]] = {
    "viewer": {Action.READ},
    "operator": {Action.READ, Action.EXECUTE},
    "engineer": {Action.READ, Action.WRITE, Action.EXECUTE},
    "approver": {Action.READ, Action.APPROVE},
    "admin": set(Action),
}
