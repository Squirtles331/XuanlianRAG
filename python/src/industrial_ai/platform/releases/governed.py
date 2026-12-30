"""M04 受 M01 保护的请求入口，供业务组合根装配。

沿用发布引擎既有清单规则和 PostgreSQL 快照、锁、CAS 写回机制。
所有外部传入的标识都只是查询条件，操作人、租户和权限以可信身份为准。
"""

from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Connection, Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.contracts import (
    ActiveBinding,
    AgentBinding,
    ConfigBinding,
    ConfigRevision,
    ConfigSchema,
    ReleaseManifest,
    ReleaseRollout,
)
from industrial_ai.platform.releases.errors import ReleaseError, SuspendedRelease
from industrial_ai.platform.releases.pg_store import _flush_state, _load_state, _take_snapshot
from industrial_ai.platform.releases.service import ReleaseService
from industrial_ai.platform.security.contracts import Action, Principal
from industrial_ai.platform.security.pg_access import PgAccess

type _Target = ReleaseManifest | ConfigRevision | ConfigSchema
type _Select = Callable[[ReleaseService], _Target | None]


def _approval(target: ReleaseManifest | ConfigRevision, digest: str, expiry: datetime) -> None:
    """审批必须指向操作人已查看的同一份内容，并明确授权期限。

    禁止客户端提供审批人或覆盖服务端时间。
    """
    if (
        target.content_digest != digest
        or not isinstance(expiry, datetime)
        or expiry.tzinfo is None
        or expiry <= datetime.now(UTC)
    ):
        raise ReleaseError(ErrorCode.APPROVAL_REQUIRED, "审批摘要不一致或期限无效")


def _expected(value: int) -> int:
    """拒绝没有明确期望行版本的绑定变更。

    首次绑定的期望版本是零，不能利用旧的离线兼容默认值跳过 CAS。
    """
    if type(value) is not int or value < 0:
        raise ReleaseError(ErrorCode.STALE_FENCE, "需要非负整数的绑定版本")
    return value


class GovernedReleases:
    """每个请求单独装配的发布服务，不接受可空的权限探针。

    调用者不得复用其他人的上下文。查询在给定连接中运行时，由上层拥有事务，
    上层回滚业务后记录拒绝事件，避免嵌套事务重新获取同一批行锁。
    """

    def __init__(self, engine: Engine, access: PgAccess) -> None:
        """绑定既有 M01 可信身份及同一授权数据库。

        不接受离线授权回调或由请求自报的 Principal。
        """
        if not isinstance(access, PgAccess) or not isinstance(engine, Engine):
            raise ReleaseError(ErrorCode.AUTH_INVALID, "缺少可信身份或授权存储")
        self._engine = engine
        self._access = access
        self._tenant = access.principal.tenant_id

    @property
    def principal(self) -> Principal:
        """返回经验证的只读主体。

        联系其他模块时仍需在各自的资源边界重新授权。
        """
        return self._access.principal

    def _apply[T](
        self,
        name: str,
        action: Action,
        target: _Select,
        command: Callable[[ReleaseService], T],
        *,
        conn: Connection | None = None,
        object_id: UUID | None = None,
    ) -> T:
        """在同一事务内授权、执行、写回并审计，失败时抹去敏感上下文。

        每次按当前主体和完整传递依赖检查。权限错误不能降级成离线执行，
        事务内禁止使用网络回调。停用动作独立于依赖授权，确保仍可止损。
        """
        operation = "release." + name
        access = self._access
        resource = object_id or UUID(int=0)
        checked = False
        suspended = False
        try:
            with self._engine.begin() if conn is None else nullcontext(conn) as db:
                access.assert_live(db)

                def _probe(tenant: UUID, kind: str, key: str, manifest: ReleaseManifest) -> bool:
                    """重新检查本次实际命中的发布版本与依赖。

                    即使在途固定已存在，撤销权限也必须当次生效。
                    """
                    if tenant != self._tenant or (kind, key) != (
                        manifest.resource_kind,
                        manifest.resource_key,
                    ):
                        raise ReleaseError(ErrorCode.ACL_DENIED, "发布作用域不一致")
                    access.authorize(db, manifest.manifest_id, action, manifest.version)
                    self._dependencies(db, manifest)
                    return True

                service = ReleaseService(authorization_probe=_probe)
                _load_state(db, service, self._tenant)
                item = target(service)
                if item is None:
                    raise ReleaseError(ErrorCode.ACL_DENIED, "无权访问发布资源")
                if isinstance(item, ConfigSchema):
                    resource, version = self._tenant, item.version
                elif isinstance(item, ConfigRevision):
                    if item.tenant_id != self._tenant:
                        raise ReleaseError(ErrorCode.ACL_DENIED, "配置范围不一致")
                    resource, version = item.revision_id, str(item.revision)
                else:
                    if item.tenant_id != self._tenant:
                        raise ReleaseError(ErrorCode.ACL_DENIED, "清单范围不一致")
                    resource, version = item.manifest_id, item.version
                access.authorize(db, resource, action, version)
                checked = True
                if isinstance(item, ReleaseManifest) and name not in {
                    "suspend",
                    "revoke",
                    "cancel_rollout",
                    "pause_rollout",
                    "stop_rollout",
                }:
                    self._dependencies(db, item)

                # 未提交前先复核实际结果。校验步骤首次产生固定依赖，
                # 在这一步出现的任何无权引用都会令整个事务回滚。
                before = _take_snapshot(service)
                result = command(service)
                if isinstance(result, ReleaseManifest) and name == "validate":
                    self._dependencies(db, result)
                _flush_state(db, service, before)
                access.assert_live(db)
                access.audit(db, operation, resource, allowed=True, reason="ALLOW", version=version)
                return result
        except DomainError as exc:
            code = exc.code
            # 仅对已通过授权的目标保留暂停分类，避免泄露无权目标的状态。
            # 其他失败保持原有脱敏和审计路径，尤其不能隐藏真正的版本冲突。
            suspended = checked and isinstance(exc, SuspendedRelease)
            # 通过别名、运行标识等间接定位时，用同一个错误隐藏不可见对象的存在性。
            if not checked and code in {ErrorCode.VERSION_CONFLICT, ErrorCode.STALE_FENCE}:
                code = ErrorCode.ACL_DENIED
        except IntegrityError:
            code = ErrorCode.VERSION_CONFLICT
        except (SQLAlchemyError, OSError):
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except (ValueError, TypeError, OverflowError):
            code = ErrorCode.MODEL_SCHEMA_INVALID
        if conn is None:
            access.reject(self._engine, operation, resource, code)
        if suspended:
            raise SuspendedRelease(correlation_id=str(access.trace_id)) from None
        raise ReleaseError(code, "发布操作未完成", correlation_id=str(access.trace_id)) from None

    def _dependencies(self, conn: Connection, manifest: ReleaseManifest) -> None:
        """按固定闭包逐个检查依赖对象的访问权限。

        只读取清单的权限不能授权读取另一个资源，禁止用别名代替版本检查。
        """
        for dependency in manifest.pinned_closure:
            self._access.authorize(conn, dependency.manifest_id, Action.READ, dependency.version)

    def _manifest[T](
        self,
        name: str,
        action: Action,
        ref: UUID,
        command: Callable[[ReleaseService, ReleaseManifest], T],
        *,
        conn: Connection | None = None,
    ) -> T:
        """按已知 ID 选择本租户的清单。

        未找到或越权统一处理，禁止通过错误探测其他租户的版本。
        """
        return self._apply(
            name,
            action,
            lambda s: s._manifests.get(ref),
            lambda s: command(s, s.get(ref, tenant_id=self._tenant)),
            conn=conn,
            object_id=ref,
        )

    def save(self, manifest: ReleaseManifest) -> ReleaseManifest:
        """登记已授权清单草稿。

        任何审批字段都会由底层清空，清单必须归属当前主体租户。
        """
        return self._apply("save", Action.WRITE, lambda _: manifest, lambda s: s.save(manifest))

    def get(self, manifest_id: UUID) -> ReleaseManifest:
        """读取具有查看权限的清单，包括草稿或已停用的版本。

        执行入口需改用只接收有效发布的 resolve_published。
        """
        return self._manifest("get", Action.READ, manifest_id, lambda _, m: m)

    def validate(self, manifest_id: UUID) -> ReleaseManifest:
        """验证配置和传递依赖。

        校验结果持久化前必须通过所有依赖的授权判断。
        """
        return self._manifest(
            "validate", Action.WRITE, manifest_id, lambda s, _: s.validate(manifest_id)
        )

    def approve(
        self, manifest_id: UUID, *, expected_digest: str, expires_at: datetime
    ) -> ReleaseManifest:
        """由有权审批的可信主体确认清单。

        审批操作仅绑定本次查看的内容摘要和期限。
        """

        def _approve(s: ReleaseService, item: ReleaseManifest) -> ReleaseManifest:
            _approval(item, expected_digest, expires_at)
            return s.approve(manifest_id, self.principal.principal_id, expires_at)

        return self._manifest("approve", Action.APPROVE, manifest_id, _approve)

    def publish(self, manifest_id: UUID, *, expected_row_version: int) -> ActiveBinding:
        """以明确的绑定版本激活已审批清单。

        切换前重新检查依赖和审批时效，并与审计同时提交。
        """
        return self._manifest(
            "publish",
            Action.ADMIN,
            manifest_id,
            lambda s, _: s.publish(manifest_id, _expected(expected_row_version)),
        )

    def suspend(self, manifest_id: UUID) -> ReleaseManifest:
        """暂停资源并审计本次停用。

        依赖失效时仍允许有权管理员停止使用该资源。
        """
        return self._manifest(
            "suspend", Action.ADMIN, manifest_id, lambda s, _: s.suspend(manifest_id)
        )

    def resume(self, manifest_id: UUID) -> ReleaseManifest:
        """仅在依赖和权限仍有效时恢复暂停状态。

        撤销或依赖漂移不得通过恢复路径重新激活。
        """

        def _resume(s: ReleaseService, _: ReleaseManifest) -> ReleaseManifest:
            item = s.resume(manifest_id)
            s._assert_manifest_live(item)
            return item

        return self._manifest("resume", Action.ADMIN, manifest_id, _resume)

    def revoke(self, manifest_id: UUID) -> ReleaseManifest:
        """撤销清单，阻止后续新运行和在途解析。

        数据库状态是唯一依据，不等待任何缓存失效信号。
        """
        return self._manifest(
            "revoke", Action.ADMIN, manifest_id, lambda s, _: s.revoke(manifest_id)
        )

    def rollback(self, manifest_id: UUID, *, expected_row_version: int) -> ActiveBinding:
        """按已授权的目标 ID 回滚绑定。

        当前租户、键和值均取自经权限过滤的同一个合法已发布清单。
        """
        return self._manifest(
            "rollback",
            Action.ADMIN,
            manifest_id,
            lambda s, m: s.rollback(
                self._tenant,
                m.resource_kind,
                m.resource_key,
                m.version,
                expected_row_version=_expected(expected_row_version),
            ),
        )

    def opt_in_agent(
        self, agent_key: str, manifest_id: UUID, *, expected_row_version: int
    ) -> AgentBinding:
        """显式绑定单个智能体所用的发布版本。

        绑定只影响选择版本，访问时仍逐次校验权限。
        """
        return self._manifest(
            "opt_in_agent",
            Action.ADMIN,
            manifest_id,
            lambda s, m: s.opt_in_agent(
                self._tenant,
                agent_key,
                m.resource_kind,
                m.resource_key,
                manifest_id,
                expected_row_version=_expected(expected_row_version),
            ),
        )

    def resolve_published(
        self,
        manifest_id: UUID,
        *,
        conn: Connection | None = None,
    ) -> ReleaseManifest:
        """按 ID 解析合法已发布清单，支持与注册表共用事务连接。

        同一版本仍需实时验证全部依赖、主体权限及发布状态。
        """

        def _resolve(s: ReleaseService, m: ReleaseManifest) -> ReleaseManifest:
            s._assert_manifest_live(m)
            return m

        return self._manifest("resolve_published", Action.READ, manifest_id, _resolve, conn=conn)

    def resolve_dependencies(
        self,
        manifest_id: UUID,
        kinds: frozenset[str],
        *,
        conn: Connection,
    ) -> tuple[ReleaseManifest, ...]:
        """在调用方事务中批量取回指定种类的已发布直接依赖。

        全闭包仍逐项授权并核实摘要，但不能把间接依赖当作智能体显式绑定。
        所有结果共享同一份受锁发布状态，不通过活动别名重新选择版本。
        """

        def _resolve(s: ReleaseService, m: ReleaseManifest) -> tuple[ReleaseManifest, ...]:
            """核对直接依赖与固定记录，并拒绝当前已失效的审批。

            缺失、撤销、暂停和内容漂移都必须阻断本次解析。
            """
            s._assert_manifest_live(m)
            pins = {(p.resource_kind, p.resource_key, p.version): p for p in m.pinned_closure}
            items = []
            for dep in m.dependencies:
                if dep.resource_kind not in kinds:
                    continue
                pin = pins.get((dep.resource_kind, dep.resource_key, dep.required_version))
                if pin is None:
                    raise ReleaseError(ErrorCode.VERSION_CONFLICT, "发布缺少固定依赖")
                item = s.get(pin.manifest_id, tenant_id=m.tenant_id)
                if item.content_digest != pin.content_digest:
                    raise ReleaseError(ErrorCode.VERSION_CONFLICT, "固定依赖摘要漂移")
                s._assert_manifest_live(item)
                items.append(item)
            return tuple(items)

        return self._manifest("resolve_dependencies", Action.READ, manifest_id, _resolve, conn=conn)

    def start_rollout(
        self,
        manifest_id: UUID,
        agent_key: str,
        *,
        traffic_percent: int,
        observation_seconds: int,
        baseline_ref: str,
        rollback_condition: str,
    ) -> ReleaseRollout:
        """为已订阅的智能体启动有界灰度。

        受控入口不接受客户端覆盖观察期起始时间或租户。
        """
        return self._manifest(
            "start_rollout",
            Action.ADMIN,
            manifest_id,
            lambda s, _: s.start_rollout(
                manifest_id,
                agent_key,
                traffic_percent=traffic_percent,
                observation_seconds=observation_seconds,
                baseline_ref=baseline_ref,
                rollback_condition=rollback_condition,
            ),
        )

    def _rollout[T](
        self,
        name: str,
        ref: UUID,
        expected: int,
        command: Callable[[ReleaseService], T],
    ) -> T:
        """按灰度记录中的真实候选执行授权和版本检查。

        暂停、恢复和基准回执均锁定同一条灰度记录；旧回执不得覆盖新决策。
        """

        def _target(s: ReleaseService) -> ReleaseManifest | None:
            current = s.get_rollout(ref, tenant_id=self._tenant)
            return s._manifests.get(current.manifest_id)

        def _change(s: ReleaseService) -> T:
            rollout = s.get_rollout(ref, tenant_id=self._tenant)
            if rollout.row_version != _expected(expected):
                raise ReleaseError(ErrorCode.STALE_FENCE, "灰度版本不一致")
            if name in {"resume_rollout", "complete_rollout"}:
                s._assert_manifest_live(s.get(rollout.manifest_id))
            return command(s)

        return self._apply(name, Action.ADMIN, _target, _change, object_id=ref)

    def pause_rollout(self, rollout_id: UUID, *, expected_row_version: int) -> ReleaseRollout:
        """暂停当前候选流量。

        即使候选依赖刚被撤销，仍允许授权人员立即停止分流。
        """
        return self._rollout(
            "pause_rollout",
            rollout_id,
            expected_row_version,
            lambda s: s.pause_rollout(rollout_id, expected_row_version=expected_row_version),
        )

    def resume_rollout(self, rollout_id: UUID, *, expected_row_version: int) -> ReleaseRollout:
        """恢复仍在观察期内的有效候选。

        重新验证权限及清单状态，禁止恢复已失效的授权。
        """
        return self._rollout(
            "resume_rollout",
            rollout_id,
            expected_row_version,
            lambda s: s.resume_rollout(rollout_id),
        )

    def cancel_rollout(self, rollout_id: UUID, *, expected_row_version: int) -> ReleaseRollout:
        """取消灰度，原有绑定保持不变。

        取消不会恢复已撤销的历史权限。
        """
        return self._rollout(
            "cancel_rollout",
            rollout_id,
            expected_row_version,
            lambda s: s.cancel_rollout(rollout_id, expected_row_version=expected_row_version),
        )

    def complete_rollout(self, rollout_id: UUID, *, expected_row_version: int) -> AgentBinding:
        """观察期满后激活候选。

        按灰度记录和既有绑定双重校验，不得跳过授权复查。
        """
        return self._rollout(
            "complete_rollout",
            rollout_id,
            expected_row_version,
            lambda s: s.complete_rollout(rollout_id, expected_row_version=expected_row_version),
        )

    def report_baseline_result(
        self,
        rollout_id: UUID,
        *,
        passed: bool,
        expected_row_version: int,
    ) -> ReleaseRollout:
        """提交已获得的基准对比结果，失败即停止候选流量。

        旧版本不可用时保留阻塞原因，不自动恢复已被撤销的资源。
        """

        def _report(s: ReleaseService) -> ReleaseRollout:
            if type(passed) is not bool:
                raise ReleaseError(ErrorCode.MODEL_SCHEMA_INVALID, "基准结果必须为布尔值")
            return s.report_baseline_result(rollout_id, passed)

        return self._rollout(
            "baseline" if passed else "stop_rollout", rollout_id, expected_row_version, _report
        )

    def resolve_active(
        self, resource_kind: str, resource_key: str, *, conn: Connection | None = None
    ) -> ReleaseManifest:
        """将租户当前别名解析到有效的发布清单。

        上层在同一事务保存固定 ID，避免在后续运行中重新解引用别名。
        """

        def _target(s: ReleaseService) -> ReleaseManifest | None:
            binding = s.get_active_binding(self._tenant, resource_kind, resource_key)
            return s._manifests.get(binding.manifest_id) if binding is not None else None

        return self._apply(
            "resolve_active",
            Action.READ,
            _target,
            lambda s: s.resolve_active(self._tenant, resource_kind, resource_key),
            conn=conn,
        )

    def resolve_for_agent(
        self, agent_key: str, resource_kind: str, resource_key: str, *, traffic_key: str = ""
    ) -> ReleaseManifest:
        """检查灰度分桶后最终命中的版本是否可执行。

        未给出分桶键时使用稳定主体标识，避免所有请求落入同一个空桶。
        """

        def _resolve(s: ReleaseService) -> ReleaseManifest:
            return s.resolve_for_agent(
                self._tenant,
                agent_key,
                resource_kind,
                resource_key,
                traffic_key=traffic_key or str(self.principal.principal_id),
            )

        return self._apply("resolve_for_agent", Action.EXECUTE, _resolve, _resolve)

    def pin_for_run(
        self,
        run_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        *,
        traffic_key: str = "",
    ) -> ReleaseManifest:
        """为已有运行固定发布版本。

        仅写 M04 版本引用，运行状态和运行所有权由 M09 负责。
        """

        def _resolve(s: ReleaseService) -> ReleaseManifest:
            pin = s._run_pins.get((self._tenant, run_id, resource_kind, resource_key))
            if pin is not None:
                return s.resolve_for_run(self._tenant, run_id, resource_kind, resource_key)
            return s.resolve_for_agent(
                self._tenant,
                agent_key,
                resource_kind,
                resource_key,
                traffic_key=traffic_key or str(self.principal.principal_id),
            )

        return self._apply(
            "pin_for_run",
            Action.EXECUTE,
            _resolve,
            lambda s: s.pin_for_run(
                self._tenant,
                run_id,
                agent_key,
                resource_kind,
                resource_key,
                traffic_key=traffic_key or str(self.principal.principal_id),
            ),
        )

    def resolve_for_run(
        self, run_id: UUID, resource_kind: str, resource_key: str
    ) -> ReleaseManifest:
        """解析此前固定的运行清单。

        绑定变化不影响已固定版本，撤权和停用则立即阻止返回。
        """

        def _resolve(s: ReleaseService) -> ReleaseManifest:
            return s.resolve_for_run(self._tenant, run_id, resource_kind, resource_key)

        return self._apply("resolve_for_run", Action.EXECUTE, _resolve, _resolve)

    def register_config_schema(self, schema: ConfigSchema) -> ConfigSchema:
        """按租户管理权限登记不可变配置约束。

        租户级操作授权对象使用当前可信租户标识。
        """
        return self._apply(
            "register_schema",
            Action.ADMIN,
            lambda _: schema,
            lambda s: s.register_config_schema(self._tenant, schema),
        )

    def save_config_revision(self, revision: ConfigRevision) -> ConfigRevision:
        """按配置修订标识和版本检查写权限。

        拒绝跨租户写入及复用已登记的版本。
        """
        return self._apply(
            "save_config",
            Action.WRITE,
            lambda _: revision,
            lambda s: s.save_config_revision(revision),
        )

    def validate_config_revision(
        self, revision_id: UUID, schema_id: str, schema_version: str
    ) -> ConfigRevision:
        """用本租户已登记的配置约束校验修订。

        校验修改修订状态，因此要求对象写权限。
        """
        return self._apply(
            "validate_config",
            Action.WRITE,
            lambda s: s._config_revisions.get(revision_id),
            lambda s: s.validate_config_revision(revision_id, schema_id, schema_version),
            object_id=revision_id,
        )

    def approve_config_revision(
        self, revision_id: UUID, *, expected_digest: str, expires_at: datetime
    ) -> ConfigRevision:
        """审批配置修订时核验预期摘要。

        审批人来自验签主体，禁止请求指定其他签署人。
        """

        def _approve(s: ReleaseService) -> ConfigRevision:
            _approval(s.get_config_revision(revision_id), expected_digest, expires_at)
            return s.approve_config_revision(revision_id, self.principal.principal_id, expires_at)

        return self._apply(
            "approve_config",
            Action.APPROVE,
            lambda s: s._config_revisions.get(revision_id),
            _approve,
            object_id=revision_id,
        )

    def publish_config_revision(
        self, revision_id: UUID, *, expected_row_version: int
    ) -> ConfigBinding:
        """发布已审批配置并原子切换配置绑定。

        当前授权、审批摘要、过期和行版本冲突任一失败均回滚。
        """
        return self._apply(
            "publish_config",
            Action.ADMIN,
            lambda s: s._config_revisions.get(revision_id),
            lambda s: s.publish_config_revision(revision_id, _expected(expected_row_version)),
            object_id=revision_id,
        )

    def resolve_config(self, config_key: str) -> ConfigRevision:
        """读取当前授权的活跃配置。

        以绑定实际命中的修订检查权限，禁止只用配置键授权。
        """

        def _target(s: ReleaseService) -> ConfigRevision | None:
            binding = s._config_bindings.get((self._tenant, config_key))
            return s._config_revisions.get(binding.revision_id) if binding is not None else None

        return self._apply(
            "resolve_config",
            Action.READ,
            _target,
            lambda s: s.resolve_config(self._tenant, config_key),
        )

    def suspend_config_revision(self, revision_id: UUID) -> ConfigRevision:
        """按修订权限暂停已发布配置。

        读取时仍查权威状态，避免沿用旧值。
        """
        return self._apply(
            "suspend_config",
            Action.ADMIN,
            lambda s: s._config_revisions.get(revision_id),
            lambda s: s.suspend_config_revision(revision_id),
            object_id=revision_id,
        )

    def resume_config_revision(self, revision_id: UUID) -> ConfigRevision:
        """恢复指定配置修订。

        仅允许恢复已暂停的版本，撤销状态不可逆。
        """
        return self._apply(
            "resume_config",
            Action.ADMIN,
            lambda s: s._config_revisions.get(revision_id),
            lambda s: s.resume_config_revision(revision_id),
            object_id=revision_id,
        )

    def revoke_config_revision(self, revision_id: UUID) -> ConfigRevision:
        """撤销配置修订并在同一事务中记录操作。

        重复撤销不重复改变状态，但保留审计事实。
        """
        return self._apply(
            "revoke_config",
            Action.ADMIN,
            lambda s: s._config_revisions.get(revision_id),
            lambda s: s.revoke_config_revision(revision_id),
            object_id=revision_id,
        )

    def rollback_config(self, revision_id: UUID, *, expected_row_version: int) -> ConfigBinding:
        """使用权威修订的配置键与版本回滚。

        仅允许切到仍可用的已发布修订，过时绑定版本将引发冲突。
        """

        def _rollback(s: ReleaseService) -> ConfigBinding:
            item = s.get_config_revision(revision_id)
            return s.rollback_config(
                self._tenant,
                item.config_key,
                item.revision,
                expected_row_version=_expected(expected_row_version),
            )

        return self._apply(
            "rollback_config",
            Action.ADMIN,
            lambda s: s._config_revisions.get(revision_id),
            _rollback,
            object_id=revision_id,
        )
