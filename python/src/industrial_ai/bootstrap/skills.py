"""将技能管理接口挂到显式选用该能力的应用上。

服务对象只活在单次请求中，处理器不直接接触原始凭据和连接串。
未配置审批和业务端口时，不在启动过程中自行创建替代实现。
"""

from collections.abc import Callable
from uuid import UUID

from fastapi import FastAPI
from sqlalchemy import Engine

from industrial_ai.bootstrap.agents import AgentAccess
from industrial_ai.capabilities.skills.service import SkillPorts, SkillRegistry
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.skills import skill_router
from industrial_ai.platform.security.pg_access import PgAccess


def install_skills(
    app: FastAPI,
    engine: Engine,
    authenticate: AgentAccess,
    ports: Callable[[Engine, PgAccess], SkillPorts],
) -> None:
    """通过与运行服务相同的身份解析器安装技能入口。

    由部署端提供受信配置。凭据、主体和追踪号不能由业务参数指定。
    """

    def factory(token: str, trace_id: UUID) -> SkillRegistry:
        """逐次核对当前请求身份，再装配独立服务。

        拒绝跨请求借用已验签的旧主体，缺失项目不能使用默认项目兜底。
        """
        access = authenticate(engine, token, trace_id)
        if not isinstance(access, PgAccess) or access.trace_id != trace_id:
            raise DomainError(ErrorCode.AUTH_INVALID, "技能请求身份不一致")
        if access.project_id is None:
            raise DomainError(ErrorCode.ACL_DENIED, "技能请求缺少项目范围")
        return SkillRegistry(engine, access, ports(engine, access))

    app.include_router(skill_router(factory))
