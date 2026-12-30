"""资料空间的授权、事务和命令回执。

同一请求只使用一份可信身份。每个共享决定均与当前项目和 M01 再次取交，
新增空间或发布知识不会在 M01 中赋予任何新权限。
"""

import hashlib
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import Connection, Engine, RowMapping, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.outbox import OutboxRelay
from industrial_ai.knowledge.catalog.contracts import (
    Binding,
    CreateSpace,
    KnowledgeSpace,
    ScopeKind,
    ShareSpace,
    SpacePage,
)
from industrial_ai.platform.security.contracts import Action

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess

# 端口在当前事务复核同租户同项目、目标主体资格和共享批准。
# 返回批准标识，撤销、失效或范围不符时返回空值，不能缓存旧批准。
type ShareCheck = Callable[[Connection, UUID, KnowledgeSpace, UUID], UUID | None]
type AgentVersion = Callable[[Connection, UUID, "PgAccess"], int]


def denied() -> DomainError:
    """统一不存在和无权限的响应。

    避免借错误码检查其他租户或私有空间是否存在。
    """
    return DomainError(ErrorCode.ACL_DENIED, "无权使用资料")


def check_revision(current: int, expected: int) -> None:
    """持锁后检验预期修订号。

    仅允许新命令基于当前版本写入，幂等重放在此之前单独核查。
    """
    if current != expected:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "资料修订已变更")


@dataclass
class _Command:
    """事务内的命令上下文。

    已登记的命令只定位当前资源，绝不在未重新授权时返回历史正文。
    """

    conn: Connection
    params: dict[str, Any]
    previous: RowMapping | None

    def save(self, resource: UUID, revision: int, version: UUID | None = None) -> None:
        """在同一事务保存唯一回执及待投递事件。

        投影消息只携带引用的摘要。消费者必须回查当前状态和墓碑。
        """
        params = {
            **self.params,
            "id": uuid4(),
            "resource": resource,
            "revision": revision,
            "version": version,
        }
        self.conn.execute(
            text("""
            INSERT INTO knowledge_command
            (id,tenant_id,project_id,actor_id,trace_id,operation,key_hash,request_hash,
             resource_id,revision,version_id)
            VALUES (:id,:tenant,:project,:actor,:trace,:op,:key,:request,
                    :resource,:revision,:version)
        """),
            params,
        )
        # 会话仅借用当前连接，业务事务退出时统一提交或回滚。
        with Session(bind=self.conn, join_transaction_mode="rollback_only") as session:
            OutboxRelay.enqueue(
                session,
                params["tenant"],
                str(params["id"]),
                "knowledge_space" if version is None else "document",
                resource,
                revision,
                params["op"],
                {"resource": str(resource), "version": str(version), "revision": revision},
                "knowledge",
            )
            session.commit()


class Spaces:
    """以当前项目为上界的空间命令和授权查询。

    独立签发的项目、空间、智能体以及文档权限分别校验。公共范围也不隐含可读。
    """

    def __init__(
        self,
        engine: Engine,
        access: "PgAccess",
        share_check: ShareCheck | None,
        agent_version: AgentVersion | None,
    ) -> None:
        """绑定已验签的主体和项目。

        共享服务缺失时仍允许所有者撤回已有共享，禁止发放或使用共享。
        """
        if access.project_id is None:
            raise denied()
        self._engine = engine
        self._access = access
        self._share_check = share_check
        self._agent_version = agent_version
        self._project = access.project_id
        self._tenant = access.principal.tenant_id
        self._actor = access.principal.principal_id
        self._scope = dict(
            tenant=self._tenant, project=self._project, actor=self._actor, trace=access.trace_id
        )

    @contextmanager
    def _transaction(self, operation: str, ref: UUID, action: Action) -> Iterator[Connection]:
        """限制锁等待并复核凭据与项目权限。

        成功审计必须和状态同事务。拒绝审计在回滚后单独落库，禁止记录原始异常。
        """
        try:
            with self._engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                self._access.authorize(conn, self._project, action, "1")
                yield conn
                self._access.authorize(conn, self._project, action, "1")
                self._access.audit(conn, operation, ref, allowed=True, reason="ALLOW")
            return
        except DomainError as exc:
            code = exc.code
        except IntegrityError:
            code = ErrorCode.VERSION_CONFLICT
        except (SQLAlchemyError, OSError, TimeoutError):
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except (ValueError, TypeError, OverflowError):
            code = ErrorCode.MODEL_SCHEMA_INVALID
        self._access.reject(self._engine, operation, ref, code)
        raise DomainError(code, "知识目录操作未完成") from None

    @contextmanager
    def _command(
        self, op: str, ref: UUID, action: Action, data: BaseModel, key: str
    ) -> Iterator[_Command]:
        """按主体和操作串行化重复提交。

        锁只用于排队。完整唯一键和包含目标的命令摘要裁决冲突，失败可带原键重试。
        """
        with self._transaction(op, ref, action) as conn:
            if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,128}", key):
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "非法幂等键")
            key_hash = hashlib.sha256(key.encode()).hexdigest()
            digest = hashlib.sha256(ref.bytes + data.model_dump_json().encode()).hexdigest()
            params = {**self._scope, "op": op, "key": key_hash, "request": digest}
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))"),
                {"scope": f"kb/{self._tenant}/{self._project}/{self._actor}/{op}/{key_hash}"},
            )
            old = (
                conn.execute(
                    text("""
                SELECT resource_id,version_id,revision,request_hash FROM knowledge_command
                WHERE tenant_id=:tenant AND project_id=:project AND actor_id=:actor
                AND operation=:op AND key_hash=:key
            """),
                    params,
                )
                .mappings()
                .first()
            )
            if old is not None and old["request_hash"] != digest:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "幂等请求不一致")
            yield _Command(conn, params, old)

    def _approval(self, conn: Connection, space: KnowledgeSpace, subject: UUID) -> UUID:
        """按确切空间和目标主体复核授权服务。

        只有可信服务返回有效引用才能授权，不接收调用方自报的批准状态。
        """
        if self._share_check is None:
            raise denied()
        approval = self._share_check(conn, self._tenant, space, subject)
        if not isinstance(approval, UUID) or not approval.int:
            raise denied()
        return approval

    def _agent(self, conn: Connection, agent_id: UUID) -> None:
        """通过注册表验证引用和实时状态。

        M01 的普通资源编号不能充当智能体身份证明。端口缺失时拒绝绑定或访问。
        """
        if self._agent_version is None:
            raise denied()
        version = self._agent_version(conn, agent_id, self._access)
        if type(version) is not int or version < 1:
            raise denied()
        self._access.authorize(conn, agent_id, Action.READ, str(version))

    def _space(
        self, conn: Connection, ref: UUID, action: Action, *, lock: bool = False
    ) -> KnowledgeSpace:
        """同租户同项目内读取空间，按主体复查共享、智能体范围和空间权限。

        非所有者仅可读获批共享的已发布资料，不能写入、代授权或发布。
        """
        row = (
            conn.execute(
                text(
                    """
            SELECT id AS space_id,project_id,name,kind,agent_id,owner_id,revision
            FROM knowledge_space WHERE tenant_id=:tenant AND project_id=:project AND id=:space
        """
                    + (" FOR UPDATE" if lock else " FOR SHARE")
                ),
                {**self._scope, "space": ref},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise denied()
        space = KnowledgeSpace.model_validate(dict(row))
        self._access.authorize(conn, ref, action, str(space.revision))
        if space.agent_id is not None:
            self._agent(conn, space.agent_id)
        if space.owner_id != self._actor:
            if action != Action.READ:
                raise denied()
            binding = (
                conn.execute(
                    text("""
                SELECT active,approval_id FROM knowledge_binding
                WHERE tenant_id=:tenant AND project_id=:project AND space_id=:space
                AND subject_id=:actor ORDER BY revision DESC LIMIT 1
            """),
                    {**self._scope, "space": ref},
                )
                .mappings()
                .first()
            )
            if (
                binding is None
                or not binding["active"]
                or self._approval(conn, space, self._actor) != binding["approval_id"]
            ):
                raise denied()
        return space

    def create(self, data: CreateSpace, key: str) -> KnowledgeSpace:
        """登记由当前主体拥有的空间，使用可信项目绑定。

        企业与公共目录额外要求管理权限。空间授权交由 M01 独立管理。
        """
        action = (
            Action.ADMIN if data.kind in (ScopeKind.ENTERPRISE, ScopeKind.PUBLIC) else Action.WRITE
        )
        with self._command("knowledge.create", self._project, action, data, key) as cmd:
            if data.agent_id is not None:
                self._agent(cmd.conn, data.agent_id)
            if cmd.previous is not None:
                return self._space(cmd.conn, cmd.previous["resource_id"], Action.READ)
            ref = uuid4()
            cmd.conn.execute(
                text("""
                INSERT INTO knowledge_space(id,tenant_id,project_id,owner_id,trace_id,
                   name,kind,agent_id) VALUES(:id,:tenant,:project,:actor,:trace,:name,:kind,:agent)
            """),
                {
                    **self._scope,
                    "id": ref,
                    "kind": data.kind.value,
                    "name": data.name,
                    "agent": data.agent_id,
                },
            )
            cmd.save(ref, 1)
            return KnowledgeSpace(
                space_id=ref,
                project_id=self._project,
                owner_id=self._actor,
                revision=1,
                **data.model_dump(),
            )

    def bind(self, space_id: UUID, data: ShareSpace, key: str) -> Binding:
        """按空间修订追加共享决定，撤销只依赖仍有效的管理权限。

        禁止自授。旧的批准标识即使仍被下游保存也不能覆盖较新的撤销决定。
        """
        with self._command("knowledge.bind", space_id, Action.ADMIN, data, key) as cmd:
            space = self._space(cmd.conn, space_id, Action.ADMIN, lock=True)
            if data.subject_id == self._actor:
                raise denied()
            if cmd.previous is not None:
                revision = cmd.previous["revision"]
                check_revision(space.revision, revision)
                if data.active:
                    stored = cmd.conn.scalar(
                        text("""
                        SELECT approval_id FROM knowledge_binding WHERE tenant_id=:tenant
                        AND project_id=:project AND space_id=:space AND revision=:revision
                    """),
                        {**self._scope, "space": space_id, "revision": revision},
                    )
                    if self._approval(cmd.conn, space, data.subject_id) != stored:
                        raise denied()
            else:
                check_revision(space.revision, data.expected_revision)
                revision = space.revision + 1
                approval = self._approval(cmd.conn, space, data.subject_id) if data.active else None
                params = {
                    **self._scope,
                    "space": space_id,
                    "revision": revision,
                    "approval": approval,
                    "subject": data.subject_id,
                    "active": data.active,
                    "id": uuid4(),
                }
                cmd.conn.execute(
                    text("""
                    INSERT INTO knowledge_binding(id,tenant_id,project_id,space_id,subject_id,
                        actor_id,trace_id,revision,active,approval_id)
                    VALUES(:id,:tenant,:project,:space,:subject,:actor,:trace,
                        :revision,:active,:approval)
                """),
                    params,
                )
                cmd.conn.execute(
                    text("""
                    UPDATE knowledge_space SET revision=:revision,trace_id=:trace
                    WHERE tenant_id=:tenant AND project_id=:project AND id=:space
                """),
                    params,
                )
                cmd.save(space_id, revision)
            return Binding(
                space_id=space_id, subject_id=data.subject_id, active=data.active, revision=revision
            )

    def list_spaces(self, cursor: UUID | None = None, limit: int = 20) -> SpacePage:
        """按稳定键分页，在实际可见项目中计算是否还有下一页。

        分批遍历拒绝项，禁止通过未授权记录的 ID 或原始计数暴露目录内容。
        """
        if type(limit) is not int or not 1 <= limit <= 100:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "分页范围无效")
        items: list[KnowledgeSpace] = []
        with self._transaction("knowledge.list", self._project, Action.READ) as conn:
            after = cursor or UUID(int=0)
            while True:
                ids = conn.scalars(
                    text("""
                    SELECT id FROM knowledge_space s WHERE tenant_id=:tenant AND project_id=:project
                    AND id>:after AND (owner_id=:actor OR EXISTS (
                        SELECT 1 FROM knowledge_binding b WHERE b.tenant_id=:tenant
                        AND b.project_id=:project AND b.space_id=s.id AND b.subject_id=:actor
                    )) ORDER BY id LIMIT 100
                """),
                    {**self._scope, "after": after},
                ).all()
                for ref in ids:
                    try:
                        space = self._space(conn, ref, Action.READ)
                    except DomainError as exc:
                        if exc.code != ErrorCode.ACL_DENIED:
                            raise
                        continue
                    if len(items) == limit:
                        return SpacePage(items=items, next_cursor=items[-1].space_id)
                    items.append(space)
                if len(ids) < 100:
                    return SpacePage(items=items, next_cursor=None)
                after = ids[-1]
