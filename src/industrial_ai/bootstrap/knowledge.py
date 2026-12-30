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
from industrial_ai.knowledge.cleaning.service import CleaningService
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


def build_cleaner(engine: Engine, access: PgAccess, catalog: "Catalog") -> CleaningService:
    """在同一主体下组合目录授权、解析来源与清洗入口。

    不信任队列传入的文档或用户信息。定位失败在事务退出后单独审计。
    """
    parser = build_parser(engine, access, catalog)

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
                return parsed_event(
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
        access.reject(engine, "clean.event", event_id, code)
        raise DomainError(code, "无法定位清洗事件") from None

    return CleaningService(
        parser.processing_source,
        resolve,
        lambda version, code: access.reject(engine, "clean.transform", version, code),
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
            lambda token, trace, versions: _resolve(token, trace)[1].progress(
                versions, recorded_versions
            ),
        )
    )
