"""知识空间、隔离上传与原版访问的受保护 HTTP 合同。

请求体采用有限长的 UTF-8 JSON。上传字节随命令以 Base64 编码，
下载只经过每次重新授权的原件代理，客户端不可指定存储位置。
"""

import logging
import re
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.http import Credential, IdempotencyKey, ProtectedRoute
from industrial_ai.knowledge.catalog.contracts import (
    AddVersion,
    BatchProgress,
    Binding,
    CreateSpace,
    DocumentVersion,
    KnowledgeSpace,
    ReindexCommand,
    ShareSpace,
    SpacePage,
    Upload,
    VersionCommand,
)
from industrial_ai.knowledge.chunking.contracts import ChunkPage, Level
from industrial_ai.knowledge.cleaning.contracts import FieldComparison, QualityReport, ReviewCommand
from industrial_ai.knowledge.parser.contracts import ParseQuality

if TYPE_CHECKING:
    from industrial_ai.knowledge.catalog.service import Catalog
    from industrial_ai.knowledge.chunking.service import ChunkService
    from industrial_ai.knowledge.cleaning.service import CleaningService
    from industrial_ai.knowledge.parser.service import ParserService


class _BoundedRequest(Request):
    """限制原始消息的字节数，保护 JSON 解析和命令校验阶段。

    通过同一份作用域传递请求追踪号。首次读取后复用已验证的字节，
    防止公共路由和 FastAPI 分别消费底层请求流。
    """

    def __init__(self, request: Request, limit: int) -> None:
        """绑定当前请求的接收通道及对应操作的上限。

        构造时不读取正文，保留公共路由先检查认证头的顺序。
        """
        super().__init__(request.scope, request.receive)
        self._limit = limit
        self._payload: bytes | None = None

    async def body(self) -> bytes:
        """预检声明长度并对流的实际字节数和声明值进行双重约束。

        对分块或没有长度的请求同样生效，超限即停止读取。
        """
        if self._payload is not None:
            return self._payload
        lengths = self.headers.getlist("content-length")
        transfers = self.headers.getlist("transfer-encoding")
        if (
            len(lengths) > 1
            or (lengths and not re.fullmatch(r"[0-9]{1,19}", lengths[0]))
            or (transfers and (lengths or [v.lower() for v in transfers] != ["chunked"]))
            or "content-encoding" in self.headers
        ):
            raise HTTPException(status_code=400)
        declared = int(lengths[0]) if lengths else None
        if declared is not None and declared > self._limit:
            raise DomainError(ErrorCode.DOC_LIMIT, "请求内容过大")

        # 先计算再拷贝，避免超限时产生第二份大对象。连续缓冲区还避免
        # 为大量极小的分块永久保留单独的对象、列表项和拼接开销。
        data = bytearray()
        async for chunk in self.stream():
            if len(chunk) + len(data) > self._limit:
                raise DomainError(ErrorCode.DOC_LIMIT, "请求内容过大")
            data.extend(chunk)
        if declared is not None and len(data) != declared:
            raise HTTPException(status_code=400)
        self._payload = bytes(data)
        return self._payload


class _KnowledgeRoute(ProtectedRoute):
    """沿用公共鉴权、幂等、脱敏和错误协议。

    仅原件上传与新增版本需要容纳 Base64 字节，其余操作收紧为元数据请求。
    """

    logger = logging.getLogger(__name__)
    label = "knowledge"

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """在公共路由读取请求前装配大小限制。

        路由声明的命令类型决定限额，不能由请求头或查询参数扩大。
        """
        dispatch = super().get_route_handler()
        model = self.body_field.field_info.annotation if self.body_field else None
        limit = 12 * 1024 * 1024 if model in (Upload, AddVersion) else 64 * 1024

        async def _bounded(request: Request) -> Response:
            """将有限长的请求交给原路由。

            大小和格式错误同样使用服务端追踪号及固定错误文案。
            """
            return await dispatch(_BoundedRequest(request, limit))

        return _bounded


def knowledge_router(
    factory: Callable[[str, UUID], "Catalog"],
    parser: Callable[[str, UUID], "ParserService"],
    cleaner: Callable[[str, UUID], "CleaningService"],
    chunker: Callable[[str, UUID], "ChunkService"],
    progress: Callable[[str, UUID, tuple[UUID, ...]], BatchProgress],
) -> APIRouter:
    """公开知识目录的同步操作。

    服务按请求创建。授权、幂等、版本控制、扫描和发布检查由目录服务执行。
    """
    router = APIRouter(
        prefix="/api/v1",
        tags=["knowledge"],
        route_class=_KnowledgeRoute,
        responses=_KnowledgeRoute.error_responses(),
    )

    @router.get("/knowledge-spaces")
    def list_spaces(
        request: Request,
        auth: Credential,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> SpacePage:
        """列出当前主体可见的资料空间。

        下一页使用服务端游标，每次查询重新核对权限。
        """
        return factory(auth.credentials, request.state.http_trace).list_spaces(cursor, limit)

    @router.post("/knowledge-spaces", status_code=201)
    def create_space(
        request: Request, auth: Credential, data: CreateSpace, key: IdempotencyKey
    ) -> KnowledgeSpace:
        """在当前授权范围创建资料空间。

        租户与所有者由服务端身份确定。
        """
        return factory(auth.credentials, request.state.http_trace).create(data, key)

    @router.post("/knowledge-spaces/{space_id}/bindings")
    def bind_space(
        request: Request, auth: Credential, space_id: UUID, data: ShareSpace, key: IdempotencyKey
    ) -> Binding:
        """维护空间的显式共享关系。

        共享范围仍受访问时的实时权限约束。
        """
        return factory(auth.credentials, request.state.http_trace).bind(space_id, data, key)

    @router.post("/documents/uploads", status_code=201)
    def upload(
        request: Request, auth: Credential, data: Upload, key: IdempotencyKey
    ) -> DocumentVersion:
        """将新文档原件上传至隔离区。

        JSON 请求体最大 12 MiB。登记版本后仍需安全扫描。
        """
        return factory(auth.credentials, request.state.http_trace).upload(data, key)

    @router.get("/documents/progress")
    def batch_progress(
        request: Request,
        auth: Credential,
        version_ids: Annotated[
            str,
            Query(
                min_length=36,
                max_length=739,
                description="用英文逗号分隔的 1 至 20 个不重复的标准 UUID",
            ),
        ],
    ) -> BatchProgress:
        """按原版列表汇总扫描和解析进度。

        仅允许一个查询参数，沿用受保护路由的重复参数拒绝规则。
        """
        try:
            versions = tuple(UUID(item) for item in version_ids.split(","))
        except ValueError:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "原版编号无效") from None
        if ",".join(map(str, versions)) != version_ids.lower():
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "原版编号格式不规范")
        return progress(auth.credentials, request.state.http_trace, versions)

    @router.post("/documents/{document_id}/versions", status_code=201)
    def add_version(
        request: Request, auth: Credential, document_id: UUID, data: AddVersion, key: IdempotencyKey
    ) -> DocumentVersion:
        """为指定文档登记新版本。

        JSON 请求体最大 12 MiB。旧版内容不因本次上传被覆盖。
        """
        return factory(auth.credentials, request.state.http_trace).add_version(
            document_id, data, key
        )

    @router.post("/documents/{document_id}/process")
    def process(
        request: Request,
        auth: Credential,
        document_id: UUID,
        data: VersionCommand,
        key: IdempotencyKey,
    ) -> DocumentVersion:
        """同步执行原件安全扫描和分类检查。

        此操作不创建索引，也不返回异步入库任务。
        """
        return factory(auth.credentials, request.state.http_trace).process(document_id, data, key)

    @router.post("/documents/{document_id}/publish")
    def publish(
        request: Request,
        auth: Credential,
        document_id: UUID,
        data: VersionCommand,
        key: IdempotencyKey,
    ) -> DocumentVersion:
        """发布已通过索引核验的版本。

        未完成索引、核验失败或权限不足时拒绝发布。
        """
        return factory(auth.credentials, request.state.http_trace).publish(document_id, data, key)

    @router.post("/documents/{document_id}/reindex")
    def reindex(
        request: Request,
        auth: Credential,
        document_id: UUID,
        data: ReindexCommand,
        key: IdempotencyKey,
    ) -> DocumentVersion:
        """首次启用或切换已经构建的索引代际。

        只接收目标编号和并发前置条件。服务端复核投影和真实审批，
        本请求不会触发模型调用，也不接受调用者提供签核结论。
        """
        return factory(auth.credentials, request.state.http_trace).reindex(document_id, data, key)

    @router.post("/documents/{document_id}/revoke")
    def revoke(
        request: Request,
        auth: Credential,
        document_id: UUID,
        data: VersionCommand,
        key: IdempotencyKey,
    ) -> DocumentVersion:
        """撤销指定版本的可见性。

        后续原件访问须依据权威状态重新判断。
        """
        return factory(auth.credentials, request.state.http_trace).revoke(document_id, data, key)

    @router.delete("/documents/{document_id}")
    def delete(
        request: Request,
        auth: Credential,
        document_id: UUID,
        data: VersionCommand,
        key: IdempotencyKey,
    ) -> DocumentVersion:
        """提交带版本约束的文档删除命令。

        客户端没有直接清理存储路径的权限。
        """
        return factory(auth.credentials, request.state.http_trace).delete(document_id, data, key)

    @router.get("/documents/{document_id}/quality")
    def quality(
        request: Request, auth: Credential, document_id: UUID, version_id: UUID
    ) -> ParseQuality:
        """检查指定原版的解析警告、结构计数和抽样位置。

        不解析新文档，不返回正文。未经扫描、原件已撤销或没有结果时明确拒绝。
        """
        return parser(auth.credentials, request.state.http_trace).quality(document_id, version_id)

    @router.get("/documents/{document_id}/chunks")
    def chunks(
        request: Request,
        auth: Credential,
        document_id: UUID,
        version_id: UUID,
        kind: Level = "child",
        chunk_set_id: UUID | None = None,
        chunk_id: UUID | None = None,
        parent_id: UUID | None = None,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ChunkPage:
        """分页预览指定版本的父片或子片及其出处。

        可通过 chunk_set_id 固定集合，再按 kind 和 chunk_id 定位单片，
        或用 parent_id 获取该父片下的子片。单片查询不得同时提供游标。
        宽表可能提前换页，是否还有后续记录以 next_cursor 为准。
        """
        return chunker(auth.credentials, request.state.http_trace).page(
            document_id,
            version_id,
            kind=kind,
            chunk_set_id=chunk_set_id,
            chunk_id=chunk_id,
            parent_id=parent_id,
            cursor=cursor,
            limit=limit,
        )

    @router.get("/documents/{document_id}/cleaning")
    def cleaning_quality(
        request: Request,
        auth: Credential,
        document_id: UUID,
        version_id: UUID,
        offset: Annotated[int, Query(ge=0, le=60000)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> QualityReport:
        """查看指定原版的清洗质量与警告页。

        查询不会启动清洗。修订不存在时明确返回无证据，禁止伪造零异常。
        """
        return cleaner(auth.credentials, request.state.http_trace).quality(
            document_id, version_id, offset, limit
        )

    @router.get("/documents/{document_id}/cleaning/changes/{index}")
    def cleaning_change(
        request: Request,
        auth: Credential,
        document_id: UUID,
        version_id: UUID,
        clean_id: UUID,
        index: int,
    ) -> FieldComparison:
        """按日志序号查看有权限复核的单字段对照。

        序号从一开始。要求对指定修订复核权限，响应禁止缓存。
        """
        return cleaner(auth.credentials, request.state.http_trace).compare(
            document_id, version_id, clean_id, index
        )

    @router.post("/documents/{document_id}/cleaning/review")
    def review_cleaning(
        request: Request,
        auth: Credential,
        document_id: UUID,
        data: ReviewCommand,
        key: IdempotencyKey,
    ) -> QualityReport:
        """记录指定修订的人工已阅或要求更正决定。

        处置不产生发布审批或正式签核，不能消除原始警告。
        """
        return cleaner(auth.credentials, request.state.http_trace).review(document_id, data, key)

    @router.get("/documents/{document_id}/versions/{version_id}")
    def describe(
        request: Request, auth: Credential, document_id: UUID, version_id: UUID
    ) -> DocumentVersion:
        """查看指定版本的元数据和处理状态。

        请求必须同时绑定文档及版本。
        """
        return factory(auth.credentials, request.state.http_trace).describe(document_id, version_id)

    @router.get(
        "/documents/{document_id}/versions/{version_id}/content",
        response_class=Response,
        responses={
            200: {
                "content": {
                    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
                }
            }
        },
    )
    def download(
        request: Request, auth: Credential, document_id: UUID, version_id: UUID
    ) -> Response:
        """经实时授权代理下载指定版本原件。

        服务端直接返回已核验的字节，不签发可重复使用的存储地址。
        """
        data = factory(auth.credentials, request.state.http_trace).read(document_id, version_id)
        # 固定附件名和媒体类型，避免不可信文件名进入响应头。
        # 要求客户端禁止 MIME 嗅探，阻止以同源页面方式打开文档。
        return Response(
            content=data,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": 'attachment; filename="document.bin"',
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "sandbox",
            },
        )

    return router
