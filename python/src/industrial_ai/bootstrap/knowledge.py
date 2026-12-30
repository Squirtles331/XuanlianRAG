"""将目录服务、存储与安全策略接入当前请求的可信上下文。

凭据经 M01 验证后才交给业务工厂。未配置工厂时禁止访问，
不会使用本地开发资料或随应用自动构造安全扫描回执。
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING
from uuid import UUID

from fastapi import FastAPI
from sqlalchemy import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.bootstrap.agents import AgentAccess
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.knowledge import knowledge_router
from industrial_ai.knowledge.chunking.contracts import ChunkOrigin, digest
from industrial_ai.knowledge.chunking.engine import ChunkInput
from industrial_ai.knowledge.chunking.planning import Strategy
from industrial_ai.knowledge.chunking.service import ChunkService
from industrial_ai.knowledge.cleaning.contracts import CleanIR
from industrial_ai.knowledge.cleaning.normalize import original_offsets
from industrial_ai.knowledge.cleaning.service import CleaningService, cleaned_event
from industrial_ai.knowledge.parser.service import (
    ParseInput,
    ParserService,
    parsed_event,
    recorded_versions,
)
from industrial_ai.platform.security.contracts import Action
from industrial_ai.platform.security.pg_access import PgAccess

if TYPE_CHECKING:
    from industrial_ai.knowledge.catalog.service import Catalog

type CatalogFactory = Callable[[Engine, PgAccess], "Catalog"]


def build_parser(engine: Engine, access: PgAccess, catalog: "Catalog") -> ParserService:
    """为受信工作进程和查询入口绑定同一目录、授权连接和审计主体。

    工作进程先取得有效的原主体权限，再把目录事件编号交给 consume。
    此处只传递经权威目录核验的原版，不从队列重建审批或身份。
    """

    @contextmanager
    def source(doc: UUID, version: UUID, operation: str) -> Iterator[tuple[Connection, ParseInput]]:
        """只允许在目录授权事务内建立快照和交付结果。

        查询或写入的异常交由目录回滚，同时记录脱敏的拒绝原因。
        """
        with catalog.processing_source(doc, version, operation, access) as (
            conn,
            original,
            meta,
            data,
        ):
            if meta.classification is None:
                raise DomainError(ErrorCode.SCAN_REQUIRED, "原件尚未分类")
            yield (
                conn,
                ParseInput(
                    tenant_id=original.tenant_id,
                    project_id=original.project_id,
                    space_id=original.space_id,
                    document_id=original.document_id,
                    version_id=original.version_id,
                    source_digest=original.digest,
                    source_ref=meta.source_ref,
                    classification=meta.classification.value,
                    actor_id=access.principal.principal_id,
                    trace_id=access.trace_id,
                    filename=meta.filename,
                    media_type=meta.media_type,
                    data=data,
                ),
            )

    return ParserService(
        source,
        catalog.ready_event,
        lambda version, code: access.reject(engine, "parse.extract", version, code),
    )


def _event_locator(
    engine: Engine,
    access: PgAccess,
    operation: str,
    lookup: Callable[[Connection, UUID, UUID, UUID, UUID], tuple[UUID, UUID]],
) -> Callable[[UUID], tuple[UUID, UUID]]:
    """为文档处理工作单元绑定可信的事件查询与拒绝审计。

    不信任队列传入的文档或用户信息。定位失败在事务退出后单独审计。
    """

    def resolve(event_id: UUID) -> tuple[UUID, UUID]:
        """从实际投递记录还原原版标识。

        当前项目必须仍可访问，读取正文和提交前再逐层复核。
        """
        try:
            with engine.begin() as conn:
                project = access.project_id
                if project is None:
                    raise DomainError(ErrorCode.ACL_DENIED, "缺少项目权限")
                access.authorize(conn, project, Action.READ, "1")
                return lookup(
                    conn,
                    event_id,
                    access.principal.tenant_id,
                    project,
                    access.principal.principal_id,
                )
        except DomainError as exc:
            code = exc.code
        except SQLAlchemyError:
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        access.reject(engine, operation, event_id, code)
        raise DomainError(code, "无法定位文档处理事件") from None

    return resolve


def build_cleaner(engine: Engine, access: PgAccess, catalog: "Catalog") -> CleaningService:
    """在同一主体下组合目录授权、解析来源与清洗入口。

    只从已核验的投递提取文档及原版标识。
    """
    parser = build_parser(engine, access, catalog)

    return CleaningService(
        parser.processing_source,
        _event_locator(engine, access, "clean.event", parsed_event),
        lambda version, code: access.reject(engine, "clean.transform", version, code),
    )


def chunk_input(ir: CleanIR, strategy: Strategy | None = None) -> ChunkInput:
    """将已校验的清洗修订转换成切片端口输入。

    重复页边仍保存在原修订中，不参与检索切片。只有被改写的字段需要
    字符边界映射，避免在未修改的正文上额外分配整份文档的偏移表。
    """
    origin = ChunkOrigin(
        tenant_id=ir.tenant_id,
        project_id=ir.project_id,
        space_id=ir.space_id,
        document_id=ir.document_id,
        version_id=ir.version_id,
        source_ref=ir.source_ref,
        parse_id=ir.parse_id,
        clean_id=ir.clean_id,
        clean_digest=digest(ir.model_dump_json()),
        rule_version=ir.rule_version,
        classification=ir.classification,
        format=ir.format,
        strategy=strategy or Strategy(),
    )
    offsets = {}
    for change in ir.changes:
        if change.original is not None:
            block = ir.blocks[change.order - 1]
            value = block.text if change.cell is None else block.cells[change.cell - 1].text
            offsets[change.order, change.cell] = original_offsets(change.original, value)
    return ChunkInput(origin, ir.body, offsets)


def build_chunker(
    engine: Engine, access: PgAccess, catalog: "Catalog", strategy: Strategy | None = None
) -> ChunkService:
    """将目录、解析及清洗授权链绑定到同一切片工作单元。

    工作进程与查询复用相同策略。请求方不能指定分级、正文、来源或审核结果。
    """
    cleaner = build_cleaner(engine, access, catalog)

    @contextmanager
    def source(
        doc: UUID, version: UUID, operation: str
    ) -> Iterator[tuple[Connection, ChunkInput, UUID, UUID]]:
        """在原件可读的授权事务内传递清洗修订和主体。

        提交前重新构造输入，避免复用准备时的权限快照。
        """
        with cleaner.processing_source(doc, version, operation) as (conn, ir, actor, trace):
            yield conn, chunk_input(ir, strategy), actor, trace

    return ChunkService(
        source,
        _event_locator(engine, access, "chunk.event", cleaned_event),
        lambda version, code: access.reject(engine, "chunk.build", version, code),
    )


def install_knowledge(
    app: FastAPI,
    engine: Engine,
    agent_access: AgentAccess | None,
    catalog_factory: CatalogFactory | None,
) -> None:
    """注册知识空间与文档路由，按请求创建目录服务。

    服务端提供验签器和工厂。接口仅接收本请求凭据，不接受指定主体或存储。
    """

    def _resolve(token: str, trace_id: UUID) -> tuple[PgAccess, "Catalog"]:
        """复核已验签上下文与服务端追踪号一致。

        凭据验证失败时不调用目录工厂，避免将前次请求的身份带入当前操作。
        """
        if agent_access is None:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "身份解析器尚未配置")
        access = agent_access(engine, token, trace_id)
        if not isinstance(access, PgAccess) or access.trace_id != trace_id:
            raise DomainError(ErrorCode.AUTH_INVALID, "请求身份上下文无效")
        if catalog_factory is None:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "资料目录尚未配置")
        return access, catalog_factory(engine, access)

    app.include_router(
        knowledge_router(
            lambda token, trace: _resolve(token, trace)[1],
            lambda token, trace: build_parser(engine, *_resolve(token, trace)),
            lambda token, trace: build_cleaner(engine, *_resolve(token, trace)),
            lambda token, trace: build_chunker(engine, *_resolve(token, trace)),
            lambda token, trace, versions: _resolve(token, trace)[1].progress(
                versions, recorded_versions
            ),
        )
    )
