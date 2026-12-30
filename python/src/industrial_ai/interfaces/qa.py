"""受保护的证据问答会话入口。

复用独立智能体的身份解析、固定发布、工作队列和错误脱敏。
HTTP 层只提交受控输入引用，不能自行赋予证据、工具或外发权限。
"""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Protocol, runtime_checkable
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.agent_runs import RunReceipt, Submitter, _RunRoute
from industrial_ai.interfaces.http import Credential, IdempotencyKey
from industrial_ai.runtime.agent_runtime.contracts import AgentSession, QuestionHistory
from industrial_ai.runtime.task_engine.contracts import CreateTask


class OpenQuestionSession(BaseModel):
    """选择本会话固定的问答范围和绝对过期时刻。

    有效期和用途使用任务协议的同一组字段约束。不接受调用者上传主体标识。
    """

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    agent_id: UUID
    release_id: UUID
    purpose: Annotated[str, CreateTask.model_fields["purpose"]]
    expires_at: Annotated[AwareDatetime, CreateTask.model_fields["deadline"]]


class SessionReceipt(BaseModel):
    """会话创建的最小回执。

    不暴露内部身份、授权凭据或审批记录。
    """

    session_id: UUID
    agent_id: UUID
    release_id: UUID
    purpose: str
    version: int
    expires_at: AwareDatetime


class SessionPage(BaseModel):
    """可重新打开的问答会话页。

    每项仅含开展后续问答所需的定位和到期信息。
    """

    items: tuple[SessionReceipt, ...]
    next_cursor: UUID | None


@runtime_checkable
class SessionDirectory(Protocol):
    """允许部署端单独提供会话目录。

    已有问答服务仍能独立受理问题，未提供目录时禁止猜测会话编号。
    """

    def list_qa_sessions(
        self,
        agent: UUID,
        purpose: str,
        release: UUID,
        *,
        before: UUID | None = None,
        limit: int = 20,
    ) -> tuple[tuple[AgentSession, ...], UUID | None]:
        """返回当前主体的有效会话和排他游标。

        必须按运行服务的固定发布取值。
        """
        ...


@runtime_checkable
class QuestionService(Protocol):
    """仅接收本次鉴权产生的受信运行服务。

    旧运行工厂未提供问答能力时拒绝访问，禁止自动回退到普通对话。
    """

    def open_qa_session(
        self, agent: UUID, purpose: str, release: UUID, expires_at: datetime, key: str
    ) -> AgentSession:
        """创建或重放问答会话。

        每次均需复核固定范围和到期时间。
        """
        ...

    def submit_question(self, session_id: UUID, data: CreateTask, key: str) -> dict[str, Any]:
        """提交单轮问答到 M09。

        返回受理回执，不在 HTTP 线程内运行模型。
        """
        ...

    def messages(
        self,
        session_id: UUID,
        agent: UUID,
        purpose: str,
        release: UUID,
        *,
        before: UUID | None = None,
        limit: int = 20,
    ) -> QuestionHistory:
        """按当前授权读取完整问答。

        不展示部分输出、未提交结果和失去访问权的证据。
        """
        ...


def qa_router(factory: Callable[[str, UUID], Submitter]) -> APIRouter:
    """在统一受保护路由下提供问答会话、提问和历史分页。

    服务端按身份独立装配，任何一页都不得复用其他请求的可见范围。
    """
    router = APIRouter(
        prefix="/api/v1/sessions",
        tags=["qa"],
        route_class=_RunRoute,
        responses=_RunRoute.error_responses(),
    )

    def service(request: Request, token: str) -> QuestionService:
        """复用请求级主体及关联号，要求问答端口已装配。

        不能只持有通用任务工厂就跳过会话授权。
        """
        instance = factory(token, request.state.http_trace)
        if not isinstance(instance, QuestionService):
            raise DomainError(ErrorCode.NODE_DISABLED, "当前服务未启用会话问答")
        return instance

    @router.get("")
    def sessions(
        request: Request,
        auth: Credential,
        agent_id: UUID,
        release_id: UUID,
        purpose: Annotated[str, Query(min_length=1, max_length=64)],
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> SessionPage:
        """从工作台选定的固定智能体入口重开本人会话。

        读取每个会话的消息时仍需独立核验当前来源。
        """
        current = service(request, auth.credentials)
        if not isinstance(current, SessionDirectory):
            raise DomainError(ErrorCode.NODE_DISABLED, "当前服务不支持会话列表")
        items, next_cursor = current.list_qa_sessions(
            agent_id, purpose, release_id, before=cursor, limit=limit
        )
        return SessionPage(
            items=tuple(
                SessionReceipt(
                    session_id=item.session_id,
                    agent_id=item.agent_id,
                    release_id=release_id,
                    purpose=purpose,
                    version=item.version,
                    expires_at=item.expires_at,
                )
                for item in items
            ),
            next_cursor=next_cursor,
        )

    @router.post("", status_code=201)
    def create_session(
        request: Request, auth: Credential, data: OpenQuestionSession, key: IdempotencyKey
    ) -> SessionReceipt:
        """在当前项目中创建绑定智能体发布的问答会话。

        重放必须提供同一幂等键和原始绝对过期时刻。
        """
        session = service(request, auth.credentials).open_qa_session(
            data.agent_id, data.purpose, data.release_id, data.expires_at, key
        )
        return SessionReceipt(
            session_id=session.session_id,
            agent_id=session.agent_id,
            release_id=data.release_id,
            purpose=data.purpose,
            version=session.version,
            expires_at=session.expires_at,
        )

    @router.post("/{session_id}/messages", status_code=202, response_model=RunReceipt)
    def ask_question(
        request: Request, auth: Credential, session_id: UUID, data: CreateTask, key: IdempotencyKey
    ) -> dict[str, Any]:
        """按会话固定范围提交已经登记的问题对象。

        标识与版本仅用于选择已有对象，不能取代实时授权。
        """
        return service(request, auth.credentials).submit_question(session_id, data, key)

    @router.get("/{session_id}/messages")
    def list_messages(
        request: Request,
        auth: Credential,
        session_id: UUID,
        agent_id: UUID,
        release_id: UUID,
        purpose: Annotated[str, Query(min_length=1, max_length=64)],
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> QuestionHistory:
        """按最近提问优先返回仍可访问的问答和逐条定位。

        相同时间以运行编号确定次序。后续页使用返回的排他游标。
        """
        return service(request, auth.credentials).messages(
            session_id, agent_id, purpose, release_id, before=cursor, limit=limit
        )

    return router
