"""M18 的个人记忆与待审候选入口。

仅交付受权内容引用。请求不接收主体或客户原文，不对外开放直接提取和自动确认。
"""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import ValidationError

from industrial_ai.capabilities.memory.contracts import (
    Correction,
    Decision,
    MemoryCandidate,
    MemoryKind,
    MemoryReceipt,
    MemoryRecord,
    MemoryScope,
    Page,
    Purpose,
)
from industrial_ai.capabilities.memory.service import MemoryService
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute


def _scope(agent: UUID, purpose: str, kind: MemoryKind, session: UUID | None) -> MemoryScope:
    """构建与请求一致的单一范围。

    不自动把缺少会话标识的短期记忆扩大到整个项目。
    """
    try:
        return MemoryScope(agent_id=agent, purpose=purpose, kind=kind, session_id=session)
    except ValidationError:
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "无效记忆范围") from None


def memory_router(factory: Callable[[str, UUID], MemoryService]) -> APIRouter:
    """通过受保护的路由和请求级工厂装配记忆入口。

    工厂负责验证凭据、身份、项目和策略。禁止在不同主体间缓存服务实例。
    """
    router = APIRouter(
        prefix="/api/v1",
        tags=["memory"],
        route_class=ProtectedRoute,
        responses=ProtectedRoute.error_responses(),
    )

    @router.get("/memories")
    def records(
        request: Request,
        auth: Credential,
        agent_id: UUID,
        purpose: Purpose,
        kind: MemoryKind,
        session_id: UUID | None = None,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> Page[MemoryRecord]:
        """分页读取可见的生效记忆。

        失效和停用项不参与查询。
        """
        service = factory(auth.credentials, request.state.http_trace)
        return service.records(_scope(agent_id, purpose, kind, session_id), cursor, limit)

    @router.get("/memory-candidates")
    def candidates(
        request: Request,
        auth: Credential,
        agent_id: UUID,
        purpose: Purpose,
        kind: MemoryKind,
        session_id: UUID | None = None,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> Page[MemoryCandidate]:
        """分页查看候选和冲突标识。

        读取候选不会将其升级为确认记忆。
        """
        service = factory(auth.credentials, request.state.http_trace)
        return service.candidates(_scope(agent_id, purpose, kind, session_id), cursor, limit)

    @router.post("/memory-candidates/{candidate_id}/decisions")
    def decide(
        request: Request, auth: Credential, key: IdempotencyKey, candidate_id: UUID, data: Decision
    ) -> MemoryReceipt:
        """确认、合并、拒绝或撤回指定候选。

        请求应包含审查时看到的主记录版本。
        """
        service = factory(auth.credentials, request.state.http_trace)
        return service.decide(candidate_id, data, key)

    @router.patch("/memories/{memory_id}")
    def change(
        request: Request, auth: Credential, key: IdempotencyKey, memory_id: UUID, data: Correction
    ) -> MemoryReceipt:
        """更正内容引用或停用当前记忆。

        使用版本条件避免跨页编辑覆盖他人更新。
        """
        service = factory(auth.credentials, request.state.http_trace)
        return service.change(memory_id, data, key)

    @router.delete("/memories/{memory_id}")
    def delete(
        request: Request,
        auth: Credential,
        key: IdempotencyKey,
        memory_id: UUID,
        expected_revision: Annotated[int, Query(ge=1, le=9223372036854775807)],
    ) -> MemoryReceipt:
        """按条件追加删除墓碑。

        DELETE 没有请求体，单独检查重复的幂等键请求头。
        """
        if len(request.headers.getlist("idempotency-key")) != 1:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "幂等键重复")
        service = factory(auth.credentials, request.state.http_trace)
        return service.delete(memory_id, expected_revision, key)

    return router
