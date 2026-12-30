"""受控联合发布入口的应用装配。

只接收服务器提供的验证器与数据库引擎，不从本地环境推断签署身份或外发授权。
"""

from typing import Any
from uuid import UUID

from sqlalchemy import Engine

from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.security.identity import IdentityVerifier
from industrial_ai.platform.security.pg_access import PgAccess


def create_governed_releases(
    engine: Engine,
    *,
    verifier: IdentityVerifier,
    claims: dict[str, Any],
    signature: str,
    kid: str,
    tenant_id: UUID,
    trace_id: UUID,
    project_id: UUID | None = None,
) -> GovernedReleases:
    """按请求验证 M01 身份并装配带实时授权及事务审计的发布服务。

    真实上游需先具备获批身份契约。拒绝任何缺失或无效依赖，
    不允许退回无权限探针的离线实现。
    """
    access = PgAccess.authenticate(
        engine,
        verifier=verifier,
        claims=claims,
        signature=signature,
        kid=kid,
        tenant_id=tenant_id,
        trace_id=trace_id,
        project_id=project_id,
    )
    return GovernedReleases(engine, access)
