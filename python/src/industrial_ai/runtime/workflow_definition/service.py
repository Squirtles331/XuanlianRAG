"""按租户项目和可见权限持久化工作流定义、修订与合同快照。

只有 M09 可改变运行状态。此处不执行节点、不激活发布，也不缓存权限结论。
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import Connection, Engine, RowMapping, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog, NodeTypeSpec
from industrial_ai.runtime.workflow_definition.contracts import (
    CreateWorkflow,
    NewRevision,
    OpenWorkflow,
    RevisionPage,
    RevisionRef,
    RevisionSummary,
    StoredRevision,
    WorkflowInfo,
    WorkflowPage,
    WorkflowRevision,
    canonical,
    digest,
)

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


def _project(row: RowMapping) -> WorkflowInfo:
    """只返回允许展示的定义摘要。

    不额外查询草稿正文、权限、持有人或运行信息。
    """
    return WorkflowInfo(
        workflow_id=row["id"],
        workflow_key=row["workflow_key"],
        name=row["name"],
        row_version=row["row_version"],
    )


class WorkflowRegistry:
    """请求级定义服务，只在可信项目范围内查询和追加。

    操作通过同一事务读取定义、权限以及精确版本，拒绝跨连接使用请求凭据。
    """

    def __init__(self, engine: Engine, access: "PgAccess", catalog: NodeCatalog) -> None:
        """固定租户、操作者、项目和当前节点目录。

        项目标识不从请求正文和图配置中提取。
        """
        if access.project_id is None:
            raise DomainError(ErrorCode.ACL_DENIED, "缺少工作流项目")
        self._project = access.project_id
        self._db = engine
        self._access = access
        self.catalog = catalog
        self._params = {
            "tenant": access.principal.tenant_id,
            "project": self._project,
            "actor": access.principal.principal_id,
            "trace": access.trace_id,
        }

    @contextmanager
    def transaction(self, operation: str, resource: UUID, action: Action) -> Iterator[Connection]:
        """授权操作、业务变更和通过审计同事务提交。

        拒绝原因写入独立审计，不泄露底层异常、节点配置或用户输入。
        """
        details = [ErrorDetail(type="correlation_id", message=str(self._access.trace_id))]
        try:
            with self._db.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                self._access.authorize(conn, self._project, action, "1")
                yield conn
                self._access.assert_live(conn)
                self._access.audit(conn, operation, resource, allowed=True, reason="ALLOW")
            return
        except DomainError as exc:
            code = exc.code
            details.extend(d for d in exc.details if d.type == "node_id")
        except IntegrityError:
            code = ErrorCode.VERSION_CONFLICT
        except (ValueError, TypeError, RecursionError, OverflowError):
            code = ErrorCode.FLOW_INVALID
        except (SQLAlchemyError, OSError):
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        self._access.reject(self._db, operation, resource, code)
        raise DomainError(code, "工作流定义操作失败", details) from None

    def _definition(self, conn: Connection, workflow_id: UUID, write: bool) -> WorkflowInfo:
        """先锁定当前定义版本，再用当前版本判定访问权限。

        缺失对象与越权对象统一报告不可见。
        """
        row = (
            conn.execute(
                text(
                    "SELECT * FROM workflow_definition WHERE tenant_id=:tenant "
                    "AND project_id=:project "
                    "AND id=:id " + ("FOR UPDATE" if write else "FOR SHARE")
                ),
                {**self._params, "id": workflow_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(ErrorCode.ACL_DENIED, "工作流不可见")
        self._access.authorize(
            conn, workflow_id, Action.WRITE if write else Action.READ, str(row["row_version"])
        )
        return _project(row)

    def types(self) -> tuple[NodeTypeSpec, ...]:
        """只向获授权的项目主体开放节点目录。

        启用表示已注册，不代表本用户有权运行。
        """
        with self.transaction("workflow.types", self._project, Action.READ):
            return self.catalog.types()

    def list_workflows(self, cursor: UUID | None = None, limit: int = 20) -> WorkflowPage:
        """按可见定义分页并跳过权限空洞。

        不向客户端返回未授权资源的游标。
        """
        with self.transaction("workflow.list", self._project, Action.READ) as conn:
            if type(limit) is not int or not 1 <= limit <= 50:
                raise DomainError(ErrorCode.FLOW_INVALID, "分页范围无效")
            items: list[WorkflowInfo] = []
            while len(items) <= limit:
                page = (
                    conn.execute(
                        text(
                            "SELECT * FROM workflow_definition WHERE tenant_id=:tenant "
                            "AND project_id=:project AND id>:cursor ORDER BY id LIMIT 100 FOR SHARE"
                        ),
                        {**self._params, "cursor": cursor or UUID(int=0)},
                    )
                    .mappings()
                    .all()
                )
                for row in page:
                    cursor = row["id"]
                    try:
                        self._access.authorize(
                            conn, row["id"], Action.READ, str(row["row_version"])
                        )
                    except DomainError as exc:
                        if exc.code != ErrorCode.ACL_DENIED:
                            raise
                        self._access.audit(
                            conn, "workflow.filter", row["id"], allowed=False, reason=exc.code.value
                        )
                        continue
                    items.append(_project(row))
                    if len(items) > limit:
                        break
                if len(page) < 100:
                    break
            return WorkflowPage(
                items=tuple(items[:limit]),
                next_cursor=items[limit - 1].workflow_id if len(items) > limit else None,
            )

    @contextmanager
    def _command(
        self,
        workflow_id: UUID | None,
        key: str,
        data: BaseModel,
        *,
        operation: str | None = None,
        action: Action = Action.WRITE,
    ) -> Iterator[tuple[Connection, dict[str, Any]]]:
        """以定义和完整命令为幂等指纹，布局也属于写请求。

        先串行化幂等键，再锁定定义。重放时重新授权，但不再次产生修订。
        """
        op = operation or ("workflow.revise" if workflow_id else "workflow.create")
        with self.transaction(op, workflow_id or self._project, action) as conn:
            if not re.fullmatch(r"[!-~]{1,128}", key):
                raise DomainError(ErrorCode.FLOW_INVALID, "幂等键无效")
            params = {
                **self._params,
                "op": op,
                "key": digest(key),
                "request": digest([str(workflow_id), data.model_dump(mode="json")]),
            }
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))"),
                {
                    "scope": f"{params['tenant']}/{self._project}/{params['actor']}/"
                    f"{op}/{params['key']}"
                },
            )
            info = (
                self._definition(conn, workflow_id, action == Action.WRITE) if workflow_id else None
            )
            if info is not None and action not in {Action.READ, Action.WRITE}:
                self._access.authorize(conn, info.workflow_id, action, str(info.row_version))
            old = (
                conn.execute(
                    text(
                        "SELECT request_digest,response FROM workflow_command "
                        "WHERE tenant_id=:tenant AND project_id=:project "
                        "AND actor_id=:actor AND operation=:op AND key_digest=:key"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
            if old is not None:
                if old["request_digest"] != params["request"]:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "幂等命令冲突")
                yield conn, old["response"]
                return
            if isinstance(data, NewRevision) and (
                info is None or data.expected_revision != info.row_version
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "工作流版本冲突")
            result: dict[str, Any] = {}
            yield conn, result
            conn.execute(
                text(
                    "INSERT INTO workflow_command(tenant_id,project_id,actor_id,operation,"
                    "key_digest,request_digest,workflow_id,response,trace_id) VALUES(:tenant,"
                    ":project,:actor,:op,:key,:request,:id,CAST(:result AS jsonb),:trace)"
                ),
                {**params, "id": UUID(result["workflow_id"]), "result": canonical(result)},
            )

    def create(self, data: CreateWorkflow, key: str) -> WorkflowInfo:
        """登记租户内唯一的空定义。

        所有者来源于当前主体，后续访问仍须独立的对象授权。
        """
        data = CreateWorkflow.model_validate(data)
        with self._command(None, key, data) as (conn, result):
            if not result:
                row = (
                    conn.execute(
                        text(
                            "INSERT INTO workflow_definition(id,tenant_id,project_id,workflow_key,"
                            "name,created_by,trace_id) VALUES(:id,:tenant,:project,:key,:name,"
                            ":actor,:trace) RETURNING *"
                        ),
                        {
                            **self._params,
                            "id": uuid4(),
                            "key": data.workflow_key,
                            "name": data.name,
                        },
                    )
                    .mappings()
                    .one()
                )
                result.update(_project(row).model_dump(mode="json"))
            return WorkflowInfo.model_validate(result)

    def _snapshot(self, conn: Connection, graph: WorkflowRevision) -> dict[str, str]:
        """保存本次图用到的节点协议，拒绝同号异义的执行器更新。

        以固定顺序写入目录，避免不同项目同时登记相同协议造成互锁。
        """
        pins = self.catalog.definitions(graph)
        for spec in self.catalog.types():
            if spec.key not in pins:
                continue
            params = {
                **self._params,
                "key": spec.key,
                "version": spec.version,
                "digest": pins[spec.key],
                "spec": canonical(spec.model_dump(mode="json", exclude={"enabled"})),
            }
            conn.execute(
                text(
                    "INSERT INTO node_type_revision(tenant_id,type_key,version,digest,spec,"
                    "created_by,trace_id) VALUES(:tenant,:key,:version,:digest,"
                    "CAST(:spec AS jsonb),"
                    ":actor,:trace) ON CONFLICT(tenant_id,type_key,version) DO NOTHING"
                ),
                params,
            )
            row = (
                conn.execute(
                    text(
                        "SELECT digest,spec FROM node_type_revision WHERE tenant_id=:tenant AND "
                        "type_key=:key AND version=:version FOR SHARE"
                    ),
                    params,
                )
                .mappings()
                .one()
            )
            if row["digest"] != pins[spec.key] or digest(row["spec"]) != pins[spec.key]:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "节点协议版本已变化")
        return pins

    def revise(self, workflow_id: UUID, data: NewRevision, key: str) -> RevisionRef:
        """在同一交易中创建独立语义快照和布局快照。

        修订号是项目内的追加序号，语义版本和摘要在布局更新后可保持相同。
        """
        data = NewRevision.model_validate(data)
        with self._command(workflow_id, key, data) as (conn, result):
            if not result:
                graph = data.revision
                pins = self._snapshot(conn, graph)
                ref = RevisionRef(
                    workflow_id=workflow_id,
                    revision_id=uuid4(),
                    version=data.expected_revision,
                    row_version=data.expected_revision + 1,
                    semantic_digest=graph.semantic_digest(),
                )
                params = {
                    **self._params,
                    "id": workflow_id,
                    "revision": ref.revision_id,
                    "version": ref.version,
                    "schema": graph.schema_version,
                    "semantic_version": graph.semantic_version,
                    "body": canonical(graph.semantic()),
                    "digest": ref.semantic_digest,
                    "layout": canonical(graph.model_dump(mode="json")["layout"]),
                    "pins": canonical(pins),
                }
                # 相同语义版本仅允许改变布局。批准后不能靠重用版本号换入新图。
                changed = conn.scalar(
                    text(
                        "SELECT 1 FROM workflow_revision WHERE tenant_id=:tenant "
                        "AND project_id=:project AND workflow_id=:id AND "
                        "semantic_version=:semantic_version AND semantic_digest<>:digest LIMIT 1"
                    ),
                    params,
                )
                if changed:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "同一语义版本不能修改图")
                conn.execute(
                    text(
                        "INSERT INTO workflow_revision(id,tenant_id,project_id,workflow_id,version,"
                        "schema_version,semantic_version,semantic_json,layout_json,node_digests,"
                        "semantic_digest,created_by,trace_id) VALUES(:revision,:tenant,:project,"
                        ":id,:version,:schema,:semantic_version,CAST(:body AS jsonb),"
                        "CAST(:layout AS jsonb),CAST(:pins AS jsonb),:digest,:actor,:trace)"
                    ),
                    params,
                )
                updated = conn.scalar(
                    text(
                        "UPDATE workflow_definition SET row_version=row_version+1,updated_at=now(),"
                        "trace_id=:trace WHERE tenant_id=:tenant AND project_id=:project AND "
                        "id=:id AND row_version=:version RETURNING row_version"
                    ),
                    params,
                )
                if updated != ref.row_version:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "工作流并发版本变化")
                result.update(ref.model_dump(mode="json"))
            return RevisionRef.model_validate(result)

    def open_workflow(self, workflow_id: UUID) -> OpenWorkflow:
        """按工作流标识打开最后保存的草稿和独立画布。

        与追加修订使用同一行锁顺序。首次保存前只返回定义，不构造空图。
        """
        with self.transaction("workflow.open", workflow_id, Action.READ) as conn:
            current = self._definition(conn, workflow_id, False)
            latest = None
            if current.row_version > 1:
                # 创建时版本为一，之后每次追加将原版本写入修订行再递增。
                # 选择精确版本，缺行时拒绝用更早的图冒充最新草稿。
                latest = self._read_revision(conn, current, None)
            return OpenWorkflow(workflow=current, latest=latest)

    def list_revisions(
        self, workflow_id: UUID, cursor: int | None = None, limit: int = 20
    ) -> RevisionPage:
        """查询工作流历史摘要，供用户按修订标识重开或调试。

        在同一授权事务内读取，使用版本唯一索引分页，不加载图或画布正文。
        """
        with self.transaction("workflow.revisions", workflow_id, Action.READ) as conn:
            current = self._definition(conn, workflow_id, False)
            if (
                type(limit) is not int
                or not 1 <= limit <= 50
                or (
                    cursor is not None
                    and (type(cursor) is not int or not 1 <= cursor <= 2147483647)
                )
            ):
                raise DomainError(ErrorCode.FLOW_INVALID, "修订分页范围无效")
            rows = (
                conn.execute(
                    text("""
                    SELECT id AS revision_id,workflow_id,version,schema_version,
                           semantic_version,semantic_digest,created_at
                      FROM workflow_revision
                     WHERE tenant_id=:tenant AND project_id=:project AND workflow_id=:id
                       AND version < :before
                     ORDER BY version DESC LIMIT :count
                """),
                    {
                        **self._params,
                        "id": workflow_id,
                        "before": min(cursor or current.row_version, current.row_version),
                        "count": limit + 1,
                    },
                )
                .mappings()
                .all()
            )
            items = tuple(
                RevisionSummary.model_validate({**row, "row_version": current.row_version})
                for row in rows[:limit]
            )
            return RevisionPage(
                workflow=current,
                items=items,
                next_cursor=items[-1].version if len(rows) > limit else None,
            )

    def read(self, conn: Connection, workflow_id: UUID, revision_id: UUID) -> StoredRevision:
        """在调用者的授权事务取得具体修订供编译使用。

        语义摘要和节点目录必须与登记版本完全匹配，不能自动升级处理器。
        """
        self._access.authorize(conn, self._project, Action.READ, "1")
        current = self._definition(conn, workflow_id, False)
        if not isinstance(revision_id, UUID) or not revision_id.int:
            raise DomainError(ErrorCode.ACL_DENIED, "修订不可见")
        return self._read_revision(conn, current, revision_id)

    def _read_revision(
        self, conn: Connection, current: WorkflowInfo, revision_id: UUID | None
    ) -> StoredRevision:
        """在已授权并锁定定义后读取指定修订，统一复核语义和布局。

        只有编辑器重开操作可以按当前定义版本选择最新草稿。
        """
        workflow_id = current.workflow_id
        selector = "version=:revision" if revision_id is None else "id=:revision"
        row = (
            conn.execute(
                text(
                    "SELECT * FROM workflow_revision WHERE tenant_id=:tenant "
                    "AND project_id=:project "
                    f"AND workflow_id=:id AND {selector} FOR SHARE"
                ),
                {
                    **self._params,
                    "id": workflow_id,
                    "revision": revision_id if revision_id is not None else current.row_version - 1,
                },
            )
            .mappings()
            .first()
        )
        if row is None:
            if revision_id is None:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "最新修订与工作流版本不一致")
            raise DomainError(ErrorCode.ACL_DENIED, "修订不可见")
        graph = WorkflowRevision.model_validate(
            {**row["semantic_json"], "layout": row["layout_json"]}
        )
        if (
            graph.semantic_digest() != row["semantic_digest"]
            or graph.semantic_version != row["semantic_version"]
            or graph.schema_version != row["schema_version"]
            or self.catalog.definitions(graph) != row["node_digests"]
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "修订与节点协议不一致")
        return StoredRevision(
            workflow_id=workflow_id,
            revision_id=row["id"],
            version=row["version"],
            row_version=current.row_version,
            semantic_digest=row["semantic_digest"],
            revision=graph,
        )

    def get(self, workflow_id: UUID, revision_id: UUID) -> StoredRevision:
        """读取已授权的固定修订。

        不返回未指定或当前激活的其他版本。
        """
        with self.transaction("workflow.read", workflow_id, Action.READ) as conn:
            return self.read(conn, workflow_id, revision_id)
