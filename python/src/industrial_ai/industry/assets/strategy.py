"""共享包订阅及智能体私有策略版本。

发布新包只会产生可选版本。显式升级在短事务内检查每个受影响智能体的
独立回归，再为指定智能体追加绑定，其他智能体继续引用原版本。
"""

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import Field, model_validator
from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.contracts import (
    AssetBundle,
    AssetRevision,
    Data,
    Digest,
    Key,
    Version,
    digest,
)
from industrial_ai.industry.assets.service import AssetCatalog
from industrial_ai.platform.security.contracts import Action

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


class Subscription(Data):
    """指定智能体、联合发布、显式订阅的公共包和私有版本。

    私有资产必须完整列出，即使是回退也要以新版本提交并重新审核。
    """

    agent_id: UUID
    release_id: UUID
    bundle_id: UUID
    private: tuple[UUID, ...] = Field(max_length=64)
    expected_revision: int = Field(strict=True, ge=0, lt=2**63 - 1)

    @model_validator(mode="after")
    def distinct(self) -> "Subscription":
        """拒绝重复定义。

        后续还将按真实资产语义键查重。
        """
        if len(set(self.private)) != len(self.private):
            raise ValueError("私有引用重复")
        return self


class Consumer(Data):
    """影响分析时的消费者及其原绑定版本。

    首次订阅者版本为零，后续的升级不能改写这个快照。
    """

    agent_id: UUID
    revision: int = Field(strict=True, ge=0, lt=2**63)


class Impact(Data):
    """按当前绑定和拟订版本标识消费者矩阵。

    公开变化数量、版本与消费者编号，不向其他消费者披露私有内容。
    """

    bundle_key: Key
    version: Version
    subscribers: tuple[UUID, ...]
    matrix: tuple[Consumer, ...] = Field(min_length=1, max_length=512)
    added: tuple[UUID, ...]
    removed: tuple[UUID, ...]
    fingerprint: Digest


class OptIn(Data):
    """确认影响分析结果并指定回归证据。

    proof_id 指向已保存的证据，服务端逐项检查后才可以订阅。
    """

    proposal: Subscription
    fingerprint: Digest
    proof_id: UUID


class StrategyBinding(Data):
    """一份不可变的智能体订阅版本。

    审批和授权状态不持久化为布尔字段，读取时重新核验。
    """

    selection: OptIn
    revision: Version
    bundle_key: Key
    matrix: tuple[Consumer, ...] = Field(min_length=1, max_length=512, repr=False)


def _fingerprint(proposal: Subscription, bundle: AssetBundle, matrix: tuple[Consumer, ...]) -> str:
    """将不可变的原版本矩阵与提案及授权资产包绑定。

    回放使用批准时的参与人列表，不能使用今天的订阅者集合替代。
    """
    return digest(
        [
            proposal.model_dump(mode="json"),
            bundle.digest,
            [[str(row.agent_id), row.revision] for row in matrix],
        ]
    )


def check_layers(
    agent: UUID, public: tuple[AssetRevision, ...], private: tuple[AssetRevision, ...]
) -> None:
    """共享包不得夹带私有资产，私有层不能修改其他智能体。

    只允许明确批准的同名覆盖，授权由资产目录逐字段复核。共享包升级时
    原覆盖所指的基础版本若已变化，需要提交新的私有策略审批。
    """
    by_key = {(x.kind, x.asset.asset_key): x.revision_id for x in public}
    if any(x.asset.scope_kind == "agent" for x in public):
        raise DomainError(ErrorCode.ACL_DENIED, "共享包包含私有资源")
    seen = set()
    for item in private:
        k = (item.kind, item.asset.asset_key)
        if (
            item.kind not in {"I05", "I08", "I12"}
            or item.asset.scope_kind != "agent"
            or item.asset.scope_id != agent
            or k in seen
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "智能体策略不在授权范围")
        if k in by_key and item.content.overrides != by_key[k]:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "私有策略需要重审")
        seen.add(k)


type Review = Callable[[Connection, "PgAccess", Subscription, Action], bool]
type Regression = Callable[[Connection, "PgAccess", UUID, Digest, UUID], bool]


class StrategyService:
    """按租户及项目管理显式订阅。

    review 核验 M05 智能体归属、固定联合发布与选项完全相符，regression
    按独立智能体、影响摘要与证据号读取 M26 受信结果，缺项必须拒绝。
    """

    def __init__(self, catalog: AssetCatalog, review: Review, regression: Regression) -> None:
        """只接收组合根提供的受信端口。

        不从输入对象加载审批或注册实现。
        """
        self.catalog = catalog
        self.review = review
        self.regression = regression

    def _authorized(self, conn: Connection, s: Subscription, action: Action) -> AssetBundle:
        """验证固定发布及每个资产的访问权和依赖。

        不根据旧审批推断实时授权，回执重放同样执行。
        """
        c = self.catalog
        # 订阅写入时按旧版本做并发控制。读取时授权对象是新生成的绑定，
        # 不可将上一版的许可沿用到升级后的修订。
        version = str(
            s.expected_revision + 1 if action == Action.READ else max(1, s.expected_revision)
        )
        c.access.authorize(conn, s.agent_id, action, version)
        if self.review(conn, c.access, s, action) is not True:
            raise DomainError(ErrorCode.ACL_DENIED, "智能体与固定发布不匹配")
        bundle = c.bundle(conn, s.bundle_id)
        shared = tuple(c.resolve(conn, x) for x in bundle.spec.revisions)
        private = tuple(c.resolve(conn, x) for x in s.private)
        check_layers(s.agent_id, shared, private)
        c.access.authorize(conn, s.agent_id, action, version)
        return bundle

    def _binding(
        self, conn: Connection, agent: UUID, revision: int | None
    ) -> StrategyBinding | None:
        """精确读取历史版本或当前绑定，限定在授权项目中。

        仅内部差异计算读取元数据，对外返回前必须复查授权。
        """
        raw = conn.execute(
            text("""
            SELECT body FROM strategy_binding
            WHERE tenant_id=:tenant AND project_id=:project AND agent_id=:agent
              AND (CAST(:revision AS bigint) IS NULL OR revision=:revision)
            ORDER BY revision DESC LIMIT 1
        """),
            {**self.catalog.params, "agent": agent, "revision": revision},
        ).scalar_one_or_none()
        return StrategyBinding.model_validate(raw) if raw else None

    def _matrix(self, conn: Connection, s: Subscription) -> Impact:
        """比较当前订阅与提案，对可能受公共版本影响的智能体逐个授权。

        将现有消费者的绑定版本也纳入摘要，审批期间有任何相关变动都需
        重新分析。只改私有策略时，回归范围不扩大到其他智能体。
        """
        c = self.catalog
        bundle = self._authorized(conn, s, Action.ADMIN)
        current = self._binding(conn, s.agent_id, None)
        if (current.revision if current else 0) != s.expected_revision:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "订阅版本已变化")
        before: set[UUID] = set()
        if current:
            old = current.selection.proposal
            if current.bundle_key != bundle.spec.bundle_key:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "不能更换共享包标识")
            before.update(old.private)
            # 旧包可能因安全修复被停用。只取该项目下既有引用以便退出，
            # 不解析或恢复其执行权限，也不向未授权用户开放历史详情。
            old_version, old_refs = conn.execute(
                text("""
                SELECT version,body->'revisions' FROM asset_bundle WHERE tenant_id=:tenant
                AND project_id=:project AND id=:id
            """),
                {**c.params, "id": old.bundle_id},
            ).one()
            c.access.authorize(conn, old.bundle_id, Action.READ, str(old_version))
            before.update(UUID(x) for x in old_refs)
            for ref in old.private:
                c.resolve(conn, ref)
        after = set(bundle.spec.revisions).union(s.private)
        affected = {s.agent_id: s.expected_revision}
        if current is None or current.selection.proposal.bundle_id != s.bundle_id:
            rows = conn.execute(
                text("""
                SELECT DISTINCT ON (agent_id) agent_id,revision
                FROM strategy_binding WHERE tenant_id=:tenant AND project_id=:project
                AND bundle_key=:key ORDER BY agent_id,revision DESC LIMIT 513
            """),
                {**c.params, "key": bundle.spec.bundle_key},
            ).all()
            for agent, version in rows:
                c.access.authorize(conn, agent, Action.READ, str(version))
                affected[agent] = version
            if len(affected) > 512:
                raise DomainError(ErrorCode.PLAN_LIMIT, "消费者数量超限")
        matrix = tuple(Consumer(agent_id=a, revision=affected[a]) for a in sorted(affected))
        return Impact(
            matrix=matrix,
            bundle_key=bundle.spec.bundle_key,
            version=bundle.spec.version,
            subscribers=tuple(sorted(affected)),
            added=tuple(sorted(after - before)),
            removed=tuple(sorted(before - after)),
            fingerprint=_fingerprint(s, bundle, matrix),
        )

    def analyze(self, proposal: Subscription) -> Impact:
        """返回待审批的差异及影响矩阵。

        只读操作不创建订阅或切换版本。
        """
        with self.catalog.transaction("strategy.analyze", proposal.agent_id, Action.ADMIN) as conn:
            return self._matrix(conn, proposal)

    def current(self, agent: UUID) -> StrategyBinding | None:
        """查询本项目中该智能体当前获准的订阅，供配置端准备下一次变更。

        有权读取且从未订阅才返回空值。运行端仍须按发布中固定的修订号解析，
        管理端获取的当前版本只用于变更时的并发检查，不代替审批。
        """
        catalog = self.catalog
        with catalog.transaction("strategy.current", agent, Action.READ) as conn:
            revision = conn.scalar(
                text("""
                    SELECT max(revision) FROM strategy_binding
                    WHERE tenant_id=:tenant AND project_id=:project AND agent_id=:agent
                """),
                {**catalog.params, "agent": agent},
            )
            if revision is None:
                catalog.access.authorize(conn, agent, Action.READ, "1")
                return None
            # 仅解析实际最新修订。撤权或回归凭证失效时不能自动降回旧版。
            return self.resolve(conn, agent, revision)

    def resolve(self, conn: Connection, agent: UUID, revision: int) -> StrategyBinding:
        """运行及回放必须指定绑定版本。

        执行前重新检查实时权限、发布依赖和当前消费者的回归凭证。
        """
        if type(revision) is not int or not 1 <= revision < 2**63:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "策略修订号无效")
        binding = self._binding(conn, agent, revision)
        if (
            not binding
            or binding.revision != revision
            or binding.selection.proposal.agent_id != agent
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "策略不可见")
        data = binding.selection
        if data.proposal.expected_revision != revision - 1:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "订阅修订与请求版本不符")
        bundle = self._authorized(conn, data.proposal, Action.READ)
        revisions = {row.agent_id: row.revision for row in binding.matrix}
        if (
            len(revisions) != len(binding.matrix)
            or revisions.get(agent) != revision - 1
            or binding.bundle_key != bundle.spec.bundle_key
            or data.fingerprint != _fingerprint(data.proposal, bundle, binding.matrix)
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "订阅与已批准的回归范围不符")
        # 历史批准集合必须完整。其他绑定保留自己的独立证据，不能级联套用。
        for consumer in revisions:
            if (
                self.regression(
                    conn, self.catalog.access, consumer, data.fingerprint, data.proof_id
                )
                is not True
            ):
                raise DomainError(ErrorCode.APPROVAL_REQUIRED, "策略回归凭证已失效")
        # M26 逐项核验可能等待外部依赖。交付和重放均须沿用 M21 的
        # 实时专业审批及权限，回归报告不能代替当前资源许可。
        if self._authorized(conn, data.proposal, Action.READ) != bundle:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "回归期间订阅依据发生变化")
        return binding

    def subscribe(self, data: OptIn, key: str) -> StrategyBinding:
        """用 CAS、影响摘要和回归证据追加单一智能体订阅。

        在同一项目的订阅更新之间序列化消费者集合变动。其他智能体的版本
        不参与写操作，旧运行仍按原绑定读取。
        """
        c = self.catalog
        s = data.proposal
        with c.command("strategy.subscribe", s.agent_id, Action.ADMIN, data, key) as (conn, reply):
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:lock,0))"),
                {"lock": f"strategy/{c.tenant}/{c.project}"},
            )
            if reply:
                self._authorized(conn, s, Action.ADMIN)
                previous = self.resolve(conn, s.agent_id, reply["revision"])
                c.access.authorize(conn, s.agent_id, Action.ADMIN, str(max(1, s.expected_revision)))
                return previous
            impact = self._matrix(conn, s)
            if impact.fingerprint != data.fingerprint:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "回归范围已变化")
            for agent in impact.subscribers:
                if (
                    self.regression(conn, c.access, agent, data.fingerprint, data.proof_id)
                    is not True
                ):
                    raise DomainError(ErrorCode.APPROVAL_REQUIRED, "缺少独立回归")
            # 重新计算影响范围时也会重新解析资产包、私有修订和实际签核，
            # 防止在审批已经过期或被撤回后写入新的订阅版本。
            if self._matrix(conn, s) != impact:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "回归期间消费者范围发生变化")
            item = StrategyBinding(
                selection=data,
                revision=s.expected_revision + 1,
                bundle_key=impact.bundle_key,
                matrix=impact.matrix,
            )
            conn.execute(
                text("""
                INSERT INTO strategy_binding(tenant_id,project_id,agent_id,revision,bundle_key,
                    bundle_id,body,author_id,trace_id)
                VALUES (:tenant,:project,:agent,:revision,:bundle_key,:bundle,
                    CAST(:body AS jsonb),:actor,:trace)
            """),
                {
                    **c.params,
                    "agent": s.agent_id,
                    "revision": item.revision,
                    "bundle_key": item.bundle_key,
                    "bundle": s.bundle_id,
                    "body": item.model_dump_json(),
                },
            )
            reply["revision"] = item.revision
            return item


type Handler = Callable[[Mapping[str, Any]], Mapping[str, Any]]


def node_registrations[T](
    factory: Callable[[str, str, str, str, Handler], T],
    approved: Callable[[str, str], bool],
    skill: Handler,
    tool: Handler,
) -> tuple[T, ...]:
    """按 M07 注册 N10/N11 的固定键，未受审的处理器保持禁用。

    组合根只传入使用 M09 意图及预算的 M19/M20 适配器。每次调用仍须
    复核执行器审批，候选写入未知结果交给 M09，对异常不自动重发。
    """

    def checked(executor: str, handler: Handler) -> Handler:
        """绑定受信处理器及固定执行器键。

        不允许从工作流输入动态装载执行器。
        """

        def invoke(values: Mapping[str, Any]) -> Mapping[str, Any]:
            """阻断已撤权的处理器。

            不保存或修改运行状态。
            """
            if approved(executor, "1") is not True:
                raise DomainError(ErrorCode.NODE_DISABLED, "执行器已撤权")
            return handler(values)

        return invoke

    return tuple(
        factory(key, "1", executor, "1", checked(executor, handler))
        for key, executor, handler in (("skill", "M19.skill", skill), ("tool", "M20.tool", tool))
        if callable(handler) and approved(executor, "1") is True
    )
