"""为智能体注册表装配每请求独立的身份和发布端口。

只使用服务端明确提供的凭据解析器和已审核策略清单，
不读取请求中的身份字段，也不提供默认的上游凭据或身份。
"""

from collections.abc import Callable
from typing import TYPE_CHECKING
from uuid import UUID

from fastapi import FastAPI
from sqlalchemy import Engine

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.agents import agent_router
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.security.pg_access import PgAccess

if TYPE_CHECKING:
    from industrial_ai.runtime.agent_registry.service import AgentRegistry

type AgentAccess = Callable[[Engine, str, UUID], PgAccess]


def install_agents(
    app: FastAPI,
    engine: Engine,
    agent_access: AgentAccess | None,
    registered_strategies: frozenset[str],
) -> None:
    """向已有应用注册 M05 契约，缺失身份依赖时禁止访问。

    入口只交给解析器当前引擎、一次性使用的令牌和服务端追踪号。
    注册表与 M04 共用同一个验签主体，杜绝跨请求复用旧主体。
    """
    strategies = frozenset(registered_strategies)

    def _create(token: str, trace_id: UUID) -> "AgentRegistry":
        """校验服务端认证结果并构建当前请求的注册服务。

        即使凭据解析失败也不能回退到无授权的发布引擎。
        """
        if agent_access is None:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "身份解析器尚未配置")
        access = agent_access(engine, token, trace_id)
        if not isinstance(access, PgAccess) or access.trace_id != trace_id:
            raise DomainError(ErrorCode.AUTH_INVALID, "身份上下文无效")
        from industrial_ai.runtime.agent_registry.service import AgentRegistry

        return AgentRegistry(engine, access, strategies, releases=GovernedReleases(engine, access))

    app.include_router(agent_router(_create))
