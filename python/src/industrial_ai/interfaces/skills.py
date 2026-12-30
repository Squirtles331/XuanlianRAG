"""技能登记、修订与发布关联的受保护 HTTP 接口。

业务请求不承载主体、项目或签核证明。仅信任请求工厂注入的受权服务，
所有编辑与状态命令均使用客户端提供的幂等键。
"""

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from industrial_ai.capabilities.skills.contracts import (
    AppendSkill,
    CreateSkill,
    RevisionReceipt,
    SkillPage,
    SkillRelease,
    SkillRevision,
    SkillSummary,
    SkillTemplate,
)
from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute

if TYPE_CHECKING:
    from industrial_ai.capabilities.skills.service import SkillRegistry


class _SkillRoute(ProtectedRoute):
    """沿用统一鉴权、错误脱敏与关联号约定。

    日志仅携带受控操作名称和错误分类。
    """

    logger = logging.getLogger(__name__)
    label = "skill"


def skill_router(factory: Callable[[str, UUID], "SkillRegistry"]) -> APIRouter:
    """由组合根在具备项目、发布和授权端口后注册。

    路由层不提供脚本上传、执行器装载或跳过 M09 的调用入口。
    """
    router = APIRouter(
        prefix="/api/v1/skills",
        tags=["skills"],
        route_class=_SkillRoute,
        responses=_SkillRoute.error_responses(),
    )

    @router.get("")
    def page(
        request: Request,
        auth: Credential,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> SkillPage:
        """查询本次请求可见的私有及项目技能。

        使用服务端返回的排他游标继续读取。
        """
        return factory(auth.credentials, request.state.http_trace).page(cursor, limit)

    @router.post("", status_code=201)
    def create(
        request: Request, auth: Credential, data: CreateSkill, key: IdempotencyKey
    ) -> SkillSummary:
        """登记技能定义。

        登记成功不自动授权其他成员，也不产生可调用版本。
        """
        return factory(auth.credentials, request.state.http_trace).create(data, key)

    @router.post("/{skill_id}/revisions", status_code=201)
    def append(
        request: Request, auth: Credential, skill_id: UUID, data: AppendSkill, key: IdempotencyKey
    ) -> RevisionReceipt:
        """按预期管理版本追加技能修订。

        旧版及已固定的依赖不随新草稿变化。
        """
        return factory(auth.credentials, request.state.http_trace).append(skill_id, data, key)

    @router.get("/{skill_id}/revisions/{revision_id}")
    def read(
        request: Request, auth: Credential, skill_id: UUID, revision_id: UUID
    ) -> SkillRevision:
        """按当前授权回读修订。

        内容可能含内部方法和样例，不能写入日志。
        """
        return factory(auth.credentials, request.state.http_trace).read(skill_id, revision_id)

    @router.post("/{skill_id}/validate")
    def validate(
        request: Request, auth: Credential, skill_id: UUID, revision_id: UUID
    ) -> SkillTemplate:
        """校验指定修订并返回联合发布模板。

        修订编号由查询参数指定。只读校验不修改审批或运行状态。
        """
        return factory(auth.credentials, request.state.http_trace).validate(skill_id, revision_id)

    @router.post("/{skill_id}/releases")
    def release(
        request: Request, auth: Credential, skill_id: UUID, data: SkillRelease, key: IdempotencyKey
    ) -> RevisionReceipt:
        """关联已经独立审批和激活的技能版本。

        清单与指定修订必须精确一致。
        """
        return factory(auth.credentials, request.state.http_trace).bind(
            skill_id, data, key, "release"
        )

    @router.post("/{skill_id}/rollback")
    def rollback(
        request: Request, auth: Credential, skill_id: UUID, data: SkillRelease, key: IdempotencyKey
    ) -> RevisionReceipt:
        """恢复已由 M04 重新激活的旧版本。

        只接受曾经绑定过的清单。
        """
        return factory(auth.credentials, request.state.http_trace).bind(
            skill_id, data, key, "rollback"
        )

    @router.post("/{skill_id}/disable")
    def disable(
        request: Request, auth: Credential, skill_id: UUID, data: SkillRelease, key: IdempotencyKey
    ) -> RevisionReceipt:
        """阻止指定技能版被新的及在途的调用继续使用。

        停用不改写原定义和历史审批。
        """
        return factory(auth.credentials, request.state.http_trace).bind(
            skill_id, data, key, "disable"
        )

    return router
