"""M21 工业资产与固定包的 HTTP 合同。

主体、签核与专业定义均由受信工厂重新核对，不接受外部身份和执行策略。
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from industrial_ai.industry.assets.contracts import (
    AppendAsset,
    Asset,
    AssetBundle,
    AssetRevision,
    BindBundle,
    BundleSpec,
    Manifest,
    RegisterAsset,
    ReleaseAsset,
)
from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute

if TYPE_CHECKING:
    from industrial_ai.industry.assets.service import AssetCatalog


def asset_router(factory: Callable[[str, UUID], "AssetCatalog"]) -> APIRouter:
    """注册受保护的资产和资产包资源。

    校验只返回审批模板，不会代为发布。
    """
    router = APIRouter(
        prefix="/api/v1",
        tags=["assets"],
        route_class=ProtectedRoute,
        responses=ProtectedRoute.error_responses(),
    )

    @router.get("/industrial-assets")
    def assets(
        request: Request,
        auth: Credential,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> list[Asset | AssetBundle]:
        """列出按当前主体可见的定义。

        以最后一项编号作为下页游标。
        """
        return factory(auth.credentials, request.state.http_trace).page(
            bundles=False, cursor=cursor, limit=limit
        )

    @router.post("/industrial-assets", status_code=201)
    def create(
        request: Request, auth: Credential, data: RegisterAsset, key: IdempotencyKey
    ) -> Asset:
        """登记有界作用域内的定义。

        动作不会创建资源授权。
        """
        return factory(auth.credentials, request.state.http_trace).create(data, key)

    @router.post("/industrial-assets/{asset_id}/revisions", status_code=201)
    def append(
        request: Request, auth: Credential, asset_id: UUID, data: AppendAsset, key: IdempotencyKey
    ) -> AssetRevision:
        """添加带来源和有效期的新修订。

        旧运行继续固定原版，撤权独立生效。
        """
        return factory(auth.credentials, request.state.http_trace).append(asset_id, data, key)

    @router.post("/industrial-assets/{asset_id}/validate")
    def validate(request: Request, auth: Credential, asset_id: UUID, revision_id: UUID) -> Manifest:
        """验证具体修订的专业依据和固定依赖。

        通过后仍需 M04 审批。
        """
        return factory(auth.credentials, request.state.http_trace).validate(asset_id, revision_id)

    @router.post("/industrial-assets/{asset_id}/releases")
    def publish(
        request: Request, auth: Credential, asset_id: UUID, data: ReleaseAsset, key: IdempotencyKey
    ) -> AssetRevision:
        """登记已发布版本。

        真实业务签核和清单需同时有效。
        """
        return factory(auth.credentials, request.state.http_trace).publish(asset_id, data, key)

    @router.get("/asset-bundles")
    def bundles(
        request: Request,
        auth: Credential,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> list[Asset | AssetBundle]:
        """读取可访问的资产包。

        同一包任一依赖的权限失效会阻断整包读取。
        """
        return factory(auth.credentials, request.state.http_trace).page(
            bundles=True, cursor=cursor, limit=limit
        )

    @router.post("/asset-bundles/validate")
    def template(
        request: Request, auth: Credential, data: BundleSpec, key: IdempotencyKey
    ) -> Manifest:
        """按固定列表核对所有成员。

        每次重新检查权限，无持久副作用。
        """
        return factory(auth.credentials, request.state.http_trace).validate_bundle(data)

    @router.post("/asset-bundles", status_code=201)
    def bind(
        request: Request, auth: Credential, data: BindBundle, key: IdempotencyKey
    ) -> AssetBundle:
        """登记已审批的资产包。

        不自动升级任何消费方。
        """
        return factory(auth.credentials, request.state.http_trace).bind_bundle(data, key)

    return router
