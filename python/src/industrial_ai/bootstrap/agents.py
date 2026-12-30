"""为智能体注册表和任务引擎装配每请求独立的身份和发布端口。

只使用服务端明确提供的凭据解析器和已审核策略清单，
不读取请求中的身份字段，也不提供默认的上游凭据或身份。
"""

from collections.abc import Callable
from typing import TYPE_CHECKING
from uuid import UUID

from fastapi import FastAPI
from sqlalchemy import Engine

from industrial_ai.bootstrap.industrial import IndustrialPorts, install_industrial
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.agent_runs import Submitter, agent_run_router
from industrial_ai.interfaces.agents import agent_router
from industrial_ai.interfaces.human_actions import human_router
from industrial_ai.interfaces.qa import qa_router
from industrial_ai.interfaces.run_events import event_router
from industrial_ai.interfaces.tasks import task_router
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.security.pg_access import PgAccess

if TYPE_CHECKING:
    from industrial_ai.runtime.agent_registry.service import AgentRegistry
    from industrial_ai.runtime.task_engine.service import TaskService

type AgentAccess = Callable[[Engine, str, UUID], PgAccess]
type RunFactory = Callable[[Engine, PgAccess, "AgentRegistry", "TaskService"], Submitter]


def install_agents(
    app: FastAPI,
    engine: Engine,
    agent_access: AgentAccess | None,
    registered_strategies: frozenset[str],
    agent_runs: RunFactory | None = None,
    industrial: IndustrialPorts | None = None,
) -> None:
    """向已有应用注册 M05、M06、M09 契约，缺失身份依赖时禁止访问。

    入口只交给解析器当前引擎、一次性使用的令牌和服务端追踪号。
    注册表与 M04 共用同一个验签主体，杜绝跨请求复用旧主体。
    """
    strategies = frozenset(registered_strategies)

    def _authenticate(token: str, trace_id: UUID) -> PgAccess:
        """校验服务端返回的主体与当前请求追踪号一致。

        即使凭据解析失败也不能回退到无授权的发布引擎。
        """
        if agent_access is None:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "身份解析器尚未配置")
        access = agent_access(engine, token, trace_id)
        if not isinstance(access, PgAccess) or access.trace_id != trace_id:
            raise DomainError(ErrorCode.AUTH_INVALID, "身份上下文无效")
        return access

    def _registry(access: PgAccess) -> "AgentRegistry":
        """装配当前主体的注册表。

        发布查询与注册表共用同一身份，不允许客户端提供不同的上游权限。
        """
        from industrial_ai.runtime.agent_registry.service import AgentRegistry

        return AgentRegistry(engine, access, strategies, releases=GovernedReleases(engine, access))

    def _task_service(access: PgAccess, registry: "AgentRegistry") -> "TaskService":
        """将任务引擎和运行记录装配到同一主体及注册表。

        重试时沿用可信登记端口，禁止新运行绕过原有发布和预算约束。
        """
        from industrial_ai.runtime.agent_runtime.journal import AgentJournal
        from industrial_ai.runtime.task_engine.service import TaskService

        return TaskService(
            engine,
            access,
            registry=registry,
            retry_registration=AgentJournal(engine, access, registry).retry,
        )

    def _tasks(token: str, trace_id: UUID) -> "TaskService":
        """为任务查询、控制和订阅装配当前请求的服务。

        每批查询独立验签，避免跨请求缓存主体或授权结果。
        """
        access = _authenticate(token, trace_id)
        return _task_service(access, _registry(access))

    def _submitter(access: PgAccess) -> Submitter:
        """为独立运行绑定同一组可信依赖。

        凭据仅解析一次。缺少运行装配时禁止回退到直接创建任务。
        """
        if agent_runs is None:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "运行服务尚未配置")
        registry = _registry(access)
        return agent_runs(engine, access, registry, _task_service(access, registry))

    def _runs(token: str, trace_id: UUID) -> Submitter:
        """为已有问答接口解析一次身份。

        工业场景改用已解析的访问上下文，禁止再次解析出另一个主体。
        """
        return _submitter(_authenticate(token, trace_id))

    app.include_router(agent_router(lambda token, trace: _registry(_authenticate(token, trace))))
    app.include_router(agent_run_router(_runs))
    app.include_router(qa_router(_runs))
    app.include_router(task_router(_tasks))
    app.include_router(event_router(_tasks))
    app.include_router(human_router(_tasks))
    if industrial is not None:
        if agent_access is None:
            raise ValueError("工业服务需要认证端口")
        install_industrial(
            app,
            engine,
            _authenticate,
            industrial,
            _submitter if agent_runs is not None else None,
            registry_for=_registry,
            tasks_for=_task_service,
        )
