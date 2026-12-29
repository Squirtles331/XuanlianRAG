"""将目录服务、存储与安全策略接入当前请求的可信上下文。

凭据经 M01 验证后才交给业务工厂。未配置工厂时禁止访问，
不会使用本地开发资料或随应用自动构造安全扫描回执。
"""

from collections.abc import Callable
from typing import TYPE_CHECKING
from uuid import UUID

from fastapi import FastAPI
from sqlalchemy import Engine

from industrial_ai.bootstrap.agents import AgentAccess
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.knowledge import knowledge_router
from industrial_ai.platform.security.pg_access import PgAccess

if TYPE_CHECKING:
    from industrial_ai.knowledge.catalog.service import Catalog

type CatalogFactory = Callable[[Engine, PgAccess], "Catalog"]


def install_knowledge(
    app: FastAPI,
    engine: Engine,
    agent_access: AgentAccess | None,
    catalog_factory: CatalogFactory | None,
) -> None:
    """注册知识空间与文档路由，按请求创建目录服务。

    服务端提供验签器和工厂。接口仅接收本请求凭据，不接受指定主体或存储。
    """

    def _catalog(token: str, trace_id: UUID) -> "Catalog":
        """复核已验签上下文与服务端追踪号一致。

        凭据验证失败时不调用目录工厂，避免将前次请求的身份带入当前操作。
        """
        if agent_access is None:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "身份解析器尚未配置")
        access = agent_access(engine, token, trace_id)
        if not isinstance(access, PgAccess) or access.trace_id != trace_id:
            raise DomainError(ErrorCode.AUTH_INVALID, "请求身份上下文无效")
        if catalog_factory is None:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "资料目录尚未配置")
        return catalog_factory(engine, access)

    app.include_router(knowledge_router(_catalog))
