"""M20 事务型工具目录和运行准入。

每次变更在同一 PG 事务内完成权限、并发版本、幂等回执和审计检查。
业务端口不能直接发起网络请求或给 M09 写入第二套动作状态。
"""

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import Connection, Engine, RowMapping, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from industrial_ai.capabilities.tools.catalog import ToolCatalog, require_manifest
from industrial_ai.capabilities.tools.contracts import (
    AddRevision,
    Admission,
    BindRelease,
    Change,
    Connector,
    CreateTool,
    RevisionInfo,
    Selected,
    Template,
    ToolCall,
    ToolInfo,
    ToolPage,
    ToolSpec,
    fingerprint,
)
from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.platform.releases.contracts import ReleaseManifest
from industrial_ai.platform.security.contracts import Action, Principal

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


class ReleaseReader(Protocol):
    """仅使用 M04 的实时发布检查。

    事务连接来自当前操作，不接受其他租户服务缓存的清单。
    """

    @property
    def principal(self) -> Principal:
        """返回当前请求主体。

        构造服务时核对绑定，拒绝交叉装配。
        """
        ...

    def resolve_published(self, manifest_id: UUID, *, conn: Connection) -> ReleaseManifest:
        """检查工具发布的有效性及所有依赖。

        固定清单不得隐式切换版本。
        """
        ...

    def resolve_dependencies(
        self, manifest_id: UUID, kinds: frozenset[str], *, conn: Connection
    ) -> tuple[ReleaseManifest, ...]:
        """解析智能体直接依赖。

        不能用间接或其他智能体的工具替代本次发布。
        """
        ...


type Guard = Callable[[Connection, "PgAccess", ToolCall, Connector, ReleaseManifest], bool]


def _info(row: RowMapping) -> ToolInfo:
    """只输出定义版本及最新修订号。

    列表不暴露连接器、访问策略或运行凭据。
    """
    return ToolInfo(
        tool_id=row["id"],
        tool_key=row["tool_key"],
        row_version=row["row_version"],
        latest_revision=row["latest_revision"],
    )


def _template(
    tenant: UUID, project: UUID, tool: ToolInfo, version: int, item: Connector
) -> Template:
    """在审批内容中固定租户、项目、版本和整个白名单配置。

    只有声明分级与输入结构交给上下文构造端。处理器和目标仅通过摘要绑定。
    """
    digest = fingerprint([str(tenant), str(project), str(tool.tool_id), version, item.digest()])
    return Template(
        resource_key=tool.tool_key,
        version=str(version),
        config={
            "tool_id": str(tool.tool_id),
            "revision_digest": digest,
            "classification": item.spec.classification.value,
            "input_schema": item.spec.input_schema,
        },
    )


class ToolRegistry:
    """请求级工具服务。

    运行准入需通过与 M01、M02、M09 对接的 authorize_call 端口。端口在当前事务
    内核实运行身份、发布、租约、委派、预算、候选写入审批及数据外发授权。
    """

    def __init__(
        self,
        engine: Engine,
        access: "PgAccess",
        catalog: ToolCatalog,
        *,
        releases: ReleaseReader,
        authorize_call: Guard | None = None,
    ) -> None:
        """绑定当前身份和受审目录。

        未绑定运行侧逐次检查端口时仅开放注册管理。
        """
        if access.project_id is None or releases.principal is not access.principal:
            raise DomainError(ErrorCode.ACL_DENIED, "工具请求主体不一致")
        self._project = access.project_id
        self._tenant = access.principal.tenant_id
        self._scope = {
            "tenant": self._tenant,
            "project": self._project,
            "actor": access.principal.principal_id,
            "trace": access.trace_id,
        }
        self._access = access
        self._catalog = catalog
        self._engine = engine
        self._releases = releases
        self._guard = authorize_call

    @contextmanager
    def _transaction(self, operation: str, resource: UUID, action: Action) -> Iterator[Connection]:
        """先验证项目和主体，最后再核对凭据并与业务一起落审计。

        失败后单独记拒绝日志，不记录 SQL 内容、参数、令牌及第三方异常。
        """
        try:
            with self._engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                self._access.authorize(conn, self._project, action, "1")
                yield conn
                self._access.assert_live(conn)
                self._access.audit(conn, operation, resource, allowed=True, reason="ALLOW")
            return
        except DomainError as exc:
            code = exc.code
        except IntegrityError:
            code = ErrorCode.VERSION_CONFLICT
        except (ValueError, TypeError, OverflowError, RecursionError):
            code = ErrorCode.MODEL_SCHEMA_INVALID
        except (SQLAlchemyError, OSError):
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except Exception:
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        self._access.reject(self._engine, operation, resource, code)
        detail = ErrorDetail(type="correlation_id", message=str(self._access.trace_id))
        raise DomainError(code, "工具操作未完成", [detail]) from None

    def _lock(self, conn: Connection, tool_id: UUID, action: Action, *, write: bool) -> ToolInfo:
        """按定义锁定读写顺序，防止发布和撤销同时通过。

        行不存在与无权查看使用同一错误，避免向其他项目暴露资源存在性。
        """
        row = (
            conn.execute(
                text(
                    "SELECT * FROM tool_definition WHERE tenant_id=:tenant AND project_id=:project "
                    "AND id=:id " + ("FOR UPDATE" if write else "FOR SHARE")
                ),
                {**self._scope, "id": tool_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(ErrorCode.ACL_DENIED, "工具不可见")
        info = _info(row)
        self._access.authorize(conn, tool_id, action, str(info.row_version))
        return info

    @contextmanager
    def _command(
        self, operation: str, key: str, tool_id: UUID | None, action: Action, data: BaseModel
    ) -> Iterator[tuple[Connection, ToolInfo | None, dict[str, Any]]]:
        """幂等键只在同一项目、主体和操作内复用。

        重放前仍检查当前项目和对象授权，回执只记录发生过的变更，不授予调用权。
        """
        with self._transaction(operation, tool_id or self._project, action) as conn:
            if not re.fullmatch(r"[!-~]{1,128}", key):
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "无效幂等键")
            params = {
                **self._scope,
                "operation": operation,
                "key": fingerprint(key),
                "request": fingerprint([str(tool_id), data.model_dump(mode="json")]),
            }
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))"),
                {
                    "scope": f"{self._tenant}/{self._project}/{params['actor']}/"
                    f"{operation}/{params['key']}"
                },
            )
            current = self._lock(conn, tool_id, action, write=True) if tool_id else None
            old = (
                conn.execute(
                    text(
                        "SELECT request_hash,tool_id,response FROM tool_command "
                        "WHERE tenant_id=:tenant AND project_id=:project "
                        "AND actor_id=:actor AND operation=:operation AND key_hash=:key"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
            if old:
                if old["request_hash"] != params["request"]:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "本键已用于其他请求")
                if current is None:
                    # 新建定义尚未分配对象 ACL，不能改用历史回执泄露其他工具。
                    owned = conn.scalar(
                        text(
                            "SELECT 1 FROM tool_definition WHERE tenant_id=:tenant "
                            "AND project_id=:project "
                            "AND id=:id AND owner_id=:actor FOR SHARE"
                        ),
                        {**params, "id": old["tool_id"]},
                    )
                    if not owned:
                        raise DomainError(ErrorCode.ACL_DENIED, "创建回执不可见")
                yield conn, current, old["response"]
                return
            if (
                current is not None
                and isinstance(data, (AddRevision, Change))
                and data.expected_revision != current.row_version
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "工具版本发生变化")
            result: dict[str, Any] = {}
            yield conn, current, result
            conn.execute(
                text(
                    "INSERT INTO tool_command(tenant_id,project_id,actor_id,operation,key_hash,"
                    "request_hash,tool_id,response,trace_id) VALUES(:tenant,:project,:actor,"
                    ":operation,:key,:request,:id,CAST(:body AS jsonb),:trace)"
                ),
                {**params, "id": UUID(result["tool_id"]), "body": json.dumps(result)},
            )

    def create(self, data: CreateTool, key: str) -> ToolInfo:
        """创建仅当前项目可见的空定义。

        不自动为所有者创建资源 ACL，也不能直接启用工具。
        """
        data = CreateTool.model_validate(data)
        with self._command("tool.create", key, None, Action.WRITE, data) as (conn, _, result):
            if not result:
                row = (
                    conn.execute(
                        text(
                            "INSERT INTO tool_definition("
                            "id,tenant_id,project_id,owner_id,tool_key,trace_id) "
                            "VALUES (:id,:tenant,:project,:actor,:key,:trace) RETURNING *"
                        ),
                        {**self._scope, "id": uuid4(), "key": data.tool_key},
                    )
                    .mappings()
                    .one()
                )
                result.update(_info(row).model_dump(mode="json"))
            return ToolInfo.model_validate(result)

    def list_tools(self, cursor: UUID | None = None, limit: int = 20) -> ToolPage:
        """以稳定主键顺序查询并按对象权限过滤。

        读取到多一个可见对象才生成下一页游标。内部扫描键不会进入公开结果。
        """
        with self._transaction("tool.list", self._project, Action.READ) as conn:
            if type(limit) is not int or not 1 <= limit <= 50:
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "查询上限无效")
            items: list[ToolInfo] = []
            # 使用服务端内部游标跨越无权对象，避免授权空洞导致提前结束分页。
            while len(items) <= limit:
                page = (
                    conn.execute(
                        text(
                            "SELECT * FROM tool_definition WHERE tenant_id=:tenant "
                            "AND project_id=:project "
                            "AND id>:cursor ORDER BY id LIMIT 100 FOR SHARE"
                        ),
                        {**self._scope, "cursor": cursor or UUID(int=0)},
                    )
                    .mappings()
                    .all()
                )
                for row in page:
                    info = _info(row)
                    cursor = info.tool_id
                    try:
                        self._access.authorize(conn, cursor, Action.READ, str(info.row_version))
                    except DomainError as exc:
                        if exc.code != ErrorCode.ACL_DENIED:
                            raise
                        self._access.audit(
                            conn, "tool.filter", cursor, allowed=False, reason=exc.code.value
                        )
                        continue
                    items.append(info)
                    if len(items) > limit:
                        break
                if len(page) < 100:
                    break
            return ToolPage(
                items=tuple(items[:limit]),
                next_cursor=items[limit - 1].tool_id if len(items) > limit else None,
            )

    def _bump(self, conn: Connection, tool: ToolInfo, version: int) -> ToolInfo:
        """在锁内推进定义版本，并核验预期版本没有漂移。

        撤销旧修订不能倒退修订水位。
        """
        row = (
            conn.execute(
                text(
                    "UPDATE tool_definition SET row_version=row_version+1,latest_revision=:version,"
                    "trace_id=:trace WHERE tenant_id=:tenant AND project_id=:project "
                    "AND id=:id AND row_version=:expected RETURNING *"
                ),
                {
                    **self._scope,
                    "id": tool.tool_id,
                    "expected": tool.row_version,
                    "version": version,
                },
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "工具已被修改")
        return _info(row)

    def revise(self, tool_id: UUID, data: AddRevision, key: str) -> RevisionInfo:
        """仅将受审白名单中的协议固化为新版本。

        配置指纹包含目的地和执行器版本，防止连接器替换后沿用旧审批。
        """
        data = AddRevision.model_validate(data)
        with self._command("tool.revise", key, tool_id, Action.WRITE, data) as (conn, tool, result):
            if tool is None:
                raise DomainError(ErrorCode.ACL_DENIED, "缺少工具定义")
            if result:
                # 先验证现存修订和实时权限。旧回执不能代替已撤销的连接器授权。
                replay = RevisionInfo.model_validate(result)
                row = self._revision(conn, tool, replay.version)
                self._checked(conn, tool, row, Action.READ)
                if replay.tool_id != tool_id or replay.digest != row["digest"]:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "修订回执不一致")
            else:
                item = self._catalog.resolve(tool.tool_key, data.spec)
                self._check_connector(conn, item, Action.READ)
                version = tool.latest_revision + 1
                digest = _template(self._tenant, self._project, tool, version, item).config[
                    "revision_digest"
                ]
                conn.execute(
                    text(
                        "INSERT INTO tool_revision(tenant_id,project_id,tool_id,"
                        "version,spec,digest,"
                        "connector_digest,author_id,trace_id) VALUES(:tenant,:project,:id,:version,"
                        "CAST(:spec AS jsonb),:digest,:connector,:actor,:trace)"
                    ),
                    {
                        **self._scope,
                        "id": tool_id,
                        "version": version,
                        "spec": item.spec.model_dump_json(),
                        "digest": digest,
                        "connector": item.digest(),
                    },
                )
                new = self._bump(conn, tool, version)
                result.update(
                    new.model_dump(mode="json"),
                    version=version,
                    digest=digest,
                    manifest_id=None,
                    revoked=False,
                )
            return RevisionInfo.model_validate(result)

    def _check_connector(self, conn: Connection, item: Connector, action: Action) -> None:
        """连接器有独立 ACL，工具的权限不能替代其授权。

        网络出口还需要 M01 的逐对象授权和当前批准目的地校验。
        """
        self._access.authorize(
            conn, item.spec.connector_id, action, str(item.spec.connector_version)
        )

    def _revision(self, conn: Connection, tool: ToolInfo, version: int) -> RowMapping:
        """只读取已经锁定的定义下的指定版本。

        不按活动指针或最新修订补齐缺少的版本。
        """
        row = (
            conn.execute(
                text(
                    "SELECT * FROM tool_revision WHERE tenant_id=:tenant AND project_id=:project "
                    "AND tool_id=:id AND version=:version FOR SHARE"
                ),
                {**self._scope, "id": tool.tool_id, "version": version},
            )
            .mappings()
            .first()
        )
        if row is None or row["revoked"]:
            raise DomainError(ErrorCode.REVOKED, "工具版本不可用")
        return row

    def _checked(
        self, conn: Connection, tool: ToolInfo, row: RowMapping, action: Action
    ) -> tuple[Connector, Template]:
        """实时核对连接器、处理器及工具修订摘要。

        读取结构前先核对工具权限，校验不构成可执行审批。
        """
        item = self._catalog.resolve(tool.tool_key, ToolSpec.model_validate(row["spec"]))
        self._check_connector(conn, item, action)
        template = _template(self._tenant, self._project, tool, row["version"], item)
        if (
            row["connector_digest"] != item.digest()
            or row["digest"] != template.config["revision_digest"]
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "工具版本摘要发生变化")
        return item, template

    def validate(self, tool_id: UUID, data: Selected) -> Template:
        """按绑定版本生成无审批的发布模板。

        本方法不创建、签署或激活 M04 发布。
        """
        with self._transaction("tool.validate", tool_id, Action.READ) as conn:
            tool = self._lock(conn, tool_id, Action.READ, write=False)
            row = self._revision(conn, tool, Selected.model_validate(data).version)
            return self._checked(conn, tool, row, Action.READ)[1]

    def bind(self, tool_id: UUID, data: BindRelease, key: str) -> RevisionInfo:
        """只绑定已由 M04 审批和发布的同一修订。

        本地关联不改变全局活跃版本，重新绑定须另建修订。
        """
        return self._change(tool_id, BindRelease.model_validate(data), key)

    def revoke(self, tool_id: UUID, data: Change, key: str) -> RevisionInfo:
        """永久停用本工具版本，即使原依赖仍被智能体固定。

        撤销不要求之前的处理器、审批或连接器仍然可用。
        """
        return self._change(tool_id, Change.model_validate(data), key)

    def _change(self, tool_id: UUID, data: Change, key: str) -> RevisionInfo:
        """互斥管理单修订的启用与撤销，发布需使用独立审批记录。

        事务回滚时不提前改变工具可见状态。
        """
        binding = isinstance(data, BindRelease)
        operation = "tool.bind" if binding else "tool.revoke"
        with self._command(operation, key, tool_id, Action.ADMIN, data) as (conn, tool, result):
            if tool is None:
                raise DomainError(ErrorCode.ACL_DENIED, "缺少工具定义")
            if result and not binding:
                return RevisionInfo.model_validate(result)
            row = self._revision(conn, tool, data.version)
            if isinstance(data, BindRelease):
                if row["manifest_id"] is not None and not result:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "工具修订已有固定发布")
                _, template = self._checked(conn, tool, row, Action.READ)
                release = self._releases.resolve_published(data.manifest_id, conn=conn)
                if release.manifest_id != data.manifest_id:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "发布标识不符")
                require_manifest(self._tenant, template, release)
                if result:
                    if row["manifest_id"] != data.manifest_id:
                        raise DomainError(ErrorCode.VERSION_CONFLICT, "发布绑定已变更")
                    return RevisionInfo.model_validate(result)
            manifest_id = data.manifest_id if isinstance(data, BindRelease) else row["manifest_id"]
            conn.execute(
                text(
                    "UPDATE tool_revision SET manifest_id=:manifest,revoked=:revoked "
                    "WHERE tenant_id=:tenant AND project_id=:project "
                    "AND tool_id=:id AND version=:version"
                ),
                {
                    **self._scope,
                    "id": tool_id,
                    "version": data.version,
                    "manifest": manifest_id,
                    "revoked": not binding,
                },
            )
            new = self._bump(conn, tool, tool.latest_revision)
            result.update(
                new.model_dump(mode="json"),
                version=data.version,
                digest=row["digest"],
                manifest_id=str(manifest_id) if manifest_id else None,
                revoked=not binding,
            )
            return RevisionInfo.model_validate(result)

    def require_description(self, conn: Connection, manifest: ReleaseManifest) -> None:
        """在 M17 已持有的授权事务中复核 M04 返回的直接工具依赖。

        本地操作被撤销或目录发生漂移时，即便原发布仍有效也不应继续展示参数。
        不另起事务，审计与回滚由持有连接的调用方管理。
        """
        if manifest.resource_kind != "tool" or manifest.tenant_id != self._tenant:
            raise DomainError(ErrorCode.ACL_DENIED, "工具描述不属于本租户")
        try:
            tool_id = UUID(manifest.config["tool_id"])
            version = Selected(version=int(manifest.version)).version
        except (ValueError, TypeError, AttributeError, KeyError):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "工具描述没有固定版本") from None
        self._access.authorize(conn, self._project, Action.READ, "1")
        tool = self._lock(conn, tool_id, Action.READ, write=False)
        row = self._revision(conn, tool, version)
        if row["manifest_id"] != manifest.manifest_id:
            raise DomainError(ErrorCode.ACL_DENIED, "工具描述未经本地绑定")
        _, template = self._checked(conn, tool, row, Action.READ)
        require_manifest(self._tenant, template, manifest)
        # 历史发布对象即使内容摘要一致也可能已经撤销。与本地声明共用事务，
        # 重查固定编号和依赖的最新授权，不通过活动别名寻找替代版本。
        current = self._releases.resolve_published(manifest.manifest_id, conn=conn)
        if (
            current.manifest_id != manifest.manifest_id
            or current.content_digest != manifest.content_digest
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "工具发布依据发生变化")
        require_manifest(self._tenant, template, current)

    def admit(self, call: ToolCall) -> Admission:
        """检查一次 M09 已登记意图，返回受审连接器、版本和参数指纹。

        仅供可信调用者使用。实际调用前必须在同一工作权下复核，未知结果交 M09
        对账。此方法不发起请求、不提交回执、不预留或扣减预算。
        """
        with self._transaction("tool.admit", self._project, Action.EXECUTE) as conn:
            call = ToolCall.model_validate(call)
            if self._guard is None:
                raise DomainError(ErrorCode.NODE_DISABLED, "工具运行端口未绑定")
            if (
                call.tenant_id != self._tenant
                or call.project_id != self._project
                or call.principal_id != self._access.principal.principal_id
                or call.trace_id != self._access.trace_id
            ):
                raise DomainError(ErrorCode.ACL_DENIED, "工具调用上下文不符")
            ref = conn.scalar(
                text(
                    "SELECT id FROM tool_definition WHERE tenant_id=:tenant "
                    "AND project_id=:project "
                    "AND tool_key=:key"
                ),
                {**self._scope, "key": call.tool_key},
            )
            if not isinstance(ref, UUID):
                raise DomainError(ErrorCode.ACL_DENIED, "工具不可见")
            tool = self._lock(conn, ref, Action.EXECUTE, write=False)
            row = self._revision(conn, tool, call.version)
            item, template = self._checked(conn, tool, row, Action.EXECUTE)
            digest = self._catalog.check_call(item, call)
            if item.target_digest is not None:
                self._check_connector(conn, item, Action.EGRESS)
            if item.spec.risk == "candidate_write":
                self._access.authorize(conn, self._project, Action.WRITE, "1")
                self._access.authorize(conn, ref, Action.WRITE, str(tool.row_version))
                self._check_connector(conn, item, Action.WRITE)
            # 工具本身获准执行还不够，当前智能体的直接依赖也必须固定同一修订。
            # M04 的依赖读取只要求读权限，不能把其他资源类型的声明当成执行许可。
            caller = self._releases.resolve_published(call.release_id, conn=conn)
            if (
                caller.manifest_id != call.release_id
                or caller.tenant_id != self._tenant
                or caller.resource_kind != "agent"
            ):
                raise DomainError(ErrorCode.ACL_DENIED, "工具调用缺少固定智能体发布")
            self._access.authorize(conn, caller.manifest_id, Action.EXECUTE, caller.version)
            matches = [
                m
                for m in self._releases.resolve_dependencies(
                    call.release_id, frozenset({"tool"}), conn=conn
                )
                if m.manifest_id == row["manifest_id"]
            ]
            if len(matches) != 1:
                raise DomainError(ErrorCode.ACL_DENIED, "当前发布没有此工具")
            release = matches[0]
            require_manifest(self._tenant, template, release)
            self._access.authorize(conn, release.manifest_id, Action.EXECUTE, release.version)
            # 端口必须按参数摘要、运行意图、预算引用和真实目的地核实授权，
            # 不接受单纯的历史审批回执。只传副本避免端口改变后续决策的输入。
            if (
                self._guard(
                    conn,
                    self._access,
                    call.model_copy(deep=True),
                    item.model_copy(deep=True),
                    release.model_copy(deep=True),
                )
                is not True
            ):
                raise DomainError(ErrorCode.ACL_DENIED, "未获本次调用授权")
            require_manifest(self._tenant, template, release)
            if datetime.now(UTC) >= call.deadline:
                raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "工具工作权已到期")
            self._access.audit(
                conn, "tool.admitted", ref, allowed=True, reason="ALLOW", version=row["digest"]
            )
            return Admission(
                tool_id=ref,
                version=call.version,
                manifest_id=release.manifest_id,
                connector=item,
                arguments_digest=digest,
                effect_key=call.effect_key,
            )
