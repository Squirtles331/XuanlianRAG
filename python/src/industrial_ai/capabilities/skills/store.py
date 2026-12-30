"""M19 的请求级 PostgreSQL 仓储。

把授权、行锁、命令去重、数据写入及成功审计纳入同一事务。
业务定义与 M04 关联分开，业务正文绝不进入审计或命令回执。
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from industrial_ai.capabilities.skills.contracts import (
    AppendSkill,
    CreateSkill,
    RevisionReceipt,
    SkillPage,
    SkillRevision,
    SkillSummary,
    digest,
)
from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.platform.security.contracts import Action

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


def _hidden() -> DomainError:
    """统一隐藏资源存在性。

    私有范围不匹配和对象不存在使用相同分类。
    """
    return DomainError(ErrorCode.ACL_DENIED, "无权使用该技能")


class SkillStore:
    """将可信主体及项目绑定到仓储实例。

    任何回放都需要在同一主体、项目、操作和完整请求体下进行。
    """

    def __init__(self, engine: Engine, access: "PgAccess") -> None:
        """拒绝缺少项目的调用。

        请求参数不得选择租户、项目或操作者。
        """
        if access.project_id is None:
            raise _hidden()
        self.engine = engine
        self.access = access
        self.project = access.project_id
        self.scope = {
            "tenant": access.principal.tenant_id,
            "project": self.project,
            "actor": access.principal.principal_id,
            "trace": access.trace_id,
        }

    @contextmanager
    def transaction(
        self, operation: str, resource: UUID, action: Action = Action.READ
    ) -> Iterator[Connection]:
        """在同一事务检查权限并记录结果，拒绝后单独审计。

        不将数据库参数、依赖错误、结构校验回显或业务标识写入错误消息。
        """
        try:
            with self.engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                self.access.authorize(conn, self.project, action, "1")
                yield conn
                self.access.assert_live(conn)
                self.access.audit(conn, operation, resource, allowed=True, reason="ALLOW")
            return
        except DomainError as exc:
            code = exc.code
        except IntegrityError:
            code = ErrorCode.VERSION_CONFLICT
        except (SQLAlchemyError, OSError):
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except (TypeError, ValueError, OverflowError, RecursionError):
            code = ErrorCode.MODEL_SCHEMA_INVALID
        except Exception:
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        self.access.reject(self.engine, operation, resource, code)
        detail = ErrorDetail(type="correlation_id", message=str(self.access.trace_id))
        raise DomainError(code, "技能操作未完成", [detail]) from None

    def definition(
        self, conn: Connection, identity: UUID | str, action: Action, *, write: bool = False
    ) -> SkillSummary:
        """先按受信范围取定义，再按当前版本复核资源权限。

        管理命令先锁定义行再改动，确保版本分配和停用不会交叉覆盖。
        """
        column = "id" if isinstance(identity, UUID) else "skill_key"
        lock = "FOR UPDATE" if write else "FOR SHARE"
        row = (
            conn.execute(
                text(
                    "SELECT id AS skill_id,skill_key,name,visibility,row_version,latest_revision "
                    "FROM skill_definition WHERE tenant_id=:tenant AND project_id=:project "
                    "AND (visibility='project' OR owner_id=:actor) AND "
                    + column
                    + "=:identity "
                    + lock
                ),
                {**self.scope, "identity": identity},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise _hidden()
        result = SkillSummary.model_validate(row)
        self.access.authorize(conn, result.skill_id, action, str(result.row_version))
        return result

    def revision(
        self, conn: Connection, skill: SkillSummary, identifier: UUID | str
    ) -> SkillRevision:
        """只从当前定义的历史修订中定位固定版本。

        版本号以登记的十进制文本精确比较，拒绝别名和不同形式的同值版本。
        """
        column = "id" if isinstance(identifier, UUID) else "CAST(version AS text)"
        row = (
            conn.execute(
                text(
                    "SELECT skill_id,id AS revision_id,version,digest,"
                    "manifest_id,disabled,definition AS spec "
                    "FROM skill_revision WHERE tenant_id=:tenant AND project_id=:project "
                    "AND skill_id=:skill AND " + column + "=:ref FOR SHARE"
                ),
                {**self.scope, "skill": skill.skill_id, "ref": identifier},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise _hidden()
        result = SkillRevision.model_validate({**row, "row_version": skill.row_version})
        if digest(result.spec.model_dump(mode="json")) != result.digest:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "技能修订摘要变化")
        return result

    @contextmanager
    def command(
        self, operation: str, identifier: UUID | None, key: str, data: BaseModel, action: Action
    ) -> Iterator[tuple[Connection, SkillSummary | None, dict[str, Any]]]:
        """按主体和操作串行化同一命令，返回原始回执或供新命令填写的对象。

        先检查主体和资源授权，再判断是否重放。旧请求不受行版本自增影响，
        但内容变化必须冲突。发布和停用的当前状态检查由调用方完成。
        """
        # 新建、追加、发布和停用都需要项目动作许可。即使是同键重放，
        # 也不能仅凭旧对象的写入或管理授权放大已被降为只读的项目权限。
        with self.transaction(operation, identifier or self.project, action) as conn:
            if identifier is not None and action != Action.READ:
                self.access.authorize(conn, self.project, Action.READ, "1")
            if (
                not isinstance(key, str)
                or not 1 <= len(key) <= 128
                or any(not 33 <= ord(c) <= 126 for c in key)
            ):
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "非法幂等键")
            params = {
                **self.scope,
                "op": operation,
                "key": digest(key),
                "request": digest([str(identifier), data.model_dump(mode="json")]),
            }
            lock = (
                f"{params['tenant']}/{self.project}/{params['actor']}/{operation}/{params['key']}"
            )
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:lock,0))"), {"lock": lock}
            )
            skill = (
                self.definition(conn, identifier, action, write=True)
                if identifier is not None
                else None
            )
            old = (
                conn.execute(
                    text(
                        "SELECT request_hash,response FROM skill_command WHERE tenant_id=:tenant "
                        "AND project_id=:project AND actor_id=:actor AND "
                        "operation=:op AND key_hash=:key"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
            if old is not None:
                if old["request_hash"] != params["request"]:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "命令内容与历史不同")
                # 首次创建和并发重放都只持有项目写权。此回执仅包含本人登记时的
                # 原始摘要，不查询新资源的当前状态，也不隐式发放读取权限。
                yield conn, skill, old["response"]
                return
            response: dict[str, Any] = {}
            yield conn, skill, response
            conn.execute(
                text(
                    "INSERT INTO skill_command(tenant_id,project_id,actor_id,operation,key_hash,"
                    "request_hash,skill_id,response,trace_id) VALUES "
                    "(:tenant,:project,:actor,:op,:key,:request,:skill,"
                    "CAST(:response AS jsonb),:trace)"
                ),
                {**params, "skill": UUID(response["skill_id"]), "response": json.dumps(response)},
            )

    def create(self, data: CreateSkill, key: str) -> SkillSummary:
        """登记指定范围的新定义。

        首次登记只检查项目写权限，不代为发放新资源的 ACL。
        """
        data = CreateSkill.model_validate(data)
        with self.command("skill.create", None, key, data, Action.WRITE) as (conn, _, result):
            if not result:
                item = data.model_dump()
                skill_id = uuid4()
                conn.execute(
                    text(
                        "INSERT INTO skill_definition(id,tenant_id,project_id,owner_id,skill_key,"
                        "name,visibility,trace_id) VALUES "
                        "(:id,:tenant,:project,:actor,:skill_key,:name,:visibility,:trace)"
                    ),
                    {**self.scope, "id": skill_id, **item},
                )
                self.access.audit(conn, "skill.register", skill_id, allowed=True, reason="ALLOW")
                result.update(item, skill_id=str(skill_id), row_version=1, latest_revision=0)
            return SkillSummary.model_validate(result)

    def advance(
        self, conn: Connection, skill: SkillSummary, expected: int, *, append: bool
    ) -> None:
        """在定义行锁内核实管理版本并推进。

        所有管理操作递增并发控制值，仅追加新修订时递增业务版本。
        """
        changed = conn.execute(
            text(
                "UPDATE skill_definition SET row_version=row_version+1,"
                "latest_revision=latest_revision+:delta,trace_id=:trace "
                "WHERE tenant_id=:tenant AND project_id=:project AND "
                "id=:skill AND row_version=:expected"
            ),
            {**self.scope, "skill": skill.skill_id, "delta": int(append), "expected": expected},
        )
        if changed.rowcount != 1:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "技能定义已更新")

    def append(self, identifier: UUID, data: AppendSkill, key: str) -> RevisionReceipt:
        """根据管理版本增加一条不可变草稿。

        保存草稿不执行任何工具，不改变 M04 已发布的版本。
        """
        data = AppendSkill.model_validate(data)
        with self.command("skill.append", identifier, key, data, Action.WRITE) as (
            conn,
            skill,
            result,
        ):
            if skill is None:
                raise _hidden()
            if not result:
                if any(ref.resource_key == skill.skill_key for ref in data.spec.skill_refs):
                    raise DomainError(ErrorCode.FLOW_INVALID, "不允许依赖自身")
                self.advance(conn, skill, data.expected_revision, append=True)
                version = skill.latest_revision + 1
                checksum = digest(data.spec.model_dump(mode="json"))
                revision = uuid4()
                conn.execute(
                    text(
                        "INSERT INTO skill_revision(id,tenant_id,project_id,skill_id,version,"
                        "definition,digest,created_by,trace_id) VALUES "
                        "(:id,:tenant,:project,:skill,:version,"
                        "CAST(:body AS jsonb),:digest,:actor,:trace)"
                    ),
                    {
                        **self.scope,
                        "id": revision,
                        "skill": identifier,
                        "version": version,
                        "body": data.spec.model_dump_json(),
                        "digest": checksum,
                    },
                )
                result.update(
                    skill_id=str(identifier),
                    revision_id=str(revision),
                    version=version,
                    row_version=skill.row_version + 1,
                    digest=checksum,
                    manifest_id=None,
                    disabled=False,
                )
            return RevisionReceipt.model_validate(result)

    def page(self, cursor: UUID | None, limit: int) -> SkillPage:
        """在项目、私有范围和资源授权过滤后分页。

        只遗漏明确无读取权限的对象，凭据撤销或数据库故障必须中断整页。
        """
        with self.transaction("skill.list", self.project) as conn:
            if type(limit) is not int or not 1 <= limit <= 100:
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "分页大小无效")
            if cursor is not None:
                self.definition(conn, cursor, Action.READ)
            items: list[SkillSummary] = []
            while len(items) <= limit:
                rows = (
                    conn.execute(
                        text(
                            "SELECT id AS skill_id,skill_key,name,visibility,"
                            "row_version,latest_revision "
                            "FROM skill_definition WHERE tenant_id=:tenant AND project_id=:project "
                            "AND (visibility='project' OR owner_id=:actor) "
                            "AND (CAST(:cursor AS uuid) IS NULL OR "
                            "id>:cursor) ORDER BY id LIMIT 100 FOR SHARE"
                        ),
                        {**self.scope, "cursor": cursor},
                    )
                    .mappings()
                    .all()
                )
                for row in rows:
                    item = SkillSummary.model_validate(row)
                    cursor = item.skill_id
                    try:
                        self.access.authorize(conn, cursor, Action.READ, str(item.row_version))
                    except DomainError as exc:
                        if exc.code != ErrorCode.ACL_DENIED:
                            raise
                        self.access.audit(
                            conn, "skill.filter", cursor, allowed=False, reason=exc.code.value
                        )
                        continue
                    items.append(item)
                    if len(items) > limit:
                        break
                if len(rows) < 100:
                    break
            return SkillPage(
                items=tuple(items[:limit]),
                next_cursor=items[limit - 1].skill_id if len(items) > limit else None,
            )
