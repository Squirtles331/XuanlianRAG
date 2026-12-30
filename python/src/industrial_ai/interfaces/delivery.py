"""材料、审核及成果的显式装配入口。

每次请求从可信工厂重新获取认证上下文。前置未恢复时不在应用中注册。
"""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID, uuid5

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.delivery import (
    ArtifactManifest,
    ArtifactPage,
    ArtifactRequest,
    Delivery,
    Publication,
)
from industrial_ai.engines.artifact.planning import DraftDelivery, PlannedDelivery
from industrial_ai.engines.review.gate import ReviewReport
from industrial_ai.engines.writing.editing import CandidatePatch, MaterialEditor
from industrial_ai.engines.writing.material import MaterialIR, Reference, RevisionComparison, Value
from industrial_ai.engines.writing.store import RevisionSummary
from industrial_ai.industry.assets.planning import WritingRequest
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


class PreviewCandidate(Value):
    """选择已保存的底稿、候选和对应补丁。

    候选内容需在受控存储预先保存。
    """

    base: Reference
    candidate: Reference
    patch: CandidatePatch


class ApplyCandidate(PreviewCandidate):
    """确认此前显示的确切预览。

    任何段落、来源或锁的修改均需重新预览和确认。
    """

    confirmed_preview: str = Field(pattern=r"^[0-9a-f]{64}$")


class ChapterPreview(Value):
    """供人工检查的章节变更。

    摘要仅供提交时核对，不签发任何操作权限。
    """

    base_revision: int
    target_revision: int
    preview_hash: str
    diff: str = Field(repr=False)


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

    @router.get("/materials/{material_id}/revisions")
    def history(
        material_id: UUID,
        request: Request,
        auth: Credential,
        before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
        limit: Annotated[int, Query(ge=1, le=20)] = 10,
    ) -> tuple[RevisionSummary, ...]:
        """按修订号倒序查看版本摘要及改动章节。

        下一页使用最后一项的修订号作为 before。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        return svc.store.history(material_id, before=before, limit=limit)

    @router.get("/materials/{material_id}/revisions/{revision}")
    def revision(
        material_id: UUID, revision: int, request: Request, auth: Credential
    ) -> MaterialIR:
        """读取仍有权限的历史正文。

        回看不恢复旧审核签名，也不修改当前修订。
        """
        return factory(auth.credentials, request.state.http_trace).store.revision(
            material_id, revision
        )

    @router.get("/materials/{material_id}/compare")
    def compare(
        material_id: UUID,
        request: Request,
        auth: Credential,
        base_revision: Annotated[int, Query(ge=1, le=2**63 - 1)],
        target_revision: Annotated[int, Query(ge=1, le=2**63 - 1)],
    ) -> RevisionComparison:
        """比较两次保存中变化的章节及段落锁。

        每次都检查新旧正文权限，拒绝跨材料比较。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        return svc.store.compare(material_id, base_revision, target_revision)

    @router.post("/materials/{material_id}/chapters/{chapter}/preview")
    def preview_chapter(
        material_id: UUID,
        chapter: str,
        data: PreviewCandidate,
        request: Request,
        auth: Credential,
        key: IdempotencyKey,
    ) -> ChapterPreview:
        """先校验候选并预览差异，不更新材料版本。

        仅当用户选择应用，才将预览摘要作为 confirmed_preview 提交给修改接口。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        if not isinstance(svc.store, MaterialEditor):
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "编辑端口未装配")
        if data.patch.replacement.key != chapter:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "章节不匹配")
        view = svc.store.prepare(material_id, data.base, data.candidate, data.patch)
        return ChapterPreview(
            base_revision=data.patch.base_revision,
            target_revision=view.result.revision,
            preview_hash=view.digest(),
            diff=view.diff,
        )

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

    @router.get("/materials/{material_id}/reviews/latest")
    def latest_review(material_id: UUID, request: Request, auth: Credential) -> ReviewReport | None:
        """回看当前修订最近的审核结果。

        尚未审核返回空值，不回退到上个版本的结论。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        return svc.gate.read_report(svc.store.current, material_id=material_id)

    @router.get("/reviews/{report_id}")
    def read_review(report_id: UUID, request: Request, auth: Credential) -> ReviewReport:
        """按报告号复核并读取已登记报告。

        不接受客户端上传审核发现或签核人。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        report = svc.gate.read_report(svc.store.current, report_id=report_id)
        if report is None:
            raise DomainError(ErrorCode.ACL_DENIED, "审核报告不可见")
        return report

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

    @router.get("/materials/{material_id}/artifacts")
    def list_artifacts(
        material_id: UUID,
        request: Request,
        auth: Credential,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=50)] = 20,
    ) -> ArtifactPage:
        """列出当前材料版本仍可下载的成果登记。

        下载时仍需重新授权并核对文件完整性。
        """
        svc = factory(auth.credentials, request.state.http_trace)
        return svc.list_artifacts(material_id, cursor=cursor, limit=limit)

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
