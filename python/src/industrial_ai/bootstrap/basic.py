"""面向已有认证和任务库的基础工作台及工作流设计器。

不替用户选择发布、注册业务执行器或提供审批证明。任务投影直接来自 M09。
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.agent_runs import Submitter
from industrial_ai.interfaces.qa import QuestionService
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.security.pg_access import PgAccess
from industrial_ai.runtime.agent_registry.service import AgentRegistry
from industrial_ai.runtime.agent_runtime.journal import AgentJournal, SessionTurn
from industrial_ai.runtime.agent_runtime.workbench import (
    CorrectionPolicy,
    Entry,
    Feedback,
    Shortcut,
    Workbench,
)
from industrial_ai.runtime.task_engine.activity import Activity, RecentRuns
from industrial_ai.runtime.task_engine.contracts import CreateTask
from industrial_ai.runtime.task_engine.service import TaskService
from industrial_ai.runtime.workflow_definition.compiler import Compiler
from industrial_ai.runtime.workflow_definition.release import WorkflowPublisher
from industrial_ai.runtime.workflow_definition.service import WorkflowRegistry

type FeedbackTarget = Callable[[Connection, PgAccess, Feedback], bool]
type AnswerPolicy = Callable[[Connection, PgAccess, SessionTurn, UUID | None], bool]


def designer(registry: WorkflowRegistry, releases: GovernedReleases) -> WorkflowPublisher:
    """仅提供内置节点的静态校验与编译。

    编译器没有专业节点许可解析器，无法解析任何外部资源。未接入工程证明时
    禁止绑定正式清单，即使调用者在 HTTP 外直接持有该服务也不能发布。
    """
    return WorkflowPublisher(
        registry,
        releases,
        compiler=lambda _: Compiler(registry.catalog),
        dependencies=lambda *_: (),
        verified=lambda *_: False,
    )


@dataclass(frozen=True, slots=True)
class BasicWorkbench:
    """服务端明确配置的入口与反馈来源核验。

    空入口目录允许查看本人近期任务。反馈目标需要实际问答和纠错来源授权。
    """

    entries: tuple[Entry, ...]
    feedback_target: FeedbackTarget | None
    answer_policy: AnswerPolicy | None = None
    review_correction: CorrectionPolicy | None = None

    def __post_init__(self) -> None:
        """在注册前固定配置，避免多个场景争用同一受理身份。

        不接收动态处理器路径。重新校验复制出来的模型，拒绝畸形或过大的目录。
        """
        if self.answer_policy is not None and self.feedback_target is not None:
            raise ValueError("反馈只能指定一种来源核验方式")
        if len(self.entries) > 128:
            raise ValueError("基础工作台最多支持 128 项入口")
        entries = tuple(Entry.model_validate(item) for item in self.entries)
        if len({(e.agent_id, e.release_id, e.purpose) for e in entries}) != len(entries):
            raise ValueError("同一发布用途不可重复登记")
        object.__setattr__(self, "entries", entries)

    def bind(
        self,
        engine: Engine,
        access: PgAccess,
        registry: AgentRegistry,
        tasks: TaskService,
        runs: Callable[[PgAccess], Submitter] | None,
    ) -> Workbench:
        """每次请求将任务查询与注册表固定到同一访问上下文。

        只读工作台不构造推理端口，提要按需取得本次身份下的问答服务。
        """
        activity = RecentRuns(tasks)
        journal = AgentJournal(engine, access, registry)

        def recent(conn: Connection, subject: PgAccess, limit: int) -> Iterable[Shortcut]:
            """只提供已授权的任务定位符，不向工作台传输正文和内部状态。

            运行状态和结果仍由任务中心读取。
            """
            for item in activity.recent(conn, subject, limit):
                yield Shortcut(
                    kind=item.kind, ref=item.task, run_id=item.run, revision=item.revision
                )

        def inspect(conn: Connection, subject: PgAccess, item: Shortcut) -> bool:
            """复查项目内对应的实际运行，不能将待办替换为其他任务。

            撤权后不会返回旧版本导航。
            """
            if not item.run_id or item.kind not in ("task", "pending", "exception"):
                return False
            return activity.visible(
                conn, subject, Activity(item.kind, item.ref, item.run_id, item.revision)
            )

        def target(conn: Connection, subject: PgAccess, data: Feedback) -> bool:
            """反馈读写都必须实时校验原始回答、证据和纠错对象权限。

            未提供可信目标读取端口时拒绝访问。
            """
            if subject is not access:
                return False
            if self.answer_policy is not None:
                turn = journal.submitted_answer(
                    conn, access, data.run_id, data.result_id, data.expected_revision
                )
                # 受信读取端在同一事务复查知识引用、派生输入和纠错对象。
                # 目标由历史登记确定，策略只允许收窄可见性。
                return self.answer_policy(conn, access, turn, data.correction_ref) is True
            if self.feedback_target is None:
                return False
            return self.feedback_target(conn, access, data) is True

        def submit(session: UUID, data: CreateTask, key: str) -> dict[str, Any]:
            """只向受控的会话问答端口提交资料提要。

            缺少问答服务时不允许提交为通用任务。
            """
            if runs is not None:
                service = runs(access)
                if isinstance(service, QuestionService):
                    return service.submit_question(session, data, key)
            raise DomainError(ErrorCode.NODE_DISABLED, "未启用会话提要")

        return Workbench(
            access,
            activity.transaction,
            self.entries,
            registry.resolve_for_task,
            recent,
            inspect,
            target,
            submit,
            self.review_correction,
        )
