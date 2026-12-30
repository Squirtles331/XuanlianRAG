"""M04 配置与发布：生命周期、依赖解析、审批、灰度、回滚与安全停用（WP-018）。

实现 M04-R01/R02 与 specs/contracts/05 的联合发布语义：
- 清单生命周期 draft→validated→approved→published→suspended/revoked；
  未通过验证（schema/能力/依赖闭包）不能审批发布，审批绑定 digest 与
  有效期，内容或依赖闭包漂移即失效。
- 发布解析**全部传递依赖**并固定为 ``pinned_closure``（含摘要）；缺失、
  循环、主版本/schema/能力不兼容、未发布/已撤销依赖一律拒绝。
- 逐 Agent 显式 opt-in 绑定；租户级共享切换不改写 Agent 绑定，未订阅
  Agent 不受影响。灰度带流量分桶、观察期、基线与回滚条件；观察期结束
  显式完成才 CAS 切换；基准回归失败自动停止分流。
- 运行级固定快照（``RunReleasePin``）：在途运行固定旧版本，不随扩量
  漂移；但版本撤销/暂停、依赖撤销与实时权限活检始终优先于固定版本。
- ConfigRevision 生命周期与 config schema 类型/能力校验、私有覆盖白名单
  与受保护字段拒绝。
- 所有失败以 ``ReleaseError``（DomainError 子类 + 冻结 ErrorCode +
  retryable + correlation_id）返回。

内存实现（本类）用于离线单测；``PgReleaseService`` 复用本类同一套规则，
把状态装载自 / 写回 PostgreSQL，并以 row_version 条件更新保证并发 CAS。
"""

import copy
import hashlib
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from industrial_ai.contracts.clock import Clock, FrozenClock, SystemClock
from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.platform.releases.config_schema import (
    ConfigIssue,
    validate_config_issues,
    validate_override_issues,
    validate_schema_issues,
)
from industrial_ai.platform.releases.contracts import (
    ActiveBinding,
    AgentBinding,
    AgentImpact,
    AuthorizationProbe,
    ConfigBinding,
    ConfigRevision,
    ConfigSchema,
    ImpactReport,
    ManifestDependency,
    PinnedDependency,
    ReleaseManifest,
    ReleaseRollout,
    ReleaseState,
    RolloutState,
    RunReleasePin,
    closure_digest,
)
from industrial_ai.platform.releases.errors import ReleaseError, SuspendedRelease

__all__ = [
    "ActiveBinding",
    "AgentBinding",
    "AgentImpact",
    "ConfigBinding",
    "ConfigRevision",
    "ConfigSchema",
    "ImpactReport",
    "ManifestDependency",
    "PinnedDependency",
    "ReleaseError",
    "ReleaseManifest",
    "ReleaseRollout",
    "ReleaseService",
    "ReleaseState",
    "RolloutState",
    "RunReleasePin",
    "closure_digest",
]


def _major_of(version: str) -> int | None:
    """解析版本字符串的主版本号；无法解析返回 None。

    参数:
        version: 语义化版本文本（如 ``1.2.3``）。
    返回:
        int | None: 主版本整数；非数字前缀返回 None（按不兼容处理）。
    """
    head = version.split(".")[0]
    return int(head) if head.isdigit() else None


class ReleaseService:
    """发布服务（内存权威实现）：生命周期、依赖闭包、灰度、回滚与在途固定。

    所有写入方法维护 ``row_version`` 乐观并发：对象每次状态变化自增，
    调用方携带的 ``expected_row_version`` 不匹配时以 ``STALE_FENCE`` 拒绝，
    绝不覆盖并发写入。PG 持久化由 ``PgReleaseService`` 复用同一套规则。
    """

    def __init__(
        self,
        authorization_probe: AuthorizationProbe | None = None,
        *,
        clock: Clock | None = None,
    ) -> None:
        """初始化内存注册表与可选的实时权限活检端口/可信时钟。

        参数:
            authorization_probe: 每次解析版本时调用的实时权限活检函数
                ``(tenant, kind, key, manifest) -> bool``；返回 False 或抛
                DomainError 即拒绝（默认 None 表示离线场景不做额外活检；
                生产装配必须注入，否则没有实时权限活检这道线）。
            clock: 服务端可信时钟；缺省 SystemClock。公开 API 的 ``now`` 参数
                只为兼容既有测试而保留：SystemClock 下传入与可信时钟不一致
                的 now 会被拒绝；FrozenClock（仅测试注入）可按调用传值方便
                控制观察期/过期时间。生产不得注入 FrozenClock。
        """
        self._manifests: dict[UUID, ReleaseManifest] = {}
        self._bindings: dict[tuple[UUID, str, str], ActiveBinding] = {}
        self._schemas: dict[tuple[UUID, str, str], ConfigSchema] = {}
        self._config_revisions: dict[UUID, ConfigRevision] = {}
        self._config_bindings: dict[tuple[UUID, str], ConfigBinding] = {}
        self._agent_bindings: dict[tuple[UUID, str, str, str], AgentBinding] = {}
        self._rollouts: dict[UUID, ReleaseRollout] = {}
        self._run_pins: dict[tuple[UUID, UUID, str, str], RunReleasePin] = {}
        self._authorization_probe = authorization_probe
        self._clock: Clock = clock if clock is not None else SystemClock()

    # ------------------------------------------------------------------
    # 类型化错误与内部校验工具
    # ------------------------------------------------------------------
    def _resolve_now(self, now: datetime | None, *, correlation_id: str | None = None) -> datetime:
        """解析服务端可信时间：拒绝外部 now 篡改审批/观察期时间门禁。

        SystemClock（生产默认）只接受 None 或恰好等于可信时钟的 now；仅当
        构造时注入 FrozenClock（测试专用）才允许按调用传值，便于控制流程。

        异常:
            ReleaseError: MODEL_SCHEMA_INVALID（now 试图覆盖服务端时钟）。
        """
        trusted = self._clock.now()
        if now is None or now == trusted:
            return trusted
        if isinstance(self._clock, FrozenClock):
            return now
        raise self._error(
            ErrorCode.MODEL_SCHEMA_INVALID,
            "不接受外部 now 覆盖服务端可信时钟；请通过构造注入可控 Clock",
            correlation_id=correlation_id,
        )

    def _check_tenant_scope(
        self,
        actual_tenant_id: UUID,
        scope: UUID | None,
        *,
        correlation_id: str | None = None,
    ) -> None:
        """校验对象归属与可信租户作用域一致；不一致按“不存在”拒绝不泄露存在性。"""
        if scope is not None and actual_tenant_id != scope:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "发布对象不存在或不在当前租户作用域",
                correlation_id=correlation_id,
            )

    def _raise_config_issues(
        self,
        issues: list[ConfigIssue],
        subject: str,
        *,
        correlation_id: str | None = None,
    ) -> None:
        """把配置校验问题转为统一 ReleaseError：受保护语义→ACL_DENIED，其余 schema。"""
        if not issues:
            return
        first_issue = issues[0]
        protected = any(issue.kind == "protected" for issue in issues)
        raise self._error(
            ErrorCode.ACL_DENIED if protected else ErrorCode.MODEL_SCHEMA_INVALID,
            f"{subject}: {first_issue.field} {first_issue.message}",
            correlation_id=correlation_id,
            details=self._issue_details(issues),
        )

    def _error(
        self,
        code: ErrorCode,
        message: str,
        *,
        correlation_id: str | None = None,
        details: list[ErrorDetail] | None = None,
        retryable: bool | None = None,
    ) -> ReleaseError:
        """构造带关联 ID 的发布错误（仅构造，不抛出；调用方 raise）。"""
        return ReleaseError(
            code,
            message,
            details=details,
            retryable=retryable,
            correlation_id=correlation_id,
        )

    @staticmethod
    def _issue_details(issues: Iterable[ConfigIssue]) -> list[ErrorDetail]:
        """将配置校验问题转换为脱敏的 DomainError 明细。"""
        return [
            ErrorDetail(type=f"{issue.kind}:{issue.field}", message=issue.message)
            for issue in issues
        ]

    def _check_live_permission(
        self, manifest: ReleaseManifest, *, correlation_id: str | None = None
    ) -> None:
        """实时权限活检：固定版本/在途运行每次解析都必须重新通过。

        探测端口抛出的 DomainError 原样传播（保留 ACL_DENIED/REVOKED 语义）；
        其他异常与返回 False 均 fail-closed 为 ACL_DENIED，不信任旧 manifest。
        """
        probe = self._authorization_probe
        if probe is None:
            return
        try:
            allowed = probe(
                manifest.tenant_id,
                manifest.resource_kind,
                manifest.resource_key,
                manifest,
            )
        except DomainError:
            raise
        except Exception as exc:
            raise self._error(
                ErrorCode.ACL_DENIED,
                "实时权限活检不可用，拒绝使用发布版本（fail-closed）",
                correlation_id=correlation_id,
            ) from exc
        if not allowed:
            raise self._error(
                ErrorCode.ACL_DENIED,
                "实时权限活检拒绝：权限已失效或已撤销",
                correlation_id=correlation_id,
            )

    def _check_dependency_compat(
        self,
        dep: ManifestDependency,
        target: ReleaseManifest,
        *,
        correlation_id: str | None = None,
    ) -> None:
        """校验单条依赖的主版本、schema 引用与所需能力是否匹配。"""
        if dep.compatible_major is not None and _major_of(target.version) != dep.compatible_major:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"依赖主版本不兼容: {dep.resource_kind}/{dep.resource_key}@{target.version}",
                correlation_id=correlation_id,
            )
        if dep.required_schema is not None and target.schema_ref != dep.required_schema:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"依赖 schema 不兼容: 期望 {dep.required_schema}，实际 {target.schema_ref}",
                correlation_id=correlation_id,
            )
        if dep.required_schema is not None and target.schema_digest is None:
            # required_schema 只能匹配“确实按声明 schema 校验并绑定摘要”的版本。
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "依赖声明 schema 但未绑定实际校验的 schema 摘要",
                correlation_id=correlation_id,
            )
        missing = sorted(set(dep.required_capabilities) - set(target.capabilities))
        if missing:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"依赖能力不兼容: 缺少 {','.join(missing)}",
                correlation_id=correlation_id,
            )

    def _collect_closure(
        self, manifest: ReleaseManifest, *, correlation_id: str | None = None
    ) -> tuple[tuple[PinnedDependency, ...], list[ReleaseManifest]]:
        """递归解析全部传递依赖并返回去重、稳定排序的固定闭包。

        顺序约定：先做环探测（避免 DRAFT 环被“未发布”掩盖），再校验
        被依赖版本的已发布状态；已撤销依赖立即以 REVOKED 拒绝。
        校验内容：版本存在性、循环、状态、主版本/schema/能力兼容、摘要完整性。
        """
        collected: dict[tuple[str, str, str], ReleaseManifest] = {}
        visiting: set[str] = set()

        def visit(node: ReleaseManifest) -> None:
            """深度优先遍历单个节点的直接依赖（内部递归）。

            参数与返回签名见本方法；事务与异常约束按既有冻结契约。
            """
            node_id = f"{node.resource_kind}/{node.resource_key}@{node.version}"
            visiting.add(node_id)
            try:
                for dep in node.dependencies:
                    target = self._find_manifest(
                        node.tenant_id, dep.resource_kind, dep.resource_key, dep.required_version
                    )
                    if target is None:
                        raise self._error(
                            ErrorCode.VERSION_CONFLICT,
                            f"依赖缺失: {dep.resource_kind}/{dep.resource_key}"
                            f"@{dep.required_version}",
                            correlation_id=correlation_id,
                        )
                    dep_id = f"{target.resource_kind}/{target.resource_key}@{target.version}"
                    if dep_id in visiting:
                        raise self._error(
                            ErrorCode.VERSION_CONFLICT,
                            f"检测到依赖循环: {dep_id}",
                            correlation_id=correlation_id,
                        )
                    if target.state == ReleaseState.REVOKED:
                        raise self._error(
                            ErrorCode.REVOKED,
                            f"依赖已撤销: {dep.resource_kind}/{dep.resource_key}"
                            f"@{dep.required_version}",
                            correlation_id=correlation_id,
                        )
                    # 先递归探测更深的环，再对当前依赖做状态/兼容校验。
                    visit(target)
                    if target.state == ReleaseState.SUSPENDED:
                        raise SuspendedRelease(correlation_id=correlation_id)
                    if target.state != ReleaseState.PUBLISHED:
                        raise self._error(
                            ErrorCode.VERSION_CONFLICT,
                            f"依赖未发布或已暂停: {dep_id}",
                            correlation_id=correlation_id,
                        )
                    self._check_dependency_compat(dep, target, correlation_id=correlation_id)
                    if target.content_digest != target.compute_digest():
                        raise self._error(
                            ErrorCode.VERSION_CONFLICT,
                            f"依赖内容摘要不一致: {dep_id}",
                            correlation_id=correlation_id,
                        )
                    self._assert_schema_binding(target, correlation_id=correlation_id)
                    collected[(target.resource_kind, target.resource_key, target.version)] = target
            finally:
                visiting.discard(node_id)

        visit(manifest)
        # 审批到期不会改变清单内容摘要。发布前重读和运行时活检都必须检查完整闭包，
        # 避免只返回直接依赖的调用方漏掉失效的间接版本。未发布的草稿仍允许先验证。
        now = self._clock.now()
        if any(
            item.state == ReleaseState.PUBLISHED
            and item.approval_expires_at is not None
            and item.approval_expires_at <= now
            for item in (manifest, *collected.values())
        ):
            raise self._error(
                ErrorCode.APPROVAL_REQUIRED,
                "发布或依赖审批已过期",
                correlation_id=correlation_id,
            )
        # 清单级 required_capabilities 必须被自身或其依赖闭包提供。
        available: set[str] = set(manifest.capabilities)
        for target in collected.values():
            available |= set(target.capabilities)
        missing_caps = sorted(set(manifest.required_capabilities) - available)
        if missing_caps:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"能力不匹配: 缺少 {','.join(missing_caps)}",
                correlation_id=correlation_id,
            )
        ordered = sorted(
            collected.values(), key=lambda m: (m.resource_kind, m.resource_key, m.version)
        )
        pinned = tuple(
            PinnedDependency(
                resource_kind=m.resource_kind,
                resource_key=m.resource_key,
                version=m.version,
                manifest_id=m.manifest_id,
                content_digest=m.content_digest,
            )
            for m in ordered
        )
        return pinned, ordered

    @staticmethod
    def _parse_schema_ref(schema_ref: str) -> tuple[str, str] | None:
        """解析 ``schema_id@version`` 引用；格式非法返回 None（按未注册拒绝）。"""
        if "@" not in schema_ref:
            return None
        schema_id, version = schema_ref.rsplit("@", 1)
        if not schema_id or not version:
            return None
        return schema_id, version

    def _schema_by_ref(self, tenant_id: UUID, schema_ref: str) -> ConfigSchema | None:
        """按同租户注册表查找 schema 引用；未注册或格式非法返回 None。"""
        parsed = self._parse_schema_ref(schema_ref)
        if parsed is None:
            return None
        return self._schemas.get((tenant_id, parsed[0], parsed[1]))

    def _assert_schema_binding(
        self, manifest: ReleaseManifest, *, correlation_id: str | None = None
    ) -> None:
        """断言清单声明的 schema_ref 已绑定同租户注册 schema 的真实摘要。

        schema_ref 非空却无 schema_digest（从未实际校验）→ 拒绝；
        注册表缺失或摘要不一致（漂移）→ 拒绝。
        """
        schema_ref = manifest.schema_ref
        if schema_ref is None:
            return
        if manifest.schema_digest is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "清单声明 schema_ref 但未绑定实际校验的 schema 摘要（需重新验证）",
                correlation_id=correlation_id,
            )
        schema = self._schema_by_ref(manifest.tenant_id, schema_ref)
        if schema is None:
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                f"清单 schema_ref 未在本租户注册: {schema_ref}",
                correlation_id=correlation_id,
            )
        if schema.compute_digest() != manifest.schema_digest:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "清单绑定的 schema 摘要与已注册 schema 不一致",
                correlation_id=correlation_id,
            )

    def _assert_manifest_live(
        self,
        manifest: ReleaseManifest,
        *,
        correlation_id: str | None = None,
        with_probe: bool = True,
    ) -> None:
        """断言清单当前可用于新运行：已发布、摘要一致、闭包一致、活检通过。

        撤销/暂停/依赖撤销是实时状态：即使被旧固定版本引用也立即拒绝。
        """
        if manifest.state == ReleaseState.REVOKED:
            raise self._error(
                ErrorCode.REVOKED,
                "版本已撤销（安全停用实时生效）",
                correlation_id=correlation_id,
            )
        if manifest.state == ReleaseState.SUSPENDED:
            raise SuspendedRelease(correlation_id=correlation_id)
        if manifest.state != ReleaseState.PUBLISHED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"版本未发布（当前状态 {manifest.state.value}）",
                correlation_id=correlation_id,
            )
        if manifest.content_digest != manifest.compute_digest():
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "清单内容摘要不一致（内容已漂移）",
                correlation_id=correlation_id,
            )
        self._assert_schema_binding(manifest, correlation_id=correlation_id)
        pinned, _deps = self._collect_closure(manifest, correlation_id=correlation_id)
        if pinned != manifest.pinned_closure or closure_digest(pinned) != manifest.closure_digest:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "依赖闭包与发布时固定的闭包不一致",
                correlation_id=correlation_id,
            )
        if with_probe:
            self._check_live_permission(manifest, correlation_id=correlation_id)

    def _find_manifest(
        self, tenant_id: UUID, resource_kind: str, resource_key: str, version: str
    ) -> ReleaseManifest | None:
        """按租户/种类/键/精确版本查找清单（同键同版本唯一）。"""
        for manifest in self._manifests.values():
            if (
                manifest.tenant_id == tenant_id
                and manifest.resource_kind == resource_kind
                and manifest.resource_key == resource_key
                and manifest.version == version
            ):
                return manifest
        return None

    def _rollout_for_key(
        self,
        key: tuple[UUID, str, str, str],
        *,
        states: tuple[RolloutState, ...] = (RolloutState.OBSERVING,),
    ) -> ReleaseRollout | None:
        """查找某 Agent×资源的指定状态灰度（最近开始的一条）。"""
        matched = [
            r
            for r in self._rollouts.values()
            if (r.tenant_id, r.agent_key, r.resource_kind, r.resource_key) == key
            and r.state in states
        ]
        if not matched:
            return None
        return max(matched, key=lambda r: r.started_at)

    @staticmethod
    def _traffic_selected(
        tenant_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        rollout_id: UUID,
        traffic_key: str,
        traffic_percent: int,
    ) -> bool:
        """确定性流量分桶：同输入始终同结论（0..99 桶 < 灰度百分比）。"""
        if traffic_percent >= 100:
            return True
        material = (
            f"{tenant_id}|{agent_key}|{resource_kind}|{resource_key}|{rollout_id}|{traffic_key}"
        )
        bucket = int(hashlib.sha256(material.encode("utf-8")).hexdigest()[:8], 16) % 100
        return bucket < traffic_percent

    # ------------------------------------------------------------------
    # 清单生命周期
    # ------------------------------------------------------------------
    def save(
        self, manifest: ReleaseManifest, *, correlation_id: str | None = None
    ) -> ReleaseManifest:
        """登记清单为草稿态并写入内容摘要（revision 不可变、撤销版本不复用）。

        同 (tenant, kind, key, version) 已存在（无论状态，含 revoked）即拒绝；
        同 manifest_id 重复登记亦拒绝。返回写入后的草稿清单。
        """
        # 边界先校验与 PG 列宽对齐（不依赖 DataError 兜底）。
        for field_name, limit in (
            ("resource_kind", 64),
            ("resource_key", 128),
            ("version", 64),
        ):
            value = getattr(manifest, field_name)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise self._error(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    f"{field_name} 必须为 1..{limit} 字符的非空字符串",
                    correlation_id=correlation_id,
                )
        if manifest.schema_ref is not None and (
            len(manifest.schema_ref) > 128 or not manifest.schema_ref.strip()
        ):
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "schema_ref 必须为 1..128 字符的非空引用",
                correlation_id=correlation_id,
            )
        if manifest.manifest_id in self._manifests:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "清单 ID 已存在",
                correlation_id=correlation_id,
            )
        existing = self._find_manifest(
            manifest.tenant_id, manifest.resource_kind, manifest.resource_key, manifest.version
        )
        if existing is not None:
            if existing.state == ReleaseState.REVOKED:
                raise self._error(
                    ErrorCode.VERSION_CONFLICT,
                    "已撤销版本不可复用（版本身份不可变）",
                    correlation_id=correlation_id,
                )
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "资源版本已存在",
                correlation_id=correlation_id,
            )
        if manifest.state != ReleaseState.DRAFT:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "登记清单的初始状态必须为 draft",
                correlation_id=correlation_id,
            )
        draft = manifest.model_copy(
            update={
                "state": ReleaseState.DRAFT,
                "row_version": 1,
                "approved_by": None,
                "approved_digest": None,
                "approved_at": None,
                "approval_expires_at": None,
                "schema_digest": None,
                "pinned_closure": (),
                "closure_digest": "",
            }
        )
        stamped = draft.model_copy(update={"content_digest": draft.compute_digest()})
        self._manifests[stamped.manifest_id] = stamped
        return stamped

    def get(
        self,
        manifest_id: UUID,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ReleaseManifest:
        """按清单 ID 读取当前状态（不存在或不在 tenant 作用域 → VERSION_CONFLICT）。

        参数/返回同 ReleaseService 同名方法；tenant_id 为可信调用方租户，
        不一致按“不存在”拒绝不泄露存在性；PG 生产门面必须绑定租户作用域。
        """
        manifest = self._manifests.get(manifest_id)
        if manifest is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT, "清单不存在", correlation_id=correlation_id
            )
        self._check_tenant_scope(manifest.tenant_id, tenant_id, correlation_id=correlation_id)
        return manifest

    def validate(
        self,
        manifest_id: UUID,
        schema_fields: set[str] | None = None,
        expected_major: int | None = None,
        *,
        schema: ConfigSchema | None = None,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ReleaseManifest:
        """验证清单：schema/config、全传递依赖闭包、兼容性与能力。

        manifest.schema_ref 非空时强制按该引用在同租户注册表取 schema 并完整
        校验（未注册/入参 schema 与声明不一致均拒绝），把 schema 摘要写入
        manifest 并纳入 content_digest 与审批绑定；schema_ref 为空时保留
        既有兼容语义（可用显式传入的已注册 schema 做校验）。
        """
        manifest = self.get(manifest_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if manifest.state not in (ReleaseState.DRAFT, ReleaseState.VALIDATED):
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"状态 {manifest.state.value} 不可验证",
                correlation_id=correlation_id,
            )
        if expected_major is not None and _major_of(manifest.version) != expected_major:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"清单主版本 {manifest.version} 与期望主版本 {expected_major} 不兼容",
                correlation_id=correlation_id,
            )
        # 1. 旧版字段存在性校验（兼容既有调用口径）。
        if schema_fields:
            missing = sorted(f for f in schema_fields if f not in manifest.config)
            if missing:
                raise self._error(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    f"配置缺失必需字段: {','.join(missing)}",
                    correlation_id=correlation_id,
                    details=[
                        ErrorDetail(type=f"missing:{name}", message="缺失必需字段")
                        for name in missing
                    ],
                )
        closure_caps: set[str] = set()
        pinned, deps = self._collect_closure(manifest, correlation_id=correlation_id)
        for dep in deps:
            closure_caps |= set(dep.capabilities)
        # 2. 决定绑定的 schema：schema_ref 优先，同租户注册表强制查找。
        bound_schema: ConfigSchema | None = None
        if manifest.schema_ref:
            if schema is not None and schema.schema_ref() != manifest.schema_ref:
                raise self._error(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "传入 schema 与 manifest.schema_ref 不一致",
                    correlation_id=correlation_id,
                )
            parsed = self._parse_schema_ref(manifest.schema_ref)
            if parsed is None:
                raise self._error(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    f"manifest.schema_ref 格式非法: {manifest.schema_ref}",
                    correlation_id=correlation_id,
                )
            bound_schema = self._schemas.get((manifest.tenant_id, parsed[0], parsed[1]))
            if bound_schema is None:
                raise self._error(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    f"manifest.schema_ref 未在本租户注册: {manifest.schema_ref}",
                    correlation_id=correlation_id,
                )
            if schema is not None and schema.compute_digest() != bound_schema.compute_digest():
                raise self._error(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "传入 schema 内容与 schema_ref 对应的注册 schema 不一致",
                    correlation_id=correlation_id,
                )
        elif schema is not None:
            registered = self._schemas.get((manifest.tenant_id, schema.schema_id, schema.version))
            if registered is None or registered.compute_digest() != schema.compute_digest():
                raise self._error(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "配置 schema 未注册或其定义与注册版本不一致",
                    correlation_id=correlation_id,
                )
            bound_schema = registered
        # 3. 完整 config schema 校验（类型/必填/枚举/范围/上限/未知字段）。
        if bound_schema is not None:
            issues = validate_config_issues(bound_schema, manifest.config)
            if issues:
                self._raise_config_issues(
                    issues,
                    f"配置不符合 schema {bound_schema.schema_ref()}",
                    correlation_id=correlation_id,
                )
            missing_caps = sorted(
                set(bound_schema.required_capabilities)
                - (set(manifest.capabilities) | closure_caps)
            )
            if missing_caps:
                raise self._error(
                    ErrorCode.VERSION_CONFLICT,
                    f"schema 所需能力不匹配: 缺少 {','.join(missing_caps)}",
                    correlation_id=correlation_id,
                )
        validated = manifest.model_copy(
            update={
                "state": ReleaseState.VALIDATED,
                "schema_digest": (
                    bound_schema.compute_digest() if bound_schema is not None else None
                ),
                "pinned_closure": pinned,
                "closure_digest": closure_digest(pinned),
                "row_version": manifest.row_version + 1,
            }
        )
        validated = validated.model_copy(update={"content_digest": validated.compute_digest()})
        self._manifests[manifest_id] = validated
        return validated

    def approve(
        self,
        manifest_id: UUID,
        approver_id: UUID,
        expires_at: datetime | None = None,
        now: datetime | None = None,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ReleaseManifest:
        """审批已通过验证的清单：绑定当前内容 digest 与有效期。

        仅 VALIDATED 可审批；审批时校验摘要完整性，随后写入 approved_digest。
        过期时间允许早于当前时刻（由发布时统一以“审批已过期”拒绝）。
        """
        now = self._resolve_now(now, correlation_id=correlation_id)
        manifest = self.get(manifest_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if manifest.state != ReleaseState.VALIDATED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "未经验证的清单不可审批",
                correlation_id=correlation_id,
            )
        if manifest.content_digest != manifest.compute_digest():
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "清单内容摘要不一致（需重新验证后再审批）",
                correlation_id=correlation_id,
            )
        approved = manifest.model_copy(
            update={
                "state": ReleaseState.APPROVED,
                "approved_by": approver_id,
                "approved_digest": manifest.content_digest,
                "approved_at": now,
                "approval_expires_at": expires_at,
                "row_version": manifest.row_version + 1,
            }
        )
        self._manifests[manifest_id] = approved
        return approved

    def publish(
        self,
        manifest_id: UUID,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ActiveBinding:
        """发布：审批有效（digest 一致+未过期）后原子 CAS 切换租户级绑定。

        expected_row_version 为 None 表示调用方不要求旧绑定版本（兼容基线）；
        给定整数时必须等于当前绑定 row_version（无绑定视为 0），否则
        STALE_FENCE 拒绝且不改写绑定或清单状态。
        """
        now = self._resolve_now(now, correlation_id=correlation_id)
        manifest = self.get(manifest_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if manifest.state != ReleaseState.APPROVED:
            raise self._error(
                ErrorCode.APPROVAL_REQUIRED, "未审批清单不能发布", correlation_id=correlation_id
            )
        # digest 以当前内容实时重算（config/dependencies/固定闭包漂移即失效）。
        if manifest.approved_digest != manifest.compute_digest():
            raise self._error(
                ErrorCode.APPROVAL_REQUIRED,
                "审批 digest 与内容不一致（内容已变更）",
                correlation_id=correlation_id,
            )
        if manifest.approval_expires_at is not None and manifest.approval_expires_at <= now:
            raise self._error(
                ErrorCode.APPROVAL_REQUIRED, "审批已过期", correlation_id=correlation_id
            )
        # 发布前重跑全传递依赖解析（依赖可能在审批后被撤销/暂停）并核对闭包。
        pinned_now, _deps = self._collect_closure(manifest, correlation_id=correlation_id)
        if (
            pinned_now != manifest.pinned_closure
            or closure_digest(pinned_now) != manifest.closure_digest
        ):
            raise self._error(
                ErrorCode.APPROVAL_REQUIRED,
                "依赖闭包已变化（审批绑定的内容漂移，需重新验证与审批）",
                correlation_id=correlation_id,
            )
        key = (manifest.tenant_id, manifest.resource_kind, manifest.resource_key)
        current = self._bindings.get(key)
        if expected_row_version is not None:
            actual = current.row_version if current else 0
            if actual != expected_row_version:
                raise self._error(
                    ErrorCode.STALE_FENCE,
                    "绑定并发冲突（CAS fence 失效）",
                    correlation_id=correlation_id,
                )
        binding = ActiveBinding(
            tenant_id=manifest.tenant_id,
            resource_kind=manifest.resource_kind,
            resource_key=manifest.resource_key,
            manifest_id=manifest.manifest_id,
            manifest_digest=manifest.content_digest,
            row_version=(current.row_version + 1) if current else 1,
        )
        self._bindings[key] = binding
        self._manifests[manifest_id] = manifest.model_copy(
            update={"state": ReleaseState.PUBLISHED, "row_version": manifest.row_version + 1}
        )
        return binding

    def resolve_active(
        self,
        tenant_id: UUID,
        resource_kind: str,
        resource_key: str,
        *,
        correlation_id: str | None = None,
    ) -> ReleaseManifest:
        """读取租户级当前活跃版本并实时校验（撤销/暂停/闭包/活检）。

        返回的 manifest 是当前权威快照；在途运行如需不随升级漂移应改用
        ``pin_for_run`` / ``resolve_for_run``。
        """
        binding = self._bindings.get((tenant_id, resource_kind, resource_key))
        if binding is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT, "无活跃绑定", correlation_id=correlation_id
            )
        manifest = self._manifests.get(binding.manifest_id)
        if manifest is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "活跃绑定指向的清单不存在",
                correlation_id=correlation_id,
            )
        if binding.manifest_digest != manifest.content_digest:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "活跃绑定摘要与清单不一致",
                correlation_id=correlation_id,
            )
        self._assert_manifest_live(manifest, correlation_id=correlation_id)
        return manifest

    def suspend(
        self,
        manifest_id: UUID,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ReleaseManifest:
        """暂停已发布清单（可显式恢复后重新进入可解析状态）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        manifest = self.get(manifest_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if manifest.state != ReleaseState.PUBLISHED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "仅已发布可暂停",
                correlation_id=correlation_id,
            )
        suspended = manifest.model_copy(
            update={
                "state": ReleaseState.SUSPENDED,
                "row_version": manifest.row_version + 1,
            }
        )
        self._manifests[manifest_id] = suspended
        return suspended

    def resume(
        self,
        manifest_id: UUID,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ReleaseManifest:
        """恢复被暂停的清单（revoked 永不可恢复；仅 SUSPENDED→PUBLISHED）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        manifest = self.get(manifest_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if manifest.state == ReleaseState.REVOKED:
            raise self._error(
                ErrorCode.REVOKED, "已撤销版本不可恢复", correlation_id=correlation_id
            )
        if manifest.state != ReleaseState.SUSPENDED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "仅已暂停清单可恢复",
                correlation_id=correlation_id,
            )
        resumed = manifest.model_copy(
            update={
                "state": ReleaseState.PUBLISHED,
                "row_version": manifest.row_version + 1,
            }
        )
        self._manifests[manifest_id] = resumed
        return resumed

    def revoke(
        self,
        manifest_id: UUID,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ReleaseManifest:
        """撤销（安全停用，实时生效、不可逆；重复撤销幂等返回）。

        撤销只改状态：已发出的绑定/在途固定引用在下次解析立即失败，绝不
        因固定版本引用而恢复权限；被撤销版本的身份也不可再次登记复用。
        """
        manifest = self.get(manifest_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if manifest.state == ReleaseState.REVOKED:
            return manifest
        revoked = manifest.model_copy(
            update={
                "state": ReleaseState.REVOKED,
                "row_version": manifest.row_version + 1,
            }
        )
        self._manifests[manifest_id] = revoked
        return revoked

    def rollback(
        self,
        tenant_id: UUID,
        resource_kind: str,
        resource_key: str,
        target_version: str,
        *,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ActiveBinding:
        """租户级回滚：仅可切到仍合法的已发布历史版本（CAS 绑定切换）。

        已撤销版本（REVOKED）不可恢复；已暂停/草稿/未审批版本不是合法目标。
        """
        _ = self._resolve_now(now, correlation_id=correlation_id)
        target = self._find_manifest(tenant_id, resource_kind, resource_key, target_version)
        if target is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "回滚目标版本不存在",
                correlation_id=correlation_id,
            )
        if target.state == ReleaseState.REVOKED:
            raise self._error(
                ErrorCode.REVOKED,
                "已撤销版本不可回滚恢复",
                correlation_id=correlation_id,
            )
        if target.state != ReleaseState.PUBLISHED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "回滚目标不是合法已发布版本",
                correlation_id=correlation_id,
            )
        self._assert_manifest_live(target, correlation_id=correlation_id)
        key = (tenant_id, resource_kind, resource_key)
        current = self._bindings.get(key)
        if expected_row_version is not None:
            actual = current.row_version if current else 0
            if actual != expected_row_version:
                raise self._error(
                    ErrorCode.STALE_FENCE,
                    "绑定并发冲突（CAS fence 失效）",
                    correlation_id=correlation_id,
                )
        binding = ActiveBinding(
            tenant_id=tenant_id,
            resource_kind=resource_kind,
            resource_key=resource_key,
            manifest_id=target.manifest_id,
            manifest_digest=target.content_digest,
            row_version=(current.row_version + 1) if current else 1,
        )
        self._bindings[key] = binding
        return binding

    def get_active_binding(
        self, tenant_id: UUID, resource_kind: str, resource_key: str
    ) -> ActiveBinding | None:
        """读取租户级活跃绑定（不存在返回 None；仅供查询/诊断）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        return self._bindings.get((tenant_id, resource_kind, resource_key))

    # ------------------------------------------------------------------
    # 逐 Agent 绑定、灰度与在途固定
    # ------------------------------------------------------------------
    def opt_in_agent(
        self,
        tenant_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        manifest_id: UUID,
        *,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> AgentBinding:
        """Agent 显式 opt-in 到指定已发布版本（共享升级默认不自动生效）。

        expected_row_version 语义与发布 CAS 一致（无绑定视为 0）；存在未结束
        灰度（OBSERVING/PAUSED）时拒绝直接改绑，必须完成或先取消灰度。
        """
        _ = self._resolve_now(now, correlation_id=correlation_id)
        if not isinstance(agent_key, str) or not agent_key.strip() or len(agent_key) > 128:
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "agent_key 必须为 1..128 字符的非空字符串",
                correlation_id=correlation_id,
            )
        manifest = self.get(manifest_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if (
            manifest.tenant_id != tenant_id
            or manifest.resource_kind != resource_kind
            or manifest.resource_key != resource_key
        ):
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "清单与 Agent 订阅的租户/资源不匹配",
                correlation_id=correlation_id,
            )
        self._assert_manifest_live(manifest, correlation_id=correlation_id)
        key = (tenant_id, agent_key, resource_kind, resource_key)
        if self._rollout_for_key(key, states=(RolloutState.OBSERVING, RolloutState.PAUSED)):
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "该 Agent 存在未结束的灰度，不能直接改绑",
                correlation_id=correlation_id,
            )
        current = self._agent_bindings.get(key)
        if expected_row_version is not None:
            actual = current.row_version if current else 0
            if actual != expected_row_version:
                raise self._error(
                    ErrorCode.STALE_FENCE,
                    "Agent 绑定并发冲突（CAS fence 失效）",
                    correlation_id=correlation_id,
                )
        binding = AgentBinding(
            tenant_id=tenant_id,
            agent_key=agent_key,
            resource_kind=resource_kind,
            resource_key=resource_key,
            manifest_id=manifest.manifest_id,
            manifest_digest=manifest.content_digest,
            row_version=(current.row_version + 1) if current else 1,
        )
        self._agent_bindings[key] = binding
        return binding

    def get_agent_binding(
        self,
        tenant_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
    ) -> AgentBinding | None:
        """读取某 Agent 的活跃绑定（未订阅返回 None）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        return self._agent_bindings.get((tenant_id, agent_key, resource_kind, resource_key))

    def start_rollout(
        self,
        manifest_id: UUID,
        agent_key: str,
        *,
        traffic_percent: int,
        observation_seconds: int,
        baseline_ref: str,
        rollback_condition: str,
        now: datetime | None = None,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ReleaseRollout:
        """为单个已订阅 Agent 启动灰度（显式流量/观察期/基准/回滚条件）。

        候选必须为已发布且实时合法；Agent 必须已有显式绑定，且当前无未结束
        灰度。观察期间 Agent 绑定保持不变（只按流量分桶路由到候选）。
        """
        now = self._resolve_now(now, correlation_id=correlation_id)
        if (
            not isinstance(traffic_percent, int)
            or isinstance(traffic_percent, bool)
            or not 1 <= traffic_percent <= 100
        ):
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "灰度 traffic_percent 必须为 1..100 的整数",
                correlation_id=correlation_id,
            )
        if (
            not isinstance(observation_seconds, int)
            or isinstance(observation_seconds, bool)
            or observation_seconds <= 0
        ):
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "灰度 observation_seconds 必须为正整数（明确观察时间）",
                correlation_id=correlation_id,
            )
        if not isinstance(agent_key, str) or not agent_key.strip() or len(agent_key) > 128:
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "灰度必须指定 1..128 字符的显式 agent_key",
                correlation_id=correlation_id,
            )
        if (
            not isinstance(baseline_ref, str)
            or not isinstance(rollback_condition, str)
            or not baseline_ref.strip()
            or not rollback_condition.strip()
        ):
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "灰度必须明确 baseline_ref 基准与 rollback_condition 回滚条件",
                correlation_id=correlation_id,
            )
        if len(baseline_ref.strip()) > 256 or len(rollback_condition.strip()) > 512:
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "baseline_ref 不得超过 256 字符，rollback_condition 不得超过 512 字符",
                correlation_id=correlation_id,
            )
        manifest = self.get(manifest_id, correlation_id=correlation_id, tenant_id=tenant_id)
        self._assert_manifest_live(manifest, correlation_id=correlation_id)
        key = (manifest.tenant_id, agent_key, manifest.resource_kind, manifest.resource_key)
        binding = self._agent_bindings.get(key)
        if binding is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "Agent 未显式订阅该资源，不能直接进入灰度",
                correlation_id=correlation_id,
            )
        if binding.manifest_id == manifest.manifest_id:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "灰度候选与 Agent 当前绑定相同",
                correlation_id=correlation_id,
            )
        if self._rollout_for_key(key, states=(RolloutState.OBSERVING, RolloutState.PAUSED)):
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "该 Agent 已有未结束的灰度",
                correlation_id=correlation_id,
            )
        started = now
        rollout = ReleaseRollout(
            tenant_id=manifest.tenant_id,
            agent_key=agent_key,
            resource_kind=manifest.resource_kind,
            resource_key=manifest.resource_key,
            manifest_id=manifest.manifest_id,
            previous_manifest_id=binding.manifest_id,
            previous_binding_row_version=binding.row_version,
            traffic_percent=traffic_percent,
            baseline_ref=baseline_ref.strip(),
            observation_seconds=observation_seconds,
            rollback_condition=rollback_condition.strip(),
            state=RolloutState.OBSERVING,
            started_at=started,
            observation_ends_at=started + timedelta(seconds=observation_seconds),
        )
        self._rollouts[rollout.rollout_id] = rollout
        return rollout

    def get_rollout(
        self,
        rollout_id: UUID,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ReleaseRollout:
        """按 ID 读取灰度记录（不存在或不在 tenant 作用域 → VERSION_CONFLICT）。

        参数与返回签名见本方法；事务与异常约束按既有冻结契约。
        """
        rollout = self._rollouts.get(rollout_id)
        if rollout is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT, "灰度记录不存在", correlation_id=correlation_id
            )
        self._check_tenant_scope(rollout.tenant_id, tenant_id, correlation_id=correlation_id)
        return rollout

    def resolve_for_agent(
        self,
        tenant_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        *,
        traffic_key: str = "",
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ReleaseManifest:
        """解析 Agent 当前有效版本：显式绑定 + 观察中灰度的确定性流量分桶。

        无显式绑定 → VERSION_CONFLICT（共享升级不会自动把 Agent 带入新版本）。
        观察期间按 ``traffic_key`` 桶决定候选与否；无论命中哪一方，都要通过
        实时状态/摘要/闭包/权限活检（撤销立即拒绝）。
        """
        _ = self._resolve_now(now, correlation_id=correlation_id)
        key = (tenant_id, agent_key, resource_kind, resource_key)
        binding = self._agent_bindings.get(key)
        if binding is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "Agent 未显式订阅该资源版本（共享升级默认不自动生效）",
                correlation_id=correlation_id,
            )
        current = self._manifests.get(binding.manifest_id)
        if current is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "Agent 绑定的清单不存在",
                correlation_id=correlation_id,
            )
        if binding.manifest_digest != current.content_digest:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "Agent 绑定摘要与清单不一致",
                correlation_id=correlation_id,
            )
        effective = current
        rollout = self._rollout_for_key(key, states=(RolloutState.OBSERVING,))
        if rollout is not None and self._traffic_selected(
            tenant_id,
            agent_key,
            resource_kind,
            resource_key,
            rollout.rollout_id,
            traffic_key,
            rollout.traffic_percent,
        ):
            candidate = self._manifests.get(rollout.manifest_id)
            if candidate is None:
                raise self._error(
                    ErrorCode.VERSION_CONFLICT,
                    "灰度候选清单不存在",
                    correlation_id=correlation_id,
                )
            effective = candidate
        self._assert_manifest_live(effective, correlation_id=correlation_id)
        return effective

    def complete_rollout(
        self,
        rollout_id: UUID,
        *,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> AgentBinding:
        """观察期满后显式完成扩量：CAS 把 Agent 绑定切换到候选版本。

        观察期未满、候选失效、Agent 绑定在灰度期间被并发修改（row_version
        或目标变化）均拒绝；失败不写绑定、不改灰度状态。观察期满后处于
        PAUSED 的灰度也可显式完成（避免操作不当只能取消）。
        """
        now = self._resolve_now(now, correlation_id=correlation_id)
        rollout = self.get_rollout(rollout_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if rollout.state not in (RolloutState.OBSERVING, RolloutState.PAUSED):
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"灰度状态 {rollout.state.value} 不可完成扩量",
                correlation_id=correlation_id,
            )
        if expected_row_version is not None and rollout.row_version != expected_row_version:
            raise self._error(
                ErrorCode.STALE_FENCE,
                "灰度并发冲突（expected_row_version 失效）",
                correlation_id=correlation_id,
            )
        if now < rollout.observation_ends_at:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "观察期未结束，禁止完成扩量",
                correlation_id=correlation_id,
            )
        candidate = self.get(
            rollout.manifest_id, correlation_id=correlation_id, tenant_id=tenant_id
        )
        self._assert_manifest_live(candidate, correlation_id=correlation_id)
        key = (rollout.tenant_id, rollout.agent_key, rollout.resource_kind, rollout.resource_key)
        binding = self._agent_bindings.get(key)
        if (
            binding is None
            or binding.manifest_id != rollout.previous_manifest_id
            or binding.row_version != rollout.previous_binding_row_version
        ):
            raise self._error(
                ErrorCode.STALE_FENCE,
                "Agent 绑定在灰度期间发生变化（CAS fence 失效）",
                correlation_id=correlation_id,
            )
        new_binding = binding.model_copy(
            update={
                "manifest_id": candidate.manifest_id,
                "manifest_digest": candidate.content_digest,
                "row_version": binding.row_version + 1,
            }
        )
        self._agent_bindings[key] = new_binding
        self._rollouts[rollout_id] = rollout.model_copy(
            update={
                "state": RolloutState.COMPLETED,
                "row_version": rollout.row_version + 1,
            }
        )
        return new_binding

    def cancel_rollout(
        self,
        rollout_id: UUID,
        *,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ReleaseRollout:
        """取消观察中/已暂停的灰度（ROLLED_BACK）：Agent 保持原绑定不变。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        _ = self._resolve_now(now, correlation_id=correlation_id)
        rollout = self.get_rollout(rollout_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if rollout.state not in (RolloutState.OBSERVING, RolloutState.PAUSED):
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"灰度状态 {rollout.state.value} 不可取消",
                correlation_id=correlation_id,
            )
        if expected_row_version is not None and rollout.row_version != expected_row_version:
            raise self._error(
                ErrorCode.STALE_FENCE,
                "灰度并发冲突（expected_row_version 失效）",
                correlation_id=correlation_id,
            )
        cancelled = rollout.model_copy(
            update={
                "state": RolloutState.ROLLED_BACK,
                "row_version": rollout.row_version + 1,
            }
        )
        self._rollouts[rollout_id] = cancelled
        return cancelled

    def pause_rollout(
        self,
        rollout_id: UUID,
        *,
        expected_row_version: int | None = None,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ReleaseRollout:
        """暂停观察中灰度：暂停期间不再向候选版本分流，Agent 保持原绑定。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        rollout = self.get_rollout(rollout_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if rollout.state != RolloutState.OBSERVING:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"灰度状态 {rollout.state.value} 不可暂停",
                correlation_id=correlation_id,
            )
        if expected_row_version is not None and rollout.row_version != expected_row_version:
            raise self._error(
                ErrorCode.STALE_FENCE,
                "灰度并发冲突（expected_row_version 失效）",
                correlation_id=correlation_id,
            )
        paused = rollout.model_copy(
            update={
                "state": RolloutState.PAUSED,
                "row_version": rollout.row_version + 1,
            }
        )
        self._rollouts[rollout_id] = paused
        return paused

    def resume_rollout(
        self,
        rollout_id: UUID,
        *,
        now: datetime | None = None,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ReleaseRollout:
        """恢复已暂停灰度（观察期已结束则拒绝，应完成或取消）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        now = self._resolve_now(now, correlation_id=correlation_id)
        rollout = self.get_rollout(rollout_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if rollout.state != RolloutState.PAUSED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"灰度状态 {rollout.state.value} 不可恢复",
                correlation_id=correlation_id,
            )
        if now >= rollout.observation_ends_at:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "观察期已结束，应完成扩量或取消灰度",
                correlation_id=correlation_id,
            )
        resumed = rollout.model_copy(
            update={
                "state": RolloutState.OBSERVING,
                "row_version": rollout.row_version + 1,
            }
        )
        self._rollouts[rollout_id] = resumed
        return resumed

    def _rollback_block_reason(self, rollout: ReleaseRollout) -> str | None:
        """检查灰度旧版本是否仍可合法回滚；不可则返回脱敏原因（不抛异常）。"""
        previous = self._manifests.get(rollout.previous_manifest_id)
        if previous is None:
            return "旧版本清单不存在（不可恢复已被物理删除的版本）"
        try:
            self._assert_manifest_live(previous)
        except DomainError as exc:
            message = getattr(exc, "message", None) or str(exc) or type(exc).__name__
            return message
        except Exception as exc:
            return f"旧版本实时校验不可用: {type(exc).__name__}"
        return None

    def report_baseline_result(
        self,
        rollout_id: UUID,
        passed: bool,
        *,
        now: datetime | None = None,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ReleaseRollout:
        """上报基线对比结果：失败自动停止扩量（AUTO_STOPPED），不再分流候选。

        失败时记录旧版本是否仍可回滚（rollback_blocked_reason，非空表示旧版本
        已撤销/暂停/删除，绝不恢复失效权限）；随后 Agent 解析回原绑定，若原
        绑定已失效则实时解析以 REVOKED/VERSION_CONFLICT 拒绝。检查旧版本的
        活检若抛 DomainError（含 ReleaseError）或其它异常，一律 fail-safe
        写 AUTO_STOPPED + blocked_reason，不外泄异常、不让候选继续分流。
        """
        _ = self._resolve_now(now, correlation_id=correlation_id)
        rollout = self.get_rollout(rollout_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if rollout.state not in (RolloutState.OBSERVING, RolloutState.PAUSED):
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"灰度状态 {rollout.state.value} 不接受基线结果",
                correlation_id=correlation_id,
            )
        if passed:
            return rollout
        blocked_reason = self._rollback_block_reason(rollout)
        stopped = rollout.model_copy(
            update={
                "state": RolloutState.AUTO_STOPPED,
                "row_version": rollout.row_version + 1,
                "rollback_blocked_reason": blocked_reason,
            }
        )
        self._rollouts[rollout_id] = stopped
        return stopped

    def rollback_agent(
        self,
        tenant_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        target_version: str,
        *,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> AgentBinding:
        """逐 Agent 回滚：仅切到合法已发布历史版本（撤销/暂停/草稿拒绝）。

        存在未结束灰度时须先取消；目标版本还需实时通过闭包与权限活检。
        """
        _ = self._resolve_now(now, correlation_id=correlation_id)
        key = (tenant_id, agent_key, resource_kind, resource_key)
        binding = self._agent_bindings.get(key)
        if binding is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "Agent 未订阅该资源，无法回滚",
                correlation_id=correlation_id,
            )
        if self._rollout_for_key(key, states=(RolloutState.OBSERVING, RolloutState.PAUSED)):
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "存在未结束的灰度，请先完成或取消灰度再回滚",
                correlation_id=correlation_id,
            )
        target = self._find_manifest(tenant_id, resource_kind, resource_key, target_version)
        if target is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "回滚目标版本不存在",
                correlation_id=correlation_id,
            )
        if target.state == ReleaseState.REVOKED:
            raise self._error(
                ErrorCode.REVOKED,
                "已撤销版本不可回滚恢复",
                correlation_id=correlation_id,
            )
        if target.state != ReleaseState.PUBLISHED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "回滚目标不是合法已发布版本",
                correlation_id=correlation_id,
            )
        self._assert_manifest_live(target, correlation_id=correlation_id)
        if expected_row_version is not None and binding.row_version != expected_row_version:
            raise self._error(
                ErrorCode.STALE_FENCE,
                "Agent 绑定并发冲突（CAS fence 失效）",
                correlation_id=correlation_id,
            )
        new_binding = AgentBinding(
            tenant_id=tenant_id,
            agent_key=agent_key,
            resource_kind=resource_kind,
            resource_key=resource_key,
            manifest_id=target.manifest_id,
            manifest_digest=target.content_digest,
            row_version=binding.row_version + 1,
        )
        self._agent_bindings[key] = new_binding
        return new_binding

    def pin_for_run(
        self,
        tenant_id: UUID,
        run_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        *,
        traffic_key: str = "",
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ReleaseManifest:
        """为运行首次固定有效版本快照（重复调用幂等返回同一固定版本）。

        固定后即使灰度扩量/Agent 改绑/共享升级，本 run 仍解析到固定版本；
        但实时撤销/暂停/依赖撤销/权限活检始终生效（不因固定而恢复权限）。
        """
        now = self._resolve_now(now, correlation_id=correlation_id)
        key = (tenant_id, run_id, resource_kind, resource_key)
        existing = self._run_pins.get(key)
        if existing is not None:
            if existing.agent_key != agent_key:
                raise self._error(
                    ErrorCode.VERSION_CONFLICT,
                    "同一运行同一资源已按其他 Agent 固定版本",
                    correlation_id=correlation_id,
                )
            pinned_manifest = self._manifests.get(existing.manifest_id)
            if pinned_manifest is None:
                raise self._error(
                    ErrorCode.VERSION_CONFLICT,
                    "运行固定版本清单不存在",
                    correlation_id=correlation_id,
                )
            if existing.manifest_digest != pinned_manifest.content_digest:
                raise self._error(
                    ErrorCode.VERSION_CONFLICT,
                    "运行固定版本摘要不一致",
                    correlation_id=correlation_id,
                )
            self._assert_manifest_live(pinned_manifest, correlation_id=correlation_id)
            return pinned_manifest
        effective = self.resolve_for_agent(
            tenant_id,
            agent_key,
            resource_kind,
            resource_key,
            traffic_key=traffic_key,
            # 外层已从可信时钟取得固定时刻。内层只需独立验证当前可用性，
            # 不能把刚读取的时刻当作客户端覆盖值再与下一次系统读数比较。
            # 否则真实时钟前进一个微秒也会拒绝首次固定。
            now=None,
            correlation_id=correlation_id,
        )
        self._run_pins[key] = RunReleasePin(
            tenant_id=tenant_id,
            run_id=run_id,
            agent_key=agent_key,
            resource_kind=resource_kind,
            resource_key=resource_key,
            manifest_id=effective.manifest_id,
            manifest_digest=effective.content_digest,
            pinned_at=now,
        )
        return effective

    def resolve_for_run(
        self,
        tenant_id: UUID,
        run_id: UUID,
        resource_kind: str,
        resource_key: str,
        *,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ReleaseManifest:
        """解析运行固定版本（不重算灰度/绑定），并执行实时安全校验。

        未固定 → VERSION_CONFLICT；固定版本被撤销/暂停或依赖被撤销 →
        立即 REVOKED/VERSION_CONFLICT（固定不等于权限永久有效）。
        """
        _ = self._resolve_now(now, correlation_id=correlation_id)
        pin = self._run_pins.get((tenant_id, run_id, resource_kind, resource_key))
        if pin is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "运行尚未固定发布版本",
                correlation_id=correlation_id,
            )
        manifest = self._manifests.get(pin.manifest_id)
        if manifest is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "运行固定版本清单不存在",
                correlation_id=correlation_id,
            )
        if pin.manifest_digest != manifest.content_digest:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "运行固定版本摘要与清单不一致",
                correlation_id=correlation_id,
            )
        self._assert_manifest_live(manifest, correlation_id=correlation_id)
        return manifest

    # ------------------------------------------------------------------
    # 独立受影响分析
    # ------------------------------------------------------------------
    def _agent_impact(
        self,
        tenant_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        manifest: ReleaseManifest,
    ) -> AgentImpact:
        """计算单个 Agent 对候选清单的独立影响结论。"""
        key = (tenant_id, agent_key, resource_kind, resource_key)
        binding = self._agent_bindings.get(key)
        if binding is None:
            return AgentImpact(agent_key=agent_key, status="unsubscribed_no_effect")
        current = self._manifests.get(binding.manifest_id)
        current_version = current.version if current is not None else None
        rollout = self._rollout_for_key(key, states=(RolloutState.OBSERVING, RolloutState.PAUSED))
        if rollout is not None and rollout.manifest_id == manifest.manifest_id:
            return AgentImpact(
                agent_key=agent_key,
                current_manifest_id=binding.manifest_id,
                current_version=current_version,
                status="rollout_in_progress",
                rollout_id=rollout.rollout_id,
            )
        if binding.manifest_id == manifest.manifest_id:
            return AgentImpact(
                agent_key=agent_key,
                current_manifest_id=binding.manifest_id,
                current_version=current_version,
                status="already_active",
            )
        return AgentImpact(
            agent_key=agent_key,
            current_manifest_id=binding.manifest_id,
            current_version=current_version,
            status="unchanged_requires_opt_in",
        )

    def _assert_candidate_analyzable(
        self, manifest: ReleaseManifest, *, correlation_id: str | None = None
    ) -> None:
        """影响分析只接受仍合法（PUBLISHED 且未撤销）的候选版本。"""
        if manifest.state == ReleaseState.REVOKED:
            raise self._error(
                ErrorCode.REVOKED, "候选版本已撤销，拒绝影响分析", correlation_id=correlation_id
            )
        if manifest.state != ReleaseState.PUBLISHED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"候选版本状态 {manifest.state.value} 非已发布，拒绝影响分析",
                correlation_id=correlation_id,
            )

    def analyze_impact(
        self, tenant_id: UUID, manifest_id: UUID, *, correlation_id: str | None = None
    ) -> ImpactReport:
        """对候选清单做逐 Agent 独立受影响分析（不产生任何绑定变更）。

        共享升级对已有绑定但未 opt-in/未进入灰度的 Agent 结论为
        ``unchanged_requires_opt_in``；未订阅 Agent 为 ``unsubscribed_no_effect``。
        候选版本非 PUBLISHED（含已撤销）时拒绝分析，避免对失效候选给出误导结论。
        """
        manifest = self.get(manifest_id, correlation_id=correlation_id, tenant_id=tenant_id)
        if manifest.tenant_id != tenant_id:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "清单不属于该租户，拒绝影响分析",
                correlation_id=correlation_id,
            )
        self._assert_candidate_analyzable(manifest, correlation_id=correlation_id)
        agents = sorted(
            binding.agent_key
            for binding in self._agent_bindings.values()
            if (
                binding.tenant_id,
                binding.resource_kind,
                binding.resource_key,
            )
            == (tenant_id, manifest.resource_kind, manifest.resource_key)
        )
        impacts = tuple(
            self._agent_impact(
                tenant_id,
                agent_key,
                manifest.resource_kind,
                manifest.resource_key,
                manifest,
            )
            for agent_key in agents
        )
        return ImpactReport(
            tenant_id=tenant_id,
            manifest_id=manifest.manifest_id,
            resource_kind=manifest.resource_kind,
            resource_key=manifest.resource_key,
            candidate_version=manifest.version,
            opt_in_required=True,
            agents=impacts,
        )

    def analyze_impact_for_agent(
        self,
        tenant_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        candidate_manifest_id: UUID,
        *,
        correlation_id: str | None = None,
    ) -> AgentImpact:
        """只针对单个 Agent 计算候选清单影响（独立于其他 Agent）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        manifest = self.get(
            candidate_manifest_id, correlation_id=correlation_id, tenant_id=tenant_id
        )
        if (
            manifest.tenant_id != tenant_id
            or manifest.resource_kind != resource_kind
            or manifest.resource_key != resource_key
        ):
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "候选清单与查询的租户/资源不匹配",
                correlation_id=correlation_id,
            )
        self._assert_candidate_analyzable(manifest, correlation_id=correlation_id)
        return self._agent_impact(tenant_id, agent_key, resource_kind, resource_key, manifest)

    # ------------------------------------------------------------------
    # ConfigSchema 与 ConfigRevision（配置 schema/草稿→验证→审批→发布）
    # ------------------------------------------------------------------
    def register_config_schema(
        self,
        tenant_id: UUID,
        schema: ConfigSchema,
        *,
        correlation_id: str | None = None,
    ) -> ConfigSchema:
        """注册不可变配置 schema（按 tenant 作用域隔离；同 id+version 同摘要幂等）。

        schema 的字段/白名单若包含受保护语义名（含大小写/变体/嵌套路径）或
        非法定义，以 ACL_DENIED / MODEL_SCHEMA_INVALID 拒绝；不同租户可各自
        注册同名同版本（互不可见、互不抢占）。
        """
        issues = validate_schema_issues(schema)
        protected = [i for i in issues if i.kind == "protected"]
        if protected:
            raise self._error(
                ErrorCode.ACL_DENIED,
                "受保护规则字段不得进入 Agent 私有覆盖白名单",
                correlation_id=correlation_id,
                details=self._issue_details(protected),
            )
        if issues:
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                f"配置 schema 定义非法: {issues[0].field} {issues[0].message}",
                correlation_id=correlation_id,
                details=self._issue_details(issues),
            )
        key = (tenant_id, schema.schema_id, schema.version)
        existing = self._schemas.get(key)
        if existing is not None:
            if existing.compute_digest() == schema.compute_digest():
                return existing
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "本租户同名同版本 schema 已注册且内容不同（schema 不可变）",
                correlation_id=correlation_id,
            )
        self._schemas[key] = schema
        return schema

    def _require_schema(
        self,
        tenant_id: UUID,
        schema_id: str,
        schema_version: str,
        *,
        correlation_id: str | None = None,
    ) -> ConfigSchema:
        """读取本租户已注册 schema；未注册（含他租户注册）则 MODEL_SCHEMA_INVALID。"""
        schema = self._schemas.get((tenant_id, schema_id, schema_version))
        if schema is None:
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                f"配置 schema 未在本租户注册: {schema_id}@{schema_version}",
                correlation_id=correlation_id,
            )
        return schema

    def save_config_revision(
        self, revision: ConfigRevision, *, correlation_id: str | None = None
    ) -> ConfigRevision:
        """登记配置 revision 草稿（不可变身份：同键同 revision 永不复用）。

        调用方传入的审批/schema 字段被忽略并清空；内容摘要现场重算。
        """
        if revision.revision_id in self._config_revisions:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "配置 revision ID 已存在",
                correlation_id=correlation_id,
            )
        for existing in self._config_revisions.values():
            if (
                existing.tenant_id == revision.tenant_id
                and existing.config_key == revision.config_key
                and existing.revision == revision.revision
            ):
                raise self._error(
                    ErrorCode.VERSION_CONFLICT,
                    "配置 revision 已存在（revision 不可变、撤销不复用）",
                    correlation_id=correlation_id,
                )
        if revision.state != ReleaseState.DRAFT:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "登记配置 revision 的初始状态必须为 draft",
                correlation_id=correlation_id,
            )
        draft = revision.model_copy(
            update={
                "state": ReleaseState.DRAFT,
                "row_version": 1,
                "schema_id": None,
                "schema_version": None,
                "schema_digest": None,
                "approved_by": None,
                "approved_digest": None,
                "approved_at": None,
                "approval_expires_at": None,
            }
        )
        stamped = draft.model_copy(update={"content_digest": draft.compute_digest()})
        self._config_revisions[stamped.revision_id] = stamped
        return stamped

    def get_config_revision(
        self,
        revision_id: UUID,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ConfigRevision:
        """按 ID 读取配置 revision（不存在或不在 tenant 作用域 → VERSION_CONFLICT）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        revision = self._config_revisions.get(revision_id)
        if revision is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "配置 revision 不存在",
                correlation_id=correlation_id,
            )
        self._check_tenant_scope(revision.tenant_id, tenant_id, correlation_id=correlation_id)
        return revision

    def validate_config_revision(
        self,
        revision_id: UUID,
        schema_id: str,
        schema_version: str,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ConfigRevision:
        """验证配置 revision：按本租户已注册 schema 做类型/必填/上限/枚举/范围。

        通过后进入 VALIDATED，写入 schema 绑定（id/version/digest）并重算摘要；
        未验证的 revision 不能审批/发布。
        """
        revision = self.get_config_revision(
            revision_id, correlation_id=correlation_id, tenant_id=tenant_id
        )
        if revision.state not in (ReleaseState.DRAFT, ReleaseState.VALIDATED):
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"配置 revision 状态 {revision.state.value} 不可验证",
                correlation_id=correlation_id,
            )
        schema = self._require_schema(
            revision.tenant_id, schema_id, schema_version, correlation_id=correlation_id
        )
        issues = validate_config_issues(schema, revision.config)
        self._raise_config_issues(
            issues,
            f"配置不符合 schema {schema.schema_ref()}",
            correlation_id=correlation_id,
        )
        validated = revision.model_copy(
            update={
                "state": ReleaseState.VALIDATED,
                "schema_id": schema.schema_id,
                "schema_version": schema.version,
                "schema_digest": schema.compute_digest(),
                "row_version": revision.row_version + 1,
            }
        )
        validated = validated.model_copy(update={"content_digest": validated.compute_digest()})
        self._config_revisions[revision_id] = validated
        return validated

    def approve_config_revision(
        self,
        revision_id: UUID,
        approver_id: UUID,
        expires_at: datetime | None = None,
        now: datetime | None = None,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ConfigRevision:
        """审批已验证的配置 revision：绑定当前 digest 与有效期。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        now = self._resolve_now(now, correlation_id=correlation_id)
        revision = self.get_config_revision(
            revision_id, correlation_id=correlation_id, tenant_id=tenant_id
        )
        if revision.state != ReleaseState.VALIDATED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "未验证的配置 revision 不可审批",
                correlation_id=correlation_id,
            )
        if revision.content_digest != revision.compute_digest():
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "配置 revision 内容摘要不一致（需重新验证）",
                correlation_id=correlation_id,
            )
        approved = revision.model_copy(
            update={
                "state": ReleaseState.APPROVED,
                "approved_by": approver_id,
                "approved_digest": revision.content_digest,
                "approved_at": now,
                "approval_expires_at": expires_at,
                "row_version": revision.row_version + 1,
            }
        )
        self._config_revisions[revision_id] = approved
        return approved

    def publish_config_revision(
        self,
        revision_id: UUID,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ConfigBinding:
        """发布已审批配置 revision：校验审批/有效期/schema 后 CAS 配置绑定。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        now = self._resolve_now(now, correlation_id=correlation_id)
        revision = self.get_config_revision(
            revision_id, correlation_id=correlation_id, tenant_id=tenant_id
        )
        if revision.state != ReleaseState.APPROVED:
            raise self._error(
                ErrorCode.APPROVAL_REQUIRED,
                "未审批的配置 revision 不能发布",
                correlation_id=correlation_id,
            )
        if revision.approved_digest != revision.compute_digest():
            raise self._error(
                ErrorCode.APPROVAL_REQUIRED,
                "审批 digest 与配置内容不一致（内容已变更）",
                correlation_id=correlation_id,
            )
        if revision.approval_expires_at is not None and revision.approval_expires_at <= now:
            raise self._error(
                ErrorCode.APPROVAL_REQUIRED,
                "配置 revision 审批已过期",
                correlation_id=correlation_id,
            )
        if revision.schema_id is None or revision.schema_version is None:
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "配置 revision 未绑定已注册 schema，需重新验证",
                correlation_id=correlation_id,
            )
        schema = self._require_schema(
            revision.tenant_id,
            revision.schema_id,
            revision.schema_version,
            correlation_id=correlation_id,
        )
        if schema.compute_digest() != revision.schema_digest:
            raise self._error(
                ErrorCode.APPROVAL_REQUIRED,
                "配置 schema 已变化，审批失效",
                correlation_id=correlation_id,
            )
        issues = validate_config_issues(schema, revision.config)
        self._raise_config_issues(issues, "配置发布前复核失败", correlation_id=correlation_id)
        key = (revision.tenant_id, revision.config_key)
        current = self._config_bindings.get(key)
        if expected_row_version is not None:
            actual = current.row_version if current else 0
            if actual != expected_row_version:
                raise self._error(
                    ErrorCode.STALE_FENCE,
                    "配置绑定并发冲突（CAS fence 失效）",
                    correlation_id=correlation_id,
                )
        binding = ConfigBinding(
            tenant_id=revision.tenant_id,
            config_key=revision.config_key,
            revision_id=revision.revision_id,
            revision_digest=revision.content_digest,
            row_version=(current.row_version + 1) if current else 1,
        )
        self._config_bindings[key] = binding
        self._config_revisions[revision_id] = revision.model_copy(
            update={
                "state": ReleaseState.PUBLISHED,
                "row_version": revision.row_version + 1,
            }
        )
        return binding

    def resolve_config(
        self,
        tenant_id: UUID,
        config_key: str,
        *,
        correlation_id: str | None = None,
    ) -> ConfigRevision:
        """解析租户当前活跃配置 revision 并实时校验状态/摘要。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        binding = self._config_bindings.get((tenant_id, config_key))
        if binding is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "无活跃配置绑定",
                correlation_id=correlation_id,
            )
        revision = self._config_revisions.get(binding.revision_id)
        if revision is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "配置绑定指向的 revision 不存在",
                correlation_id=correlation_id,
            )
        if revision.state == ReleaseState.REVOKED:
            raise self._error(
                ErrorCode.REVOKED,
                "配置 revision 已撤销（安全停用实时生效）",
                correlation_id=correlation_id,
            )
        if revision.state == ReleaseState.SUSPENDED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "配置 revision 已暂停",
                correlation_id=correlation_id,
            )
        if revision.state != ReleaseState.PUBLISHED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                f"配置 revision 未发布（当前状态 {revision.state.value}）",
                correlation_id=correlation_id,
            )
        if (
            binding.revision_digest != revision.content_digest
            or revision.content_digest != revision.compute_digest()
        ):
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "配置绑定或内容摘要不一致",
                correlation_id=correlation_id,
            )
        return revision

    def suspend_config_revision(
        self,
        revision_id: UUID,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ConfigRevision:
        """暂停已发布配置 revision（SUSPENDED → 之后仅可撤销或恢复）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        revision = self.get_config_revision(
            revision_id, correlation_id=correlation_id, tenant_id=tenant_id
        )
        if revision.state != ReleaseState.PUBLISHED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "仅已发布配置 revision 可暂停",
                correlation_id=correlation_id,
            )
        suspended = revision.model_copy(
            update={
                "state": ReleaseState.SUSPENDED,
                "row_version": revision.row_version + 1,
            }
        )
        self._config_revisions[revision_id] = suspended
        return suspended

    def resume_config_revision(
        self,
        revision_id: UUID,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ConfigRevision:
        """恢复已暂停配置 revision（revoked 不可恢复）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        revision = self.get_config_revision(
            revision_id, correlation_id=correlation_id, tenant_id=tenant_id
        )
        if revision.state == ReleaseState.REVOKED:
            raise self._error(
                ErrorCode.REVOKED,
                "已撤销配置 revision 不可恢复",
                correlation_id=correlation_id,
            )
        if revision.state != ReleaseState.SUSPENDED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "仅已暂停配置 revision 可恢复",
                correlation_id=correlation_id,
            )
        resumed = revision.model_copy(
            update={
                "state": ReleaseState.PUBLISHED,
                "row_version": revision.row_version + 1,
            }
        )
        self._config_revisions[revision_id] = resumed
        return resumed

    def revoke_config_revision(
        self,
        revision_id: UUID,
        *,
        correlation_id: str | None = None,
        tenant_id: UUID | None = None,
    ) -> ConfigRevision:
        """撤销配置 revision（实时生效、不可逆；重复撤销幂等）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        revision = self.get_config_revision(
            revision_id, correlation_id=correlation_id, tenant_id=tenant_id
        )
        if revision.state == ReleaseState.REVOKED:
            return revision
        revoked = revision.model_copy(
            update={
                "state": ReleaseState.REVOKED,
                "row_version": revision.row_version + 1,
            }
        )
        self._config_revisions[revision_id] = revoked
        return revoked

    def rollback_config(
        self,
        tenant_id: UUID,
        config_key: str,
        target_revision: int,
        *,
        expected_row_version: int | None = None,
        correlation_id: str | None = None,
    ) -> ConfigBinding:
        """配置回滚：仅允许切到仍合法（PUBLISHED）的历史 revision。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        target = None
        for revision in self._config_revisions.values():
            if (
                revision.tenant_id == tenant_id
                and revision.config_key == config_key
                and revision.revision == target_revision
            ):
                target = revision
                break
        if target is None:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "配置回滚目标 revision 不存在",
                correlation_id=correlation_id,
            )
        if target.state == ReleaseState.REVOKED:
            raise self._error(
                ErrorCode.REVOKED,
                "已撤销配置 revision 不可回滚恢复",
                correlation_id=correlation_id,
            )
        if target.state != ReleaseState.PUBLISHED:
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "配置回滚目标不是合法已发布 revision",
                correlation_id=correlation_id,
            )
        if target.content_digest != target.compute_digest():
            raise self._error(
                ErrorCode.VERSION_CONFLICT,
                "配置回滚目标摘要不一致",
                correlation_id=correlation_id,
            )
        key = (tenant_id, config_key)
        current = self._config_bindings.get(key)
        if expected_row_version is not None:
            actual = current.row_version if current else 0
            if actual != expected_row_version:
                raise self._error(
                    ErrorCode.STALE_FENCE,
                    "配置绑定并发冲突（CAS fence 失效）",
                    correlation_id=correlation_id,
                )
        binding = ConfigBinding(
            tenant_id=tenant_id,
            config_key=config_key,
            revision_id=target.revision_id,
            revision_digest=target.content_digest,
            row_version=(current.row_version + 1) if current else 1,
        )
        self._config_bindings[key] = binding
        return binding

    def validate_local_overrides(
        self,
        tenant_id: UUID,
        schema_id: str,
        schema_version: str,
        overrides: Mapping[str, Any],
        *,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        """校验并返回 Agent 私有覆盖：受保护字段/非白名单 ACL_DENIED，值错拒绝。

        参数:
            tenant_id: 调用方可信租户（schema 按租户隔离获取）。
            schema_id/schema_version: 本租户已注册 schema 的标识。
            overrides: 私有覆盖键值（允许部分顶层字段，嵌套 object/array 拒绝）。
        返回:
            dict[str, Any]: 通过校验的深拷贝覆盖副本（原对象不被修改）。
        """
        schema = self._require_schema(
            tenant_id, schema_id, schema_version, correlation_id=correlation_id
        )
        if not isinstance(overrides, Mapping):
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "局部覆盖必须为键值映射",
                correlation_id=correlation_id,
            )
        issues = validate_override_issues(schema, overrides)
        denied = [i for i in issues if i.kind in ("protected", "not_whitelisted")]
        if denied:
            raise self._error(
                ErrorCode.ACL_DENIED,
                f"局部配置覆盖被拒绝: {denied[0].field} {denied[0].message}",
                correlation_id=correlation_id,
                details=self._issue_details(denied),
            )
        if issues:
            raise self._error(
                ErrorCode.MODEL_SCHEMA_INVALID,
                f"局部配置覆盖取值不符合 schema: {issues[0].field} {issues[0].message}",
                correlation_id=correlation_id,
                details=self._issue_details(issues),
            )
        return copy.deepcopy(dict(overrides))

    def apply_local_overrides(
        self,
        tenant_id: UUID,
        schema_id: str,
        schema_version: str,
        base_config: Mapping[str, Any],
        overrides: Mapping[str, Any],
        *,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        """合并 Agent 私有覆盖到基线配置并整体复核（返回新 dict，不改入参）。

        基线配置与合并结果都必须满足本租户已注册 schema（含递归受保护语义
        检查）；受保护字段或非白名单字段由 ``validate_local_overrides`` 以
        ACL_DENIED 拒绝，值不合规则拒绝。
        """
        schema = self._require_schema(
            tenant_id, schema_id, schema_version, correlation_id=correlation_id
        )
        base_issues = validate_config_issues(schema, base_config)
        self._raise_config_issues(
            base_issues, "基线配置不符合 schema", correlation_id=correlation_id
        )
        checked = self.validate_local_overrides(
            tenant_id, schema_id, schema_version, overrides, correlation_id=correlation_id
        )
        merged = copy.deepcopy(dict(base_config))
        merged.update(checked)
        merged_issues = validate_config_issues(schema, merged)
        self._raise_config_issues(
            merged_issues, "合并后配置不符合 schema", correlation_id=correlation_id
        )
        return merged
