"""M19 注册、固定发布和运行准入服务。

M04 持有生效版本和审批。M19 仅登记已批准清单与不可变技能的关联，
停用可以额外收紧访问，不能放宽发布端的吊销和权限限制。
"""

from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from industrial_ai.capabilities.skills.contracts import (
    RevisionReceipt,
    SkillInvocation,
    SkillRelease,
    SkillRevision,
    SkillTemplate,
)
from industrial_ai.capabilities.skills.dependencies import (
    MAX_SKILL_DEPTH,
    closure,
    require_manifest,
    template,
)
from industrial_ai.capabilities.skills.store import SkillStore
from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.platform.releases.contracts import ReleaseManifest
from industrial_ai.platform.security.contracts import Action, Principal
from industrial_ai.runtime.agent_registry.contracts import ResourceRef, RevisionSpec
from industrial_ai.runtime.agent_runtime.contracts import AgentInput, AgentResult, RunContext
from industrial_ai.runtime.agent_runtime.schema import validate_payload

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


class ReleaseReader(Protocol):
    """通过 M04 已授权端口获取固定清单。

    调用方和发布读取端必须持有同一验签主体及事务。
    """

    @property
    def principal(self) -> Principal:
        """返回发布服务当前已认证主体。

        用于拒绝错误的跨请求装配。
        """
        ...

    def resolve_active(
        self, resource_kind: str, resource_key: str, *, conn: Connection
    ) -> ReleaseManifest:
        """验证当前指针及完整发布链。

        仅在登记或恢复版本时使用。
        """
        ...

    def resolve_published(self, manifest_id: UUID, *, conn: Connection) -> ReleaseManifest:
        """核实精确版本及传递依赖。

        不接受通过其他版本的审批替换当前运行固定清单。
        """
        ...

    def resolve_dependencies(
        self, manifest_id: UUID, kinds: frozenset[str], *, conn: Connection
    ) -> tuple[ReleaseManifest, ...]:
        """仅解析指定发布直接引用的资源。

        可以取得传递闭包中的某项不表示有权直接执行该项。
        """
        ...


type Executor = Callable[[RunContext, SkillInvocation, AgentInput], AgentResult]

# 每次压栈都构建不可变副本。并发任务不会互相更改祖先路径，跨注册服务实例
# 的同步调用仍可看到同一根运行。跨进程委派另由 M09 验证实际父子关系。
type _Frame = tuple[UUID, UUID, UUID, str]
_path: ContextVar[tuple[_Frame, ...]] = ContextVar("skill_call_path", default=())


@dataclass(frozen=True, slots=True, repr=False)
class SkillPorts:
    """受信装配层提供的技能依赖。

    resolve_agent 绑定 M05 的 resolve_for_task。authorize 核对 M09 已登记的
    唯一意图、委派范围、租约、用途、预算和引用读权。方法仅接受预注册实现。
    """

    releases: ReleaseReader
    resolve_agent: Callable[[Connection, "PgAccess", UUID, str, UUID], dict[str, Any]]
    authorize: Callable[[Connection, RunContext, SkillInvocation, AgentInput], bool]
    methods: Mapping[str, Executor]


class SkillRegistry(SkillStore):
    """为每个请求单独装配，在登记层持有固定方法集合。

    无法核实智能体、依赖或权限时拒绝调用，不调度替代技能。
    """

    def __init__(self, engine: Engine, access: "PgAccess", ports: SkillPorts) -> None:
        """固定受审执行器白名单和发布读取端。

        运行期间外围映射更新不能改变本次选择。
        """
        super().__init__(engine, access)
        if ports.releases.principal is not access.principal:
            raise DomainError(ErrorCode.ACL_DENIED, "发布身份不一致")
        self._ports = ports
        self._methods = dict(ports.methods)

    def _method(self, revision: SkillRevision) -> Executor:
        """按精确业务方法键取受信执行器。

        无动态导入、脚本、模板求值或自动回退。
        """
        executor = self._methods.get(revision.spec.method)
        if not callable(executor):
            raise DomainError(ErrorCode.NODE_DISABLED, "技能方法未启用")
        return executor

    def _published(self, conn: Connection, ref: ResourceRef, *, execute: bool) -> SkillRevision:
        """回读可访问的不可变版本并核对仍有效的 M04 关联。

        调用时另取资源及清单执行权，发布前的依赖检查只取读取权。
        """
        skill = self.definition(conn, ref.resource_key, Action.READ)
        item = self.revision(conn, skill, ref.version)
        if item.manifest_id is None or item.disabled:
            raise DomainError(ErrorCode.NODE_DISABLED, "技能尚不可调用")
        if execute:
            self.access.authorize(conn, skill.skill_id, Action.EXECUTE, str(skill.row_version))
            self.access.authorize(conn, item.manifest_id, Action.EXECUTE, ref.version)
        live = self._ports.releases.resolve_published(item.manifest_id, conn=conn)
        if live.manifest_id != item.manifest_id:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "技能绑定已变化")
        require_manifest(self.scope["tenant"], template(skill.skill_key, item), live)
        self._method(item)
        return item

    def read(self, identifier: UUID, revision: UUID) -> SkillRevision:
        """按项目和技能权限读取修订，包含未发布草稿。

        历史查看权限不授予任何运行权。
        """
        with self.transaction("skill.read", identifier) as conn:
            skill = self.definition(conn, identifier, Action.READ)
            return self.revision(conn, skill, revision)

    def _validate(self, conn: Connection, name: str, item: SkillRevision) -> SkillTemplate:
        """在发布前校验已登记技能链和方法白名单。

        提示词、工具与整个传递闭包还必须通过 M04 固定版本审批。
        """
        self._method(item)
        closure(name, item, lambda ref: self._published(conn, ref, execute=False))
        return template(name, item)

    def validate(self, identifier: UUID, revision: UUID) -> SkillTemplate:
        """获取可提交 M04 审批的模板。

        此操作只读，不申请审批，不直接生成已发布对象。
        """
        with self.transaction("skill.validate", identifier) as conn:
            skill = self.definition(conn, identifier, Action.READ)
            item = self.revision(conn, skill, revision)
            return self._validate(conn, skill.skill_key, item)

    def bind(
        self,
        identifier: UUID,
        data: SkillRelease,
        key: str,
        mode: Literal["release", "rollback", "disable"],
    ) -> RevisionReceipt:
        """登记经独立审批的生效版本、回退已绑定版本或停用指定关联。

        先由 M04 完成指针选择。停用不依赖原审批仍然有效，防止撤权后无法
        收紧访问。回放只返回原结果，不允许重放旧命令覆盖后来状态。
        """
        data = SkillRelease.model_validate(data)
        if mode not in {"release", "rollback", "disable"}:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "无效发布动作")
        with self.command("skill." + mode, identifier, key, data, Action.ADMIN) as (
            conn,
            skill,
            result,
        ):
            if skill is None:
                raise DomainError(ErrorCode.ACL_DENIED, "技能不可用")
            item = self.revision(conn, skill, data.revision_id)
            if item.manifest_id != data.manifest_id and (
                item.manifest_id is not None or mode != "release"
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "清单与技能关联不符")
            disabled = mode == "disable"
            if not disabled:
                candidate = self._validate(conn, skill.skill_key, item)
                active = self._ports.releases.resolve_active("skill", skill.skill_key, conn=conn)
                if active.manifest_id != data.manifest_id:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "技能版本未生效")
                require_manifest(self.scope["tenant"], candidate, active)
            if result:
                if item.disabled != disabled or item.manifest_id != data.manifest_id:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "历史管理结果已失效")
                return RevisionReceipt.model_validate(result)
            self.advance(conn, skill, data.expected_revision, append=False)
            conn.execute(
                text(
                    "UPDATE skill_revision SET manifest_id=:manifest,disabled=:disabled "
                    "WHERE tenant_id=:tenant AND project_id=:project "
                    "AND skill_id=:skill AND id=:revision"
                ),
                {
                    **self.scope,
                    "skill": identifier,
                    "revision": item.revision_id,
                    "manifest": data.manifest_id,
                    "disabled": disabled,
                },
            )
            result.update(
                skill_id=str(identifier),
                revision_id=str(item.revision_id),
                version=item.version,
                row_version=skill.row_version + 1,
                digest=item.digest,
                manifest_id=str(data.manifest_id),
                disabled=disabled,
            )
            self.access.audit(
                conn,
                "skill.binding",
                data.manifest_id,
                allowed=True,
                reason="ALLOW",
                version=item.digest,
            )
            return RevisionReceipt.model_validate(result)

    def _authorize(self, run: RunContext, ref: ResourceRef, inp: AgentInput) -> SkillInvocation:
        """按本次运行固定版本核查智能体及全部技能依赖。

        禁止通过某个技能的间接依赖绕过智能体直接引用。已发布版本的权限、
        撤权及工作租约在执行前和返回后独立核实。
        """
        with self.transaction("skill.invoke", run.run_id) as conn:
            if (
                run.principal != self.access.principal
                or run.trace_id != self.access.trace_id
                or run.project_id != self.project
            ):
                raise DomainError(ErrorCode.ACL_DENIED, "技能运行身份不符")
            self.access.authorize(conn, self.project, Action.EXECUTE, "1")
            if datetime.now(UTC) >= run.deadline:
                raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "技能运行到期")
            agent = self._ports.resolve_agent(
                conn, self.access, run.agent_id, run.purpose, run.release_id
            )
            spec = RevisionSpec.model_validate(agent["definition"])
            if ref not in spec.skill_refs:
                raise DomainError(ErrorCode.ACL_DENIED, "技能未在本次发布中登记")
            item = self._published(conn, ref, execute=True)
            pinned = self._ports.releases.resolve_dependencies(
                run.release_id, frozenset({"skill"}), conn=conn
            )
            if not any(m.manifest_id == item.manifest_id for m in pinned):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "技能与智能体固定发布不符")
            if run.purpose not in item.spec.purposes or (
                item.spec.agent_ids and run.agent_id not in item.spec.agent_ids
            ):
                raise DomainError(ErrorCode.DELEGATION_DENIED, "技能调用范围不符")
            validate_payload(inp.payload, item.spec.input_schema)
            deps = closure(
                ref.resource_key, item, lambda child: self._published(conn, child, execute=True)
            )
            ticket = SkillInvocation(
                run_id=run.run_id, trace_id=run.trace_id, ref=ref, revision=item, dependencies=deps
            )
            if self._ports.authorize(conn, run, ticket, inp) is not True:
                raise DomainError(ErrorCode.DELEGATION_DENIED, "技能调用未授权")
            self.access.audit(
                conn,
                "skill.use",
                item.revision_id,
                allowed=True,
                reason="ALLOW",
                version=item.digest,
            )
            return ticket

    def invoke(self, run: RunContext, ref: ResourceRef, inp: AgentInput) -> AgentResult:
        """作为 M06 的 skill 端口，执行一次获准技能并检查输出。

        M09 在进入本端口之前登记意图。避免在持有业务行锁时调用执行器，
        异常后不重做动作，未知结果交给运行权威对账。
        """
        run = RunContext.model_validate(run)
        ref = ResourceRef.model_validate(ref)
        inp = AgentInput.model_validate(inp)
        frame = (run.principal.tenant_id, run.project_id, run.root_run_id, ref.resource_key)
        path = _path.get()
        if frame in path:
            raise DomainError(ErrorCode.FLOW_INVALID, "运行中的技能不能递归调用")
        if sum(entry[:3] == frame[:3] for entry in path) >= MAX_SKILL_DEPTH:
            raise DomainError(ErrorCode.PLAN_LIMIT, "技能调用深度超限")
        token = _path.set((*path, frame))
        try:
            return self._invoke_once(run, ref, inp)
        finally:
            # 授权失败、执行器异常或返回值不合规都不能让下一次独立调用继承本帧。
            _path.reset(token)

    def _invoke_once(self, run: RunContext, ref: ResourceRef, inp: AgentInput) -> AgentResult:
        """在已经受限的调用路径上只执行一次受信方法。

        返回前复核原输入、权限和固定依赖。任何失败都不能触发替代执行器。
        """
        ticket = self._authorize(run, ref, inp)
        method = self._method(ticket.revision)
        try:
            value = method(
                run, SkillInvocation.model_validate(ticket), AgentInput.model_validate(inp)
            )
            result = AgentResult.model_validate(value)
        except DomainError as exc:
            code = exc.code
        except Exception:
            code = ErrorCode.EFFECT_UNKNOWN
        else:
            current = self._authorize(run, ref, inp)
            if current.pins() != ticket.pins():
                raise DomainError(
                    ErrorCode.VERSION_CONFLICT, "技能调用期间版本发生变化", retryable=False
                )
            if result.error is not None or result.partial:
                # 部分结果的业务正文可能不满足登记结构，只保留错误及真实费用引用。
                return AgentResult(
                    error=result.error,
                    partial=result.partial,
                    usage_receipt_refs=result.usage_receipt_refs,
                    warnings=("SKILL_PARTIAL" if result.partial else "SKILL_FAILED",),
                )
            if result.structured_output is None:
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "技能缺少结构化结果")
            validate_payload(result.structured_output, ticket.revision.spec.output_schema)
            return result
        self.access.reject(self.engine, "skill.execute", ticket.revision.revision_id, code)
        detail = ErrorDetail(type="correlation_id", message=str(run.trace_id))
        raise DomainError(code, "技能执行未完成", [detail], retryable=False) from None
