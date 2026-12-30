"""为原件目录和受信工作进程装配索引服务。

外部画像、模型票据、安全域授权及审批服务由部署方提供。没有默认放行配置，
模块导入时不连接向量服务、创建集合、查询密钥或启动任何后台任务。
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from uuid import UUID

from sqlalchemy import Connection, Engine

from industrial_ai.bootstrap.index_embeddings import GatewayEmbeddings
from industrial_ai.bootstrap.knowledge import _event_locator, build_chunker
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.blobs import BlobStore
from industrial_ai.knowledge.catalog.contracts import GenerationRef, Original
from industrial_ai.knowledge.catalog.service import Catalog, Scanner
from industrial_ai.knowledge.catalog.spaces import AgentVersion, ShareCheck
from industrial_ai.knowledge.chunking.planning import Strategy
from industrial_ai.knowledge.chunking.service import chunked_event
from industrial_ai.knowledge.indexing.contracts import DocumentScope, IndexSource, SourceChunk
from industrial_ai.knowledge.indexing.publication import Approval, Publication
from industrial_ai.knowledge.indexing.qdrant import QdrantProjection
from industrial_ai.knowledge.indexing.service import IndexService, Policy
from industrial_ai.platform.security.contracts import DataLevel
from industrial_ai.platform.security.pg_access import PgAccess


def build_indexed_catalog(
    engine: Engine,
    access: PgAccess,
    blobs: BlobStore,
    *,
    retention: timedelta,
    target: QdrantProjection,
    policy: Policy,
    approve: Approval,
    scanner: Scanner | None = None,
    share_check: ShareCheck | None = None,
    agent_version: AgentVersion | None = None,
) -> Catalog:
    """为当前主体绑定目录读活检和受权代际切换。

    这两个端口共享目录自己的连接。只允许在同一审批、绑定和文档事务内
    产生经核验的证明，调用方不能传入审批标识或自行声明发布状态。
    """
    publication = Publication(
        actor=access.principal.principal_id,
        trace=access.trace_id,
        approve=approve,
        policy=policy,
        target=target,
    )

    def scope(original: Original, level: DataLevel) -> DocumentScope:
        """将目录授权原版转换成索引范围。

        不允许隐含其他项目、未分类对象或禁止处理的资料。
        """
        if (
            original.tenant_id != access.principal.tenant_id
            or original.project_id != access.project_id
            or level == DataLevel.D4_PROHIBITED
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "无权使用此索引范围")
        return DocumentScope.model_validate(
            dict(
                tenant_id=original.tenant_id,
                project_id=original.project_id,
                knowledge_space_id=original.space_id,
                document_id=original.document_id,
                version_id=original.version_id,
                classification=level.value,
            )
        )

    def proof(original: Original, level: DataLevel, receipt: tuple[UUID, UUID]) -> GenerationRef:
        """仅转换受信发布服务返回的已核验证明。

        缺失或失效的审批在发布服务内已被拒绝，目录仍会独立核对原版与编号。
        """
        generation_id, approval_id = receipt
        return GenerationRef(
            original=original,
            classification=level,
            generation_id=generation_id,
            approval_id=approval_id,
            built=True,
            verified=True,
            approved=True,
        )

    def verify(conn: Connection, original: Original, level: DataLevel) -> GenerationRef:
        """在每次访问已发布原件前复核生效绑定及其原签核。

        不隐式选择刚刚核验成功的候选。
        """
        return proof(original, level, publication.active(conn, scope(original, level)))

    def activate(
        conn: Connection,
        original: Original,
        level: DataLevel,
        generation_id: UUID,
        prior: UUID | None,
    ) -> GenerationRef:
        """在持有文档锁和审批权限的目录事务中激活指定候选。

        目录仍须提交代际引用及版本变更，否则主库延迟约束将拒绝发布。
        """
        return proof(
            original,
            level,
            publication.activate(conn, scope(original, level), generation_id, prior),
        )

    return Catalog(
        engine,
        access,
        blobs,
        retention=retention,
        scanner=scanner,
        verify_generation=verify,
        activate_generation=activate,
        share_check=share_check,
        agent_version=agent_version,
    )


def build_indexer(
    engine: Engine,
    access: PgAccess,
    catalog: Catalog,
    *,
    embeddings: GatewayEmbeddings,
    target: QdrantProjection,
    policy: Policy,
    strategy: Strategy | None = None,
) -> IndexService:
    """绑定切片生产端口、单画像模型网关及指定的向量目标。

    工作进程根据权威票据恢复身份；HTTP 端不接收原文、向量或模型配置。
    """
    chunker = build_chunker(engine, access, catalog, strategy)

    @contextmanager
    def source(
        doc: UUID, version: UUID, chunk_set: UUID, operation: str
    ) -> Iterator[tuple[Connection, IndexSource, UUID, UUID]]:
        """读取整份已核验的父子集合，仅把子片原字面交给索引服务。

        保留真实父片编号和在集合内的顺序，禁止按文本摘要合并证据位置。
        """
        with chunker.processing_source(doc, version, chunk_set, operation) as (
            conn,
            data,
            actor,
            trace,
        ):
            snapshot = IndexSource(
                tenant_id=data.tenant_id,
                project_id=data.project_id,
                knowledge_space_id=data.space_id,
                document_id=data.document_id,
                version_id=data.version_id,
                chunk_set_id=data.chunk_set_id,
                classification=data.classification,
                chunks=tuple(
                    SourceChunk(
                        chunk_id=c.chunk_id,
                        parent_id=c.parent_id,
                        ordinal=c.ordinal,
                        text=c.text,
                        content_hash=c.content_hash,
                    )
                    for c in data.children
                ),
            )
            yield conn, snapshot, actor, trace

    return IndexService(
        source=source,
        scope=chunker.processing_scope,
        resolve=_event_locator(engine, access, "index.event", chunked_event),
        space=embeddings.space,
        embed=embeddings.embed,
        batch_limit=embeddings.batch_limit,
        input_limit=embeddings.input_limit,
        target=target,
        policy=policy,
        reject=lambda version, code: access.reject(engine, "index.embed", version, code),
    )
