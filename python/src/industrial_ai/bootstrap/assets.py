"""在组合根中将受信请求上下文交给工业资产目录。

不允许由调用方从请求字段自行构造租户、项目或专业审批端。
"""

from collections.abc import Callable
from uuid import UUID

from fastapi import FastAPI
from sqlalchemy import Engine

from industrial_ai.bootstrap.agents import AgentAccess
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.service import AssetCatalog, AssetPorts
from industrial_ai.interfaces.assets import asset_router
from industrial_ai.platform.security.pg_access import PgAccess

type AssetFactory = Callable[[Engine, PgAccess], AssetPorts]


def install_assets(
    app: FastAPI, engine: Engine, authenticate: AgentAccess, ports: AssetFactory
) -> None:
    """复用现有身份解析和发布服务，不安装未授权默认策略。

    每次请求都检查项目，避免复用前一次请求的发布授权或审计标识。
    """

    def factory(token: str, trace: UUID) -> AssetCatalog:
        """通过当前请求构造资产目录，拒绝身份串用。

        目录内部仍须按实际操作和资源逐一判断权限。
        """
        access = authenticate(engine, token, trace)
        if not isinstance(access, PgAccess) or access.trace_id != trace:
            raise DomainError(ErrorCode.AUTH_INVALID, "资产请求身份不一致")
        if access.project_id is None:
            raise DomainError(ErrorCode.ACL_DENIED, "资产请求缺少项目")
        return AssetCatalog(engine, access, ports(engine, access))

    app.include_router(asset_router(factory))
