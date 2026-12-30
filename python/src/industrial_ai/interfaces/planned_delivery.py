"""显式装配智能工厂规划与草稿的跨模块提交接口。

基础成果查询不依赖规划模块。未准备规划及快照服务时不安装该路由。
"""

from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Request

from industrial_ai.engines.artifact.planning import DraftDelivery, PlannedDelivery
from industrial_ai.industry.assets.planning import WritingRequest
from industrial_ai.interfaces.delivery import _command
from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute


def planned_delivery_router(factory: Callable[[str, UUID], PlannedDelivery]) -> APIRouter:
    """仅在已具备受信规划和快照端口时开放初稿联办。

    入口只接受固定业务引用，禁止提交正文、签核和正式发布选项。
    """
    router = APIRouter(
        prefix="/api/v1", route_class=ProtectedRoute, responses=ProtectedRoute.error_responses()
    )

    @router.post("/materials/from-plan", status_code=201)
    def prepare(
        request: Request, auth: Credential, key: IdempotencyKey, data: WritingRequest
    ) -> DraftDelivery:
        """按受审版本生成初稿并返回审核问题和可下载的草稿标识。

        中途失败时用同一请求和幂等键重试。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        return svc.produce(data, _command(svc.delivery, "from-plan", key))

    return router
