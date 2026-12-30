"""组合根按受信依赖装配工作流、事实、成果和工业业务入口。

每次请求只解析一次凭据，声明服务缺失时不安装该组路由。真实审核、知识读取、
预算和执行器仍由部署端显式提供，没有模拟服务或默认通过的回退。
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from uuid import UUID

from fastapi import FastAPI
from sqlalchemy import Engine

from industrial_ai.bootstrap.basic import AnswerPolicy, BasicWorkbench, FeedbackTarget, designer
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.delivery import Delivery
from industrial_ai.engines.artifact.planning import PlannedDelivery
from industrial_ai.engines.fact.service import FactService
from industrial_ai.engines.fact.snapshots import SnapshotService
from industrial_ai.industry.assets.experience import Experiences, Ports, workbench_source
from industrial_ai.interfaces.agent_runs import Submitter
from industrial_ai.interfaces.delivery import delivery_router
from industrial_ai.interfaces.experience import experience_router
from industrial_ai.interfaces.facts import fact_router
from industrial_ai.interfaces.industrial_runs import industrial_run_router
from industrial_ai.interfaces.planned_delivery import planned_delivery_router
from industrial_ai.interfaces.snapshots import snapshot_router
from industrial_ai.interfaces.workbench import workbench_router
from industrial_ai.interfaces.workflow_releases import workflow_releases_router
from industrial_ai.interfaces.workflows import workflows_router
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.security.pg_access import PgAccess
from industrial_ai.runtime.agent_registry.service import AgentRegistry
from industrial_ai.runtime.agent_runtime.workbench import CorrectionPolicy, Entry, Workbench
from industrial_ai.runtime.task_engine.service import TaskService
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.release import WorkflowPublisher
from industrial_ai.runtime.workflow_definition.service import WorkflowRegistry
from industrial_ai.runtime.workflow_engine.decisions import control_nodes


@dataclass(frozen=True, slots=True)
class IndustrialPorts:
    """由服务端固定的领域工厂与节点目录。

    快照必须共享本次请求的事实服务，发布必须共用同一工作流目录。
    资料分析、诊断、规划和材料编写还需要 M06 的受信运行端口。
    """

    nodes: NodeCatalog | None = None
    publisher: Callable[[WorkflowRegistry, GovernedReleases], WorkflowPublisher] | None = None
    facts: Callable[[Engine, PgAccess], FactService] | None = None
    snapshots: Callable[[FactService], SnapshotService] | None = None
    delivery: Callable[[Engine, PgAccess], Delivery] | None = None
    workbench: Callable[[Engine, PgAccess], Workbench] | None = None
    experience: Callable[[Engine, PgAccess], Ports] | None = None
    basic_workbench: BasicWorkbench | None = None
    planned_delivery: Callable[[Delivery], PlannedDelivery] | None = None

    @classmethod
    def basic(
        cls,
        *,
        entries: tuple[Entry, ...] = (),
        feedback_target: FeedbackTarget | None = None,
        answer_policy: AnswerPolicy | None = None,
        review_correction: CorrectionPolicy | None = None,
        experience: Callable[[Engine, PgAccess], Ports] | None = None,
        facts: Callable[[Engine, PgAccess], FactService] | None = None,
        snapshots: Callable[[FactService], SnapshotService] | None = None,
        delivery: Callable[[Engine, PgAccess], Delivery] | None = None,
        planned_delivery: Callable[[Delivery], PlannedDelivery] | None = None,
    ) -> "IndustrialPorts":
        """用内置控制节点装配设计器及本人近期任务视图。

        有受信运行服务后可添加固定场景入口。需要业务执行器、正式发布或签核时
        必须单独提供完整服务，基础配置不会补造业务授权。
        """
        return cls(
            nodes=NodeCatalog(control_nodes()),
            publisher=designer,
            basic_workbench=BasicWorkbench(
                entries, feedback_target, answer_policy, review_correction
            ),
            experience=experience,
            facts=facts,
            snapshots=snapshots,
            delivery=delivery,
            planned_delivery=planned_delivery,
        )

    def __post_init__(self) -> None:
        """拒绝缺少上游服务的配置。

        避免子路由自行选择另一套认证、数据库或目录。
        """
        if self.publisher is not None and self.nodes is None:
            raise ValueError("工作流发布需要节点目录")
        if self.snapshots is not None and self.facts is None:
            raise ValueError("快照需要事实服务")
        if self.planned_delivery is not None and self.delivery is None:
            raise ValueError("规划出稿需要材料交付服务")
        if (
            self.basic_workbench
            and self.basic_workbench.review_correction
            and self.experience is None
        ):
            raise ValueError("脱敏纠错审核需要经验服务")
        if self.workbench is not None and self.basic_workbench is not None:
            raise ValueError("工作台不能同时使用两种身份工厂")
        if (
            self.basic_workbench
            and self.experience
            and self.basic_workbench.feedback_target is None
            and self.basic_workbench.answer_policy is None
        ):
            raise ValueError("基础版经验候选需要工作台反馈核验")


def install_industrial(
    app: FastAPI,
    engine: Engine,
    authenticate: Callable[[str, UUID], PgAccess],
    ports: IndustrialPorts,
    runs: Callable[[PgAccess], Submitter] | None,
    *,
    registry_for: Callable[[PgAccess], AgentRegistry],
    tasks_for: Callable[[PgAccess, AgentRegistry], TaskService],
) -> None:
    """将各工作包现有路由挂到唯一的 FastAPI 应用。

    任务事件已由任务模块挂载，此处只包含经验候选本身，避免重复订阅或覆盖。
    """

    basic = ports.basic_workbench
    if basic is not None and basic.entries and runs is None:
        raise ValueError("启用业务场景必须提供受信运行工厂")

    def bind[T](make: Callable[[PgAccess], T]) -> Callable[[str, UUID], T]:
        """在域服务创建之前核实本次请求拥有项目身份。

        认证和追踪标识校验委托给 M05、M09 共用的凭据解析入口。
        """

        def factory(token: str, trace: UUID) -> T:
            """逐请求绑定经认证的上下文。

            不跨请求保留可撤销的权限或实例。
            """
            access = authenticate(token, trace)
            if access.project_id is None:
                raise DomainError(ErrorCode.ACL_DENIED, "工业服务缺少项目")
            return make(access)

        return factory

    def registry(access: PgAccess) -> WorkflowRegistry:
        """固定注册目录，缺失时拒绝构造。

        注册与发布使用同一套节点版本和启用策略。
        """
        if ports.nodes is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "工作流未配置")
        return WorkflowRegistry(engine, access, ports.nodes)

    def publish(access: PgAccess) -> WorkflowPublisher:
        """将当前节点目录和发布读取权限交给受信编译工厂。

        回调不得切换或缓存其他主体的目录。
        """
        if ports.publisher is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "工作流发布未配置")
        current = registry(access)
        releases = GovernedReleases(engine, access)
        service = ports.publisher(current, releases)
        if service.registry is not current or service.releases is not releases:
            raise DomainError(ErrorCode.ACL_DENIED, "工作流发布上下文不一致")
        return service

    def facts(access: PgAccess) -> FactService:
        """确保事实服务在当前数据库及身份内读取证据。

        仅主体编号相同也不能复用旧追踪上下文。
        """
        if ports.facts is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "事实服务未配置")
        service = ports.facts(engine, access)
        if service.access is not access or service.engine is not engine:
            raise DomainError(ErrorCode.ACL_DENIED, "事实服务上下文不一致")
        return service

    def snapshots(access: PgAccess) -> SnapshotService:
        """冻结事实时沿用本次请求的同一事实服务。

        签核与指标端口不得绕开已绑定的数据源。
        """
        if ports.snapshots is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "快照服务未配置")
        current = facts(access)
        service = ports.snapshots(current)
        if service.facts is not current:
            raise DomainError(ErrorCode.ACL_DENIED, "快照上下文不一致")
        return service

    def delivery(access: PgAccess) -> Delivery:
        """仅接受已绑定材料库与中央审核的成果服务。

        不允许切换成其他项目的成果读写端口。
        """
        if ports.delivery is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "成果服务未配置")
        service = ports.delivery(engine, access)
        if service.access is not access or service.engine is not engine:
            raise DomainError(ErrorCode.ACL_DENIED, "成果服务上下文不一致")
        return service

    def workbench(access: PgAccess) -> Workbench:
        """核对工作台与运行端身份一致。

        场景、智能体与发布版本仍由工作台实时检查。
        """
        if basic is not None:
            agents = registry_for(access)
            return basic.bind(engine, access, agents, tasks_for(access, agents), runs)
        if ports.workbench is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "工作台未配置")
        service = ports.workbench(engine, access)
        if service.access is not access:
            raise DomainError(ErrorCode.ACL_DENIED, "工作台上下文不一致")
        return service

    if ports.nodes is not None:
        app.include_router(workflows_router(bind(registry)))
    if ports.publisher is not None:
        app.include_router(
            workflow_releases_router(bind(publish), design_only=ports.publisher is designer)
        )
    if ports.facts is not None:
        app.include_router(fact_router(bind(facts)))
    if ports.snapshots is not None:
        app.include_router(snapshot_router(bind(snapshots)))
    if ports.delivery is not None:
        app.include_router(delivery_router(bind(delivery)))
    planned = ports.planned_delivery
    if planned is not None:

        def from_plan(access: PgAccess) -> PlannedDelivery:
            """把规划与草稿交付固定到本次请求的同一个服务。

            拒绝工厂复用先前主体的交付实例，调用端不能选择其他项目。
            """
            current = delivery(access)
            service = planned(current)
            if service.delivery is not current:
                raise DomainError(ErrorCode.ACL_DENIED, "规划交付服务上下文不一致")
            return service

        app.include_router(planned_delivery_router(bind(from_plan)))
    if ports.workbench is not None or basic is not None:
        scenes = frozenset(e.scene for e in basic.entries) if basic else None
        app.include_router(
            workbench_router(
                bind(workbench),
                summaries=scenes is None or "summary" in scenes,
                feedback_enabled=basic is None
                or basic.feedback_target is not None
                or basic.answer_policy is not None,
            )
        )
        if runs is not None:
            app.include_router(
                industrial_run_router(bind(lambda a: (workbench(a), runs(a))), scenes=scenes)
            )
    experience = ports.experience
    if experience is not None:

        def candidates(access: PgAccess) -> Experiences:
            """从本次工作台授权的真实纠错创建经验候选。

            在业务事务内复核反馈，专业端只能补充脱敏与资产字段。
            独立的完整装配仍由部署方提供来源端口。
            """
            current = experience(engine, access)
            if basic is not None:
                current = replace(
                    current, source=workbench_source(workbench(access).correction, current.source)
                )
            return Experiences(access, current)

        app.include_router(experience_router(bind(candidates)))
