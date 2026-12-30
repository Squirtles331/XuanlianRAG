"""M01 请求身份和 PostgreSQL 授权、审计适配器。

只在入口使用调用方提供的签名材料，业务操作持有验签后的主体及撤销引用。
权限检查、成功审计和业务变更在同一连接完成，拒绝审计在回滚后独立落库。
"""

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Self
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.acl import AclEntry, AclEvaluator, ResourceAcl
from industrial_ai.platform.security.contracts import Action, Principal, Scope
from industrial_ai.platform.security.identity import IdentityVerifier


def _record(
    conn: Connection,
    tenant_id: UUID,
    actor_id: UUID,
    trace_id: UUID,
    operation: str,
    resource_id: UUID,
    allowed: bool,
    reason: str,
    details: dict[str, Any],
) -> None:
    """写入仅含固定动作、无正文引用与最小元数据的审计记录。

    调用方负责事务。存储失败必须通知上层，防止关键操作丢失审计。
    """
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", operation) or not re.fullmatch(
        r"[a-zA-Z0-9._-]{1,64}", reason
    ):
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "审计仅允许固定操作码及原因码")
    try:
        conn.execute(
            text(
                "INSERT INTO audit_event "
                "(id,tenant_id,actor_id,action,object_ref,allowed,reason,details,trace_id) "
                "VALUES (:id,:tenant,:actor,:operation,:resource,:allowed,:reason,"
                "CAST(:details AS json),:trace)"
            ),
            {
                "id": uuid4(),
                "tenant": tenant_id,
                "actor": actor_id,
                "trace": trace_id,
                "operation": operation,
                "resource": str(resource_id),
                "allowed": allowed,
                "reason": reason,
                "details": json.dumps(details),
            },
        )
    except SQLAlchemyError:
        # SQL 参数可能包含内部标识，禁止通过异常链进入日志。
        raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "审计写入失败") from None


def _verify(
    verifier: IdentityVerifier, claims: dict[str, Any], signature: str, kid: str, tenant_id: UUID
) -> tuple[Principal, str]:
    """补齐发布与注册边界所需的凭据引用、类型及生效时间检查。

    本地验证器的签名算法由 M01 负责。未知类型不得通过字符串转换变成合法权限。
    """
    # 拷贝顶层声明，防止调用方在验签后替换凭据引用。集合必须是明确的字符串序列。
    claims = dict(claims)
    for key in ("roles", "scopes"):
        values = claims.get(key, [])
        if not isinstance(values, (tuple, list)) or not all(isinstance(v, str) for v in values):
            raise ValueError("非法角色或范围")
        if key in claims and isinstance(values, list):
            claims[key] = values.copy()
    jti = claims.get("jti")
    if not isinstance(jti, str) or not jti.strip() or len(jti) > 128 or "\x00" in jti:
        raise ValueError("缺少有效撤销引用")
    if type(claims.get("policy_revision")) is not int or claims["policy_revision"] < 1:
        raise ValueError("权限版本无效")
    now = datetime.now(UTC)
    if "nbf" in claims and (
        type(claims["nbf"]) not in (float, int) or not claims["nbf"] <= now.timestamp()
    ):
        raise ValueError("身份尚未生效")
    principal = verifier.verify_claims(claims, signature, kid, tenant_id, now=now)
    if principal.tenant_id != tenant_id or principal.expires_at is None:
        raise ValueError("可信主体缺少租户或有效期")
    return principal, jti


@dataclass(frozen=True, slots=True, init=False)
class PgAccess:
    """一个已验签请求的授权上下文。

    只能由签名声明构建，禁止用请求正文中的主体和角色直接装配。
    应用层每次访问都要经当前连接复核凭据和对应资源的权限版本。
    """

    principal: Principal
    trace_id: UUID
    project_id: UUID | None
    _jti: str = field(repr=False)
    _engine: Engine = field(repr=False)

    def __init__(
        self,
        engine: Engine,
        *,
        verifier: IdentityVerifier,
        claims: dict[str, Any],
        signature: str,
        kid: str,
        tenant_id: UUID,
        trace_id: UUID,
        project_id: UUID | None = None,
    ) -> None:
        """校验声明和可信调用上下文后固定不可变身份。

        未通过验签时使用未知主体标记写拒绝记录，不采信未验证的主体标识。
        """
        if not isinstance(engine, Engine) or engine.dialect.name != "postgresql":
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "需要 PostgreSQL 授权存储")
        if (
            not isinstance(tenant_id, UUID)
            or not isinstance(trace_id, UUID)
            or (project_id is not None and not isinstance(project_id, UUID))
        ):
            raise DomainError(ErrorCode.AUTH_INVALID, "缺少可信租户或追踪标识")
        try:
            principal, jti = _verify(verifier, claims, signature, kid, tenant_id)
        except (DomainError, ValueError, TypeError, OverflowError, AttributeError, OSError) as exc:
            code = (
                ErrorCode.REVOKED
                if isinstance(exc, DomainError) and exc.code == ErrorCode.REVOKED
                else ErrorCode.AUTH_INVALID
            )
            try:
                with engine.begin() as conn:
                    _record(
                        conn,
                        tenant_id,
                        UUID(int=0),
                        trace_id,
                        "identity.verify",
                        UUID(int=0),
                        False,
                        code.value,
                        {},
                    )
            except (SQLAlchemyError, DomainError):
                raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "凭据审计不可用") from None
            raise DomainError(code, "请求凭据无效或已撤销") from None
        object.__setattr__(self, "principal", principal)
        object.__setattr__(self, "_jti", jti)
        object.__setattr__(self, "trace_id", trace_id)
        object.__setattr__(self, "project_id", project_id)
        object.__setattr__(self, "_engine", engine)

    @classmethod
    def authenticate(
        cls,
        engine: Engine,
        *,
        verifier: IdentityVerifier,
        claims: dict[str, Any],
        signature: str,
        kid: str,
        tenant_id: UUID,
        trace_id: UUID,
        project_id: UUID | None = None,
    ) -> Self:
        """创建已验证上下文并在交给调用方前查一次凭据撤销表。

        后续操作仍需实时复核，不能缓存首次认证结论。
        """
        access = cls(
            engine,
            verifier=verifier,
            claims=claims,
            signature=signature,
            kid=kid,
            tenant_id=tenant_id,
            trace_id=trace_id,
            project_id=project_id,
        )
        try:
            with engine.begin() as conn:
                access.assert_live(conn)
        except DomainError as exc:
            access.reject(engine, "identity.verify", UUID(int=0), exc.code)
            raise
        except SQLAlchemyError:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "身份存储不可用") from None
        return access

    def assert_live(self, conn: Connection) -> None:
        """在指定事务内检查凭据期限与主库撤销记录。

        没有具体资源的列表操作也需要先检查，避免空结果绕过撤销判断。
        """
        if conn.engine is not self._engine or not conn.in_transaction():
            raise DomainError(ErrorCode.ACL_DENIED, "授权连接与请求不一致或缺少事务")
        if not self.principal.expires_at or self.principal.expires_at <= datetime.now(UTC):
            raise DomainError(ErrorCode.AUTH_INVALID, "请求凭据已过期")
        try:
            revoked = conn.execute(
                text("SELECT 1 FROM revocation_event WHERE tenant_id=:tenant AND jti=:jti"),
                {"tenant": self.principal.tenant_id, "jti": self._jti},
            ).first()
        except SQLAlchemyError:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "撤销检查不可用") from None
        if revoked:
            raise DomainError(ErrorCode.REVOKED, "请求凭据已撤销")

    def authorize(
        self, conn: Connection, resource_id: UUID, action: Action, object_version: str
    ) -> None:
        """按租户、项目、主体、策略版本、角色及对象版本求交。

        行锁维持到业务提交，避免授权检查后并发删除授权条目仍能提交。
        """
        self.assert_live(conn)
        principal = self.principal
        try:
            # 查询只处理目标租户下这一项资源。较新版本即使未再授权当前主体，
            # 也必须使旧版本失效，不能先按主体过滤后误用历史授权。
            rows = (
                conn.execute(
                    text(
                        "SELECT * FROM resource_acl WHERE tenant_id=:tenant AND "
                        "resource_id=:resource AND (project_id IS NULL OR project_id=:project) "
                        "FOR SHARE"
                    ),
                    {
                        "tenant": principal.tenant_id,
                        "resource": resource_id,
                        "project": self.project_id,
                    },
                )
                .mappings()
                .all()
            )
            revision = max((row["policy_revision"] for row in rows), default=0)
            entries = []
            for row in rows:
                if (
                    row["policy_revision"] != revision
                    or (
                        row["subject_id"] is not None
                        and row["subject_id"] != principal.principal_id
                    )
                    or (row["role"] is not None and row["role"] not in principal.roles)
                ):
                    continue
                if row["subject_id"] is None and row["role"] is None:
                    continue
                if not isinstance(row["actions"], list):
                    raise ValueError("授权动作类型非法")
                entries.append(AclEntry.model_validate(dict(row)))
        except SQLAlchemyError:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "授权存储不可用") from None
        except (TypeError, ValueError):
            raise DomainError(ErrorCode.ACL_DENIED, "授权记录无效") from None
        AclEvaluator().evaluate(
            principal,
            Scope(
                tenant_id=principal.tenant_id, project_id=self.project_id, resource_id=resource_id
            ),
            action,
            ResourceAcl(entries, object_version, revision),
            object_version,
        )

    def audit(
        self,
        conn: Connection,
        operation: str,
        resource_id: UUID,
        *,
        allowed: bool,
        reason: str,
        version: str | None = None,
    ) -> None:
        """写当前事务的审计记录，只保留授权版本、范围及受控的对象版本摘要。

        操作和原因由服务端决定，禁止传入请求正文或原始异常文本。
        """
        details: dict[str, Any] = {"policy_revision": self.principal.policy_revision}
        if self.project_id is not None:
            details["project_id"] = str(self.project_id)
        if version is not None:
            import hashlib

            details["version_hash"] = hashlib.sha256(str(version).encode()).hexdigest()
        _record(
            conn,
            self.principal.tenant_id,
            self.principal.principal_id,
            self.trace_id,
            operation,
            resource_id,
            allowed,
            reason,
            details,
        )

    def reject(self, engine: Engine, operation: str, resource_id: UUID, code: ErrorCode) -> None:
        """在业务回滚之后持久化拒绝原因，避免审计跟随失败事务丢失。

        依赖失败不产生放行，返回统一的可诊断依赖错误。
        """
        try:
            with engine.begin() as conn:
                self.audit(conn, operation, resource_id, allowed=False, reason=code.value)
        except SQLAlchemyError:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "拒绝审计不可用") from None
