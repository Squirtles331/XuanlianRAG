"""材料、审核及成果的显式装配入口。

每次请求从可信工厂重新获取认证上下文。前置未恢复时不在应用中注册。
"""

from collections.abc import Callable
from uuid import UUID, uuid5

from fastapi import APIRouter, Request, Response
from pydantic import Field

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.delivery import (
    ArtifactManifest,
    ArtifactRequest,
    Delivery,
    Publication,
)
from industrial_ai.engines.review.gate import ReviewReport
from industrial_ai.engines.writing.editing import CandidatePatch, MaterialEditor
from industrial_ai.engines.writing.material import MaterialIR, Reference, Value
from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute


class Version(Value):
    """写操作绑定客户端最后读到的材料修订。

    旧版本不能静默应用到后来修订。
    """

    revision: int = Field(gt=0, strict=True)


class SignOff(Version):
    """只接收待核验的审批引用。

    复核人由签名核验服务读取。
    """

    material_id: UUID
    proof: Reference


class ApplyCandidate(Value):
    """显式绑定被人工确认的补丁预览。

    候选内容需在受控存储预先保存。
    """

    base: Reference
    candidate: Reference
    patch: CandidatePatch
    confirmed_preview: str = Field(pattern=r"^[0-9a-f]{64}$")


def _command(svc: Delivery, operation: str, key: str) -> UUID:
    """幂等键作用域包含身份、项目和操作。

    不从客户端读取主体或租户字段。
    """
    return uuid5(
        svc.store.project, f"{svc.access.principal.tenant_id}/{svc.store.actor}/{operation}/{key}"
    )


def _current(svc: Delivery, material_id: UUID, expected: int) -> MaterialIR:
    """按当前来源重新授权，并验证修订一致。

    登记与发布端仍须在自己的事务内重新检查。
    """
    doc = svc.store.current(material_id)
    if doc.revision != expected:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "材料已更新")
    return doc


def delivery_router(factory: Callable[[str, UUID], Delivery]) -> APIRouter:
    """提供受保护的材料和成果资源组。

    业务异常统一返回脱敏错误，下载不公开存储路径。
    """
    router = APIRouter(
        prefix="/api/v1", route_class=ProtectedRoute, responses=ProtectedRoute.error_responses()
    )

    @router.post("/materials", status_code=201)
    def create(request: Request, auth: Credential, key: IdempotencyKey, data: Reference) -> Version:
        """仅登记已存入候选区的初始版本。

        实际材料和来源从受控读取端取得。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        return Version(revision=svc.store.create(data, _command(svc, "create", key)))

    @router.get("/materials/{material_id}")
    def read(material_id: UUID, request: Request, auth: Credential) -> MaterialIR:
        """读取最新材料，所有引用在响应前检查。

        来源失效时不返回部分正文。
        """
        return factory(auth.credentials, request.state.http_trace).store.current(material_id)

    @router.patch("/materials/{material_id}/chapters/{chapter}")
    def edit(
        material_id: UUID,
        chapter: str,
        data: ApplyCandidate,
        request: Request,
        auth: Credential,
        key: IdempotencyKey,
    ) -> Version:
        """按已确认预览应用一个候选章节。

        路径与底稿不一致时禁止跨材料保存。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        if not isinstance(svc.store, MaterialEditor):
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "编辑端口未装配")
        if data.patch.replacement.key != chapter:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "章节不匹配")
        return Version(
            revision=svc.store.apply(
                data.base,
                data.candidate,
                data.patch,
                data.confirmed_preview,
                _command(svc, "edit", key),
                material_id=material_id,
            )
        )

    @router.post("/materials/{material_id}/reviews", status_code=201)
    def review(
        material_id: UUID, data: Version, request: Request, auth: Credential, key: IdempotencyKey
    ) -> ReviewReport:
        """记录当前版本及所有阻断问题。

        仅使用后端已核实的评估结果。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        return svc.gate.record(
            _current(svc, material_id, data.revision), _command(svc, "review", key)
        )

    @router.post("/reviews/{report_id}/decisions")
    def decide(
        report_id: UUID, data: SignOff, request: Request, auth: Credential, key: IdempotencyKey
    ) -> dict[str, str]:
        """独立审核人亲自登记经外部验证的决定。

        报告号唯一约束禁止多次覆盖审批结论。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        record = svc.gate.decide(
            _current(svc, data.material_id, data.revision),
            report_id,
            data.proof,
            command=_command(svc, "decide", key),
        )
        return {"action": record.action, "digest": record.digest()}

    @router.post("/materials/{material_id}/artifacts", status_code=201)
    def draft(
        material_id: UUID,
        data: ArtifactRequest,
        request: Request,
        auth: Credential,
        key: IdempotencyKey,
    ) -> ArtifactManifest:
        """只生成草稿标记文件。

        通过请求体设置正式模式将校验失败。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        return svc.draft(material_id, data, _command(svc, "draft", key))

    @router.get("/artifacts/{artifact_id}")
    def inspect(artifact_id: UUID, request: Request, auth: Credential) -> ArtifactManifest:
        """只返回当前可读的成果元信息。

        内部凭据不参与响应。
        """
        return factory(auth.credentials, request.state.http_trace).inspect(artifact_id)

    @router.get("/artifacts/{artifact_id}/download", response_class=Response)
    def download(artifact_id: UUID, request: Request, auth: Credential) -> Response:
        """代理下载，使用服务器指定的文件名。

        响应禁止类型嗅探和缓存。
        """
        view, data = factory(auth.credentials, request.state.http_trace).download(artifact_id)
        return Response(
            content=data,
            media_type=view.mime,
            headers={
                "Content-Disposition": f'attachment; filename="{view.id}.{view.format}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.post("/artifacts/{artifact_id}/publish", status_code=201)
    def publish(
        artifact_id: UUID,
        data: Publication,
        request: Request,
        auth: Credential,
        key: IdempotencyKey,
    ) -> ArtifactManifest:
        """发起带签核证明的独立授权发布。

        正式成果使用新的文件标识。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        return svc.publish(artifact_id, data, _command(svc, "publish", key))

    @router.post("/artifacts/{artifact_id}/revoke", status_code=204)
    def revoke(
        artifact_id: UUID, data: Version, request: Request, auth: Credential, key: IdempotencyKey
    ) -> Response:
        """撤销指定材料版本的正式件。

        只按不可变文件号撤销，不要求旧签核继续有效。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        svc.revoke(artifact_id, _command(svc, "revoke", key), expected=data.revision)
        return Response(status_code=204)

    return router
