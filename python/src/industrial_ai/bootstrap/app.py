"""API 进程组合根：FastAPI 应用工厂与健康/就绪探针。

职责边界（specs/02_ARCHITECTURE.md 分层约束）：
- controller 只做输入校验与身份传递，不直接查业务 repo 或 provider；
- /healthz 为存活探针（liveness），不依赖外部服务；
- /readyz 为就绪探针（readiness），真实检查数据库连通性，
  依赖不可用返回 503 与稳定错误码，绝不返回假就绪。
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text

from industrial_ai.bootstrap.agents import AgentAccess, RunFactory, install_agents
from industrial_ai.bootstrap.assets import AssetFactory, install_assets
from industrial_ai.bootstrap.industrial import IndustrialPorts
from industrial_ai.bootstrap.knowledge import CatalogFactory, install_knowledge
from industrial_ai.bootstrap.memory import install_memory
from industrial_ai.bootstrap.settings import Settings, load_settings
from industrial_ai.bootstrap.skills import install_skills
from industrial_ai.bootstrap.tools import install_tools
from industrial_ai.capabilities.memory.service import MemoryPolicy
from industrial_ai.capabilities.skills.service import SkillPorts
from industrial_ai.capabilities.tools.catalog import ToolCatalog
from industrial_ai.infrastructure.persistence.base import create_engine_from_settings
from industrial_ai.platform.security.pg_access import PgAccess


def create_app(
    settings: Settings | None = None,
    *,
    agent_access: AgentAccess | None = None,
    registered_strategies: frozenset[str] = frozenset(),
    agent_runs: RunFactory | None = None,
    catalog_factory: CatalogFactory | None = None,
    memory_policy: MemoryPolicy | None = None,
    tool_catalog: ToolCatalog | None = None,
    skill_ports: Callable[[Engine, PgAccess], SkillPorts] | None = None,
    asset_ports: AssetFactory | None = None,
    industrial: IndustrialPorts | None = None,
) -> FastAPI:
    """构建 FastAPI 应用实例。

    参数:
        settings: 配置对象；None 时按环境变量加载（生产入口传 env="prod"）。
        agent_access: 注册表、任务和资料目录共用的服务端凭据解析器。
        registered_strategies: 服务端审核通过的策略键集合，不接受动态代码。
        agent_runs: 服务端注入的独立运行工厂，未配置时提交请求将被拒绝。
        catalog_factory: 负责装配受控原件与安全策略的目录工厂，缺失时拒绝访问。
        memory_policy: 复核作用域、来源与保留期限的受信策略，未提供时关闭记忆接口。
        tool_catalog: 绑定预先审核的执行器和连接器。目录路由不执行外部写入。
        skill_ports: 每个请求在真实身份下解析受审业务方法和固定发布。
        asset_ports: 提供资产适用范围、覆盖规则和专业审核，未配置时不对外开放。
        industrial: 按已审工厂显式装配工作流、事实、材料、工作台和经验路由。
    返回:
        FastAPI: 已注册探针、受保护智能体、任务与资料目录路由的应用。
    """
    settings = settings or load_settings()
    engine = create_engine_from_settings(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        """在应用停止接收请求后回收本实例创建的数据库连接池。

        路由闭包仍可能持有引擎，不能依靠垃圾回收释放空闲会话。
        """
        try:
            yield
        finally:
            # 只释放本实例持有的池，不干预其他应用或工作进程的连接。
            engine.dispose()

    app = FastAPI(
        title="industrial-ai", version="0.1.0", docs_url=None, redoc_url=None, lifespan=lifespan
    )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        """存活探针：进程存活即返回，不探测外部依赖。

        返回: dict[str, str]。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return {"status": "alive"}

    @app.get("/readyz")
    def readyz(response: Response) -> Any:
        """就绪探针：真实执行数据库连通性检查。

        返回:
            dict: 依赖全部就绪时 200 与 {"status": "ready"}。
        异常路径:
            依赖不可用时 503 + RFC 风格 problem 结构（错误码见 contracts/errors）。
        """
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception as exc:
            response.status_code = 503
            return JSONResponse(
                status_code=503,
                content={
                    "code": "DEPENDENCY_UNAVAILABLE",
                    "message": "数据库就绪检查失败",
                    "retryable": True,
                    "details": [{"type": type(exc).__name__}],
                },
            )
        return {"status": "ready"}

    app.state.settings = settings
    install_agents(app, engine, agent_access, registered_strategies, agent_runs, industrial)
    install_knowledge(app, engine, agent_access, catalog_factory)
    if memory_policy is not None:
        if agent_access is None:
            raise ValueError("记忆服务需要认证端口")
        install_memory(app, engine, agent_access, memory_policy)
    if tool_catalog is not None:
        if agent_access is None:
            raise ValueError("工具目录需要认证端口")
        install_tools(app, engine, agent_access, tool_catalog)
    if skill_ports is not None:
        if agent_access is None:
            raise ValueError("技能服务需要认证端口")
        install_skills(app, engine, agent_access, skill_ports)
    if asset_ports is not None:
        if agent_access is None:
            raise ValueError("资产目录需要认证端口")
        install_assets(app, engine, agent_access, asset_ports)
    from industrial_ai.kb_slice.api import install

    install(app, settings)
    return app


def main() -> None:
    """API 进程入口：按部署环境配置加载（生产缺配置由 load_settings fail-closed）。

    环境由 INDUSTRIAL_ENVIRONMENT 决定；不得在代码中隐式默认生产，
    也不得用默认值绕过显式配置要求。
    """
    import uvicorn

    settings = load_settings()
    # 主机/端口须由部署配置显式提供（候选值经批准后进入配置基线）。
    app = create_app(settings)
    host = "127.0.0.1" if hasattr(app.state, "kb_service") else "0.0.0.0"
    # 注册表和本地知识库都可能收到包含业务文本的查询参数。
    # 原始访问日志会记录 URL，改由各接口仅输出固定操作名、状态和追踪号。
    uvicorn.run(app, host=host, port=8000, access_log=False)
