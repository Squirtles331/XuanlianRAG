"""M05 智能体注册服务，使用 PostgreSQL 事务管理定义、修订和用途关联。

M01 负责实时授权，M04 负责清单、当前指针和传递依赖。
这里只保存历史关联。解析结果用于固定即将执行的版本，不创建任务或执行策略。
"""

import hashlib
import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.contracts import ReleaseManifest
from industrial_ai.platform.security.contracts import Action, Principal
from industrial_ai.runtime.agent_registry.contracts import (
    BindRelease,
    CreateAgent,
    CreateRevision,
    RetireAgent,
    RevisionSpec,
)

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


type _Object = dict[str, Any]
type _Row = Mapping[Any, Any]


class ReleaseReader(Protocol):
    """联合发布的只读端口，必须与注册表使用同一授权和事务。

    解析成功意味着清单已发布、仍生效、审批有效且传递依赖可用。
    """

    @property
    def principal(self) -> Principal:
        """返回当前经验证的主体。

        组装时核对主体实例，避免权限上下文串用。
        """
        ...

    def resolve_active(
        self, resource_kind: str, resource_key: str, *, conn: Connection
    ) -> ReleaseManifest:
        """读取发布模块本次选择的有效清单。

        别名只用于进入目的版本，禁止用别名替代运行记录中的发布标识。
        """
        ...

    def resolve_published(self, manifest_id: UUID, *, conn: Connection) -> ReleaseManifest:
        """复核指定版本与所有传递依赖的授权和有效性。

        不重新解引用别名，保留旧版本的独立停用能力。
        """
        ...


def _definition(row: _Row) -> _Object:
    """取出可公开的定义摘要与并发控制版本。

    定义只在所属项目内可见，列表和单个对象使用相同字段。
    """
    return {
        "agent_id": str(row["id"]),
        "agent_key": row["agent_key"],
        "name": row["name"],
        "owner_id": str(row["owner_id"]),
        "visibility": "project",
        "status": row["status"],
        "row_version": row["row_version"],
    }


def _digest(payload: object) -> str:
    """按规范 JSON 生成命令指纹。

    包含目标标识和完整请求，幂等回执不保存请求原文或原始幂等键。
    """
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _active(row: _Row) -> None:
    """保留注销前历史，但禁止继续修订、发布或开新任务。

    幂等重放仅可复用已授权的历史写入结果，不再次执行变更。
    """
    if row["status"] != "active":
        raise DomainError(ErrorCode.REVOKED, "智能体已注销")


def _manifest(agent: _Row, revision: _Row, spec: RevisionSpec) -> _Object:
    """生成提交给 M04 的无审批模板。

    以修订标识、摘要和全部精确引用绑定发布内容，不接受可替换的别名。
    """
    return {
        "resource_kind": "agent",
        "resource_key": agent["agent_key"],
        "version": str(revision["version"]),
        "config": {"revision_id": str(revision["id"]), "revision_digest": revision["digest"]},
        "dependencies": [dep.model_dump(mode="json") for dep in spec.dependencies()],
    }


class AgentRegistry:
    """每请求装配的注册表，租户和项目不读取请求体。

    所有写命令以授权主体和项目划分幂等键空间，提交前复查凭据。
    """

    def __init__(
        self,
        engine: Engine,
        access: "PgAccess",
        registered: frozenset[str],
        *,
        releases: ReleaseReader,
    ) -> None:
        """绑定可信项目、受控策略集合与 M04 端口。

        缺少项目或切换授权主体时禁止装配，避免扩大委派范围。
        """
        if access.project_id is None or releases.principal is not access.principal:
            raise DomainError(ErrorCode.ACL_DENIED, "注册上下文不一致")
        self._engine = engine
        self._access = access
        self._registered = frozenset(registered)
        self._releases = releases
        self._project = access.project_id
        self._scope = {
            "tenant": access.principal.tenant_id,
            "project": self._project,
            "actor": access.principal.principal_id,
        }

    @contextmanager
    def _transaction(self, operation: str, resource: UUID) -> Iterator[Connection]:
        """将成功审计与业务变更一同提交，拒绝审计必须在回滚后独立持久化。

        锁等待和查询都有上限。数据库故障仅返回稳定分类，客户端可带原键重试。
        """
        try:
            with self._engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                self._access.assert_live(conn)
                yield conn
                self._access.assert_live(conn)
                self._access.audit(conn, operation, resource, allowed=True, reason="ALLOW")
            return
        except DomainError as exc:
            code = exc.code
        except IntegrityError:
            code = ErrorCode.VERSION_CONFLICT
        except (SQLAlchemyError, OSError):
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except (ValueError, TypeError, OverflowError):
            code = ErrorCode.MODEL_SCHEMA_INVALID
        self._access.reject(self._engine, operation, resource, code)
        raise DomainError(code, "智能体注册操作未完成") from None

    def _agent(self, conn: Connection, ref: UUID, action: Action, *, write: bool = False) -> _Row:
        """先限定租户和项目，再用定义当前版本核对授权。

        读锁保证注销和执行解析有明确顺序，写锁串行化同一定义的版本分配。
        """
        # 对象授权不能替代项目授权。历史命令重放和下游任务解析同样经过这里，
        # 在锁定定义前复核当前项目权限，避免撤销后沿用残留的对象 ACL。
        self._access.authorize(conn, self._project, action, "1")
        lock = "FOR UPDATE" if write else "FOR SHARE"
        row = (
            conn.execute(
                text(
                    "SELECT * FROM agent_definition WHERE tenant_id=:tenant "
                    "AND project_id=:project AND id=:agent " + lock
                ),
                {**self._scope, "agent": ref},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(ErrorCode.ACL_DENIED, "无权访问该定义")
        self._access.authorize(conn, ref, action, str(row["row_version"]))
        return row

    def active_version(self, conn: Connection, ref: UUID, access: "PgAccess") -> int:
        """为已授权的资源绑定核验智能体真实类型、当前版本及启用状态。

        与调用方共用连接和验签主体，在外层事务结束前保留定义行的共享锁。
        缺少、停用与不可访问的智能体均不允许挂接。
        """
        if access is not self._access:
            raise DomainError(ErrorCode.ACL_DENIED, "绑定主体不一致")
        agent = self._agent(conn, ref, Action.READ)
        if agent["status"] != "active":
            raise DomainError(ErrorCode.ACL_DENIED, "无法绑定该智能体")
        return int(agent["row_version"])

    def _revision(self, conn: Connection, agent: UUID, revision: UUID) -> tuple[_Row, RevisionSpec]:
        """从指定智能体读取不可变修订并重算内容摘要。

        即使修订标识真实存在，也禁止错配其他智能体的版本。
        """
        row = (
            conn.execute(
                text(
                    "SELECT * FROM agent_revision WHERE tenant_id=:tenant "
                    "AND agent_id=:agent AND id=:revision"
                ),
                {**self._scope, "agent": agent, "revision": revision},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(ErrorCode.ACL_DENIED, "无权访问该修订")
        spec = RevisionSpec.model_validate(row["definition"])
        if spec.digest() != row["digest"]:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "修订内容不一致")
        return row, spec

    @contextmanager
    def _command(
        self, operation: str, key: str, data: BaseModel, ref: UUID | None, action: Action
    ) -> Iterator[tuple[Connection, _Row, _Object]]:
        """串行化同一幂等键，在重新授权后提供历史回执或本次写入的空回执。

        锁散列碰撞只会造成额外排队，是否重放由完整主键和请求指纹共同决定。
        回执插入与实际变更共享事务，连接中断后重试能查询已提交的结果。
        """
        with self._transaction(operation, ref or self._project) as conn:
            if (
                not isinstance(key, str)
                or not 1 <= len(key) <= 128
                or any(not 33 <= ord(c) <= 126 for c in key)
            ):
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "非法幂等键")
            params = {
                **self._scope,
                "operation": operation,
                "key": _digest(key),
                "request": _digest([str(ref), data.model_dump(mode="json")]),
            }
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))"),
                {
                    "scope": f"{self._scope['tenant']}/{self._project}/{self._scope['actor']}/"
                    f"{operation}/{params['key']}"
                },
            )
            row: _Row = {}
            if ref is None:
                self._access.authorize(conn, self._project, action, "1")
            else:
                row = self._agent(conn, ref, action, write=True)
            old = (
                conn.execute(
                    text(
                        "SELECT request_hash,response FROM agent_command WHERE "
                        "tenant_id=:tenant AND project_id=:project AND actor_id=:actor "
                        "AND operation=:operation AND key_hash=:key"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
            if old is not None:
                if old["request_hash"] != params["request"]:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "幂等键已用于其他请求")
                yield conn, row, old["response"]
                return
            result: _Object = {}
            yield conn, row, result
            conn.execute(
                text(
                    "INSERT INTO agent_command(tenant_id,project_id,actor_id,operation,"
                    "key_hash,request_hash,agent_id,response) VALUES "
                    "(:tenant,:project,:actor,:operation,:key,:request,:agent,"
                    "CAST(:response AS jsonb))"
                ),
                {**params, "agent": UUID(result["agent_id"]), "response": json.dumps(result)},
            )
            if ref is None:
                self._access.audit(
                    conn,
                    operation,
                    UUID(result["agent_id"]),
                    allowed=True,
                    reason="ALLOW",
                    version="1",
                )

    def create(self, data: CreateAgent, key: str) -> _Object:
        """经项目写权限登记定义，禁止自动为所有者创建资源 ACL。

        租户内键和项目内名称分别以数据库唯一约束防并发重复。
        """
        with self._command("agent.create", key, data, None, Action.WRITE) as (conn, _, result):
            if not result:
                row = (
                    conn.execute(
                        text(
                            "INSERT INTO agent_definition(id,tenant_id,project_id,owner_id,"
                            "agent_key,name) VALUES (:id,:tenant,:project,"
                            ":actor,:key,:name) RETURNING *"
                        ),
                        {**self._scope, "id": uuid4(), "key": data.agent_key, "name": data.name},
                    )
                    .mappings()
                    .one()
                )
                result.update(_definition(row))
            return result

    def _visible(self, conn: Connection, ref: UUID, version: str) -> bool:
        """过滤无权对象，保留审核线索且不向客户端返回隐藏标识。

        凭据过期、撤销和依赖不可用均中止整页读取。
        """
        try:
            self._access.authorize(conn, ref, Action.READ, version)
        except DomainError as exc:
            if exc.code != ErrorCode.ACL_DENIED:
                raise
            self._access.audit(conn, "agent.filter", ref, allowed=False, reason=exc.code.value)
            return False
        return True

    def list_agents(self, cursor: UUID | None, limit: int, query: str | None = None) -> _Object:
        """按键或名称做字面子串查询，对可见结果进行游标分页。

        嵌入的百分号和下划线均视作普通字符。只返回最后可见对象作为下一页游标。
        """
        with self._transaction("agent.list", self._project) as conn:
            if type(limit) is not int or not 1 <= limit <= 100:
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "分页大小无效")
            if not self._visible(conn, self._project, "1"):
                return {"items": [], "next_cursor": None}
            items: list[_Object] = []
            while True:
                rows = (
                    conn.execute(
                        text(
                            "SELECT * FROM agent_definition WHERE tenant_id=:tenant "
                            "AND project_id=:project AND (CAST(:cursor AS uuid) "
                            "IS NULL OR id>:cursor) "
                            "AND (strpos(lower(name),lower(:q))>0 OR "
                            "strpos(lower(agent_key),lower(:q))>0) "
                            "ORDER BY id LIMIT 100 FOR SHARE"
                        ),
                        {**self._scope, "cursor": cursor, "q": query or ""},
                    )
                    .mappings()
                    .all()
                )
                for row in rows:
                    cursor = row["id"]
                    if self._visible(conn, row["id"], str(row["row_version"])):
                        if len(items) == limit:
                            return {"items": items, "next_cursor": items[-1]["agent_id"]}
                        items.append(_definition(row))
                if len(rows) < 100:
                    return {"items": items, "next_cursor": None}

    def add_revision(self, agent_id: UUID, data: CreateRevision, key: str) -> _Object:
        """按最新修订序号追加，创建第一份修订时序号从一开始。

        先验证实际写入的数据再计算摘要，避免外部可变嵌套对象绕过验证。
        """
        data = CreateRevision.model_validate(data)
        with self._command("agent.revise", key, data, agent_id, Action.WRITE) as (
            conn,
            agent,
            result,
        ):
            if result:
                return result
            _active(agent)
            spec = data.definition
            spec.check_strategy(self._registered)
            params = {**self._scope, "agent": agent_id}
            current = conn.execute(
                text(
                    "SELECT COALESCE(max(version),0) FROM agent_revision "
                    "WHERE tenant_id=:tenant AND agent_id=:agent"
                ),
                params,
            ).scalar_one()
            if current != data.expected_revision:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "修订序号已经变化")
            revision, digest = uuid4(), spec.digest()
            conn.execute(
                text(
                    "INSERT INTO agent_revision(id,tenant_id,agent_id,version,definition,"
                    "digest,created_by) VALUES (:id,:tenant,:agent,:version,"
                    "CAST(:definition AS jsonb),"
                    ":digest,:actor)"
                ),
                {
                    **params,
                    "id": revision,
                    "version": current + 1,
                    "definition": spec.model_dump_json(),
                    "digest": digest,
                },
            )
            version = conn.execute(
                text(
                    "UPDATE agent_definition SET row_version=row_version+1,"
                    "updated_at=now() WHERE tenant_id=:tenant AND id=:agent RETURNING row_version"
                ),
                params,
            ).scalar_one()
            result.update(
                agent_id=str(agent_id),
                revision_id=str(revision),
                version=current + 1,
                digest=digest,
                row_version=version,
            )
            return result

    def get_revision(self, agent_id: UUID, revision_id: UUID) -> _Object:
        """查询不可变修订，包括已注销智能体的历史。

        历史数据不代表当前可执行状态，调用必须重新解析有效发布。
        """
        with self._transaction("agent.revision", agent_id) as conn:
            agent = self._agent(conn, agent_id, Action.READ)
            row, spec = self._revision(conn, agent_id, revision_id)
            return dict(
                agent_id=str(agent_id),
                revision_id=str(revision_id),
                version=row["version"],
                digest=row["digest"],
                row_version=agent["row_version"],
                definition=spec.model_dump(mode="json"),
            )

    def validate(self, agent_id: UUID, revision_id: UUID) -> _Object:
        """复核修订内容和当前策略准入，生成没有任何审批效力的模板。

        依赖闭包、审批和发布仍需由 M04 独立执行。
        """
        with self._transaction("agent.validate", agent_id) as conn:
            agent = self._agent(conn, agent_id, Action.READ)
            _active(agent)
            row, spec = self._revision(conn, agent_id, revision_id)
            spec.check_strategy(self._registered)
            return {"valid": True, "manifest": _manifest(agent, row, spec)}

    def _checked(
        self, conn: Connection, agent: _Row, revision_id: UUID, manifest: ReleaseManifest
    ) -> tuple[_Row, RevisionSpec]:
        """在同一事务比对发布内容，防止将另一个智能体或依赖的批准复用于当前修订。

        历史版本和当前别名均需再次满足策略白名单及清单对应关系。
        """
        revision, spec = self._revision(conn, agent["id"], revision_id)
        spec.check_strategy(self._registered)
        template = _manifest(agent, revision, spec)
        if (
            manifest.tenant_id != self._scope["tenant"]
            or manifest.resource_kind != "agent"
            or manifest.resource_key != agent["agent_key"]
            or manifest.version != template["version"]
            or manifest.config != template["config"]
            or manifest.dependencies != spec.dependencies()
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "已发布内容与修订不一致")
        return revision, spec

    def _binding(self, agent: UUID, revision: UUID, release: UUID, purpose: str) -> _Object:
        """用途关联按项目固定，发布标识复用清单标识。

        当前只登记指定范围的完整绑定，灰度流量的实际决策仍由 M04 管理。
        """
        return dict(
            agent_id=str(agent),
            revision_id=str(revision),
            release_id=str(release),
            manifest_id=str(release),
            scope_type="project",
            scope_id=str(self._project),
            purpose=purpose,
            traffic_weight=100,
        )

    def bind_release(self, agent_id: UUID, data: BindRelease, key: str) -> _Object:
        """为 M04 已发布且当前生效的版本登记项目用途，绝不写权限表。

        首次绑定和增加用途都要持有智能体管理权限。旧命令回执也须复查发布状态。
        """
        with self._command("agent.bind", key, data, agent_id, Action.ADMIN) as (
            conn,
            agent,
            result,
        ):
            _active(agent)
            manifest = self._releases.resolve_active("agent", agent["agent_key"], conn=conn)
            if manifest.manifest_id != data.manifest_id:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "清单与当前发布不一致")
            self._checked(conn, agent, data.revision_id, manifest)
            if not result:
                params = {
                    **self._scope,
                    "agent": agent_id,
                    "release": data.manifest_id,
                    "revision": data.revision_id,
                    "purpose": data.purpose,
                }
                conn.execute(
                    text(
                        "INSERT INTO agent_release(id,tenant_id,agent_id,revision_id,created_by) "
                        "VALUES (:release,:tenant,:agent,:revision,:actor) ON "
                        "CONFLICT (id) DO NOTHING"
                    ),
                    params,
                )
                conn.execute(
                    text(
                        "INSERT INTO agent_scope_binding(tenant_id,project_id,"
                        "agent_id,release_id,purpose) "
                        "VALUES (:tenant,:project,:agent,:release,:purpose) ON CONFLICT DO NOTHING"
                    ),
                    params,
                )
                result.update(
                    self._binding(agent_id, data.revision_id, data.manifest_id, data.purpose)
                )
            return result

    def list_releases(self, agent_id: UUID) -> _Object:
        """在可见范围内返回历史用途，不将历史存在性当作当前有效性。

        清单无查看权限时过滤该记录，保留对已注销定义的授权查询。
        """
        with self._transaction("agent.history", agent_id) as conn:
            self._agent(conn, agent_id, Action.READ)
            rows = conn.execute(
                text(
                    "SELECT s.release_id,s.purpose,r.revision_id,v.version "
                    "FROM agent_scope_binding s JOIN agent_release r ON r.tenant_id=s.tenant_id "
                    "AND r.agent_id=s.agent_id AND r.id=s.release_id "
                    "JOIN agent_revision v ON v.tenant_id=r.tenant_id AND v.id=r.revision_id "
                    "WHERE s.tenant_id=:tenant AND s.project_id=:project AND s.agent_id=:agent "
                    "ORDER BY v.version DESC,s.purpose"
                ),
                {**self._scope, "agent": agent_id},
            ).mappings()
            return {
                "items": [
                    self._binding(agent_id, r["revision_id"], r["release_id"], r["purpose"])
                    for r in rows
                    if self._visible(conn, r["release_id"], str(r["version"]))
                ]
            }

    def resolve(self, agent_id: UUID, purpose: str, release_id: UUID | None) -> _Object:
        """将当前别名或固定标识解析为可执行的不可变修订。

        新任务只使用返回的发布标识。运行环节仍需在实际执行前复核授权。
        """
        with self._transaction("agent.resolve", agent_id) as conn:
            return self._resolve(conn, agent_id, purpose, release_id)

    def resolve_for_task(
        self, conn: Connection, access: "PgAccess", agent_id: UUID, purpose: str, release_id: UUID
    ) -> _Object:
        """供任务服务在创建事务中复核同一请求的固定发布。

        禁止使用另一主体、另一个数据库连接池或浮动别名代替已确认版本。
        拒绝由外层事务回滚后审计，保证 M04 的检查与 M09 创建之间没有提交间隙。
        """
        if access is not self._access or not isinstance(release_id, UUID):
            raise DomainError(ErrorCode.ACL_DENIED, "未绑定当前请求和发布")
        result = self._resolve(conn, agent_id, purpose, release_id)
        access.audit(
            conn,
            "agent.resolve",
            agent_id,
            allowed=True,
            reason="ALLOW",
            version=str(result["version"]),
        )
        return result

    def _resolve(
        self, conn: Connection, agent_id: UUID, purpose: str, release_id: UUID | None
    ) -> _Object:
        """在上层已有事务中解析授权、发布和用途。

        所有调用者共享同一条实时复核路径。
        """
        agent = self._agent(conn, agent_id, Action.EXECUTE)
        _active(agent)
        # 此入口会返回完整定义，执行权限不能扩大为隐式查看权限。
        self._access.authorize(conn, self._project, Action.READ, "1")
        self._access.authorize(conn, agent_id, Action.READ, str(agent["row_version"]))
        if release_id is None:
            manifest = self._releases.resolve_active("agent", agent["agent_key"], conn=conn)
            release_id = manifest.manifest_id
        else:
            manifest = self._releases.resolve_published(release_id, conn=conn)
        self._access.authorize(conn, release_id, Action.EXECUTE, manifest.version)
        revision_id = conn.execute(
            text(
                "SELECT r.revision_id FROM agent_release r "
                "JOIN agent_scope_binding s ON s.tenant_id=r.tenant_id AND "
                "s.agent_id=r.agent_id "
                "AND s.release_id=r.id WHERE r.tenant_id=:tenant AND s.project_id=:project "
                "AND r.agent_id=:agent AND s.purpose=:purpose AND r.id=:release FOR SHARE"
            ),
            {**self._scope, "agent": agent_id, "purpose": purpose, "release": release_id},
        ).scalar_one_or_none()
        if revision_id is None:
            raise DomainError(ErrorCode.ACL_DENIED, "无权使用该发布")
        row, spec = self._checked(conn, agent, revision_id, manifest)
        return {
            **self._binding(agent_id, revision_id, release_id, purpose),
            "version": row["version"],
            "digest": row["digest"],
            "definition": spec.model_dump(mode="json"),
        }

    def retire(self, agent_id: UUID, data: RetireAgent, key: str) -> _Object:
        """按定义行版本注销，阻止新运行，保留所有历史修订、引用与审计。

        当前版本不符时整条命令回滚，不覆盖其他请求新增的修订。
        """
        with self._command("agent.retire", key, data, agent_id, Action.ADMIN) as (
            conn,
            agent,
            result,
        ):
            if not result:
                _active(agent)
                row = (
                    conn.execute(
                        text(
                            "UPDATE agent_definition SET status='retired',"
                            "row_version=row_version+1,updated_at=now() WHERE tenant_id=:tenant "
                            "AND id=:agent AND row_version=:expected RETURNING *"
                        ),
                        {**self._scope, "agent": agent_id, "expected": data.expected_revision},
                    )
                    .mappings()
                    .first()
                )
                if row is None:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "定义已更新")
                result.update(_definition(row))
            return result
