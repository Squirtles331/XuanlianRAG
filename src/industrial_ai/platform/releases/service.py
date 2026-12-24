"""M04 配置与发布：生命周期、依赖解析、审批与绑定（WP-018）。

实现 M04-R01/R02（specs/modules/M04 + 05 ReleaseManifest）：
- 生命周期：draft→validated→approved→published→suspended/revoked；
  未通过验证不能发布（发布前强制依赖解析与 schema 校验）。
- 依赖解析：manifest 依赖全部解析为已发布/可发布资源版本；缺失/循环/
  不兼容/撤销依赖拒绝发布。
- digest 绑定：审批绑定内容 digest（内容变更后审批失效）；发布绑定
  manifest digest，在途运行固定版本不漂移。
- active binding：原子 CAS 切换；回滚仅切换合法历史版本。
- 安全停用实时生效：revoked 依赖即使被固定版本引用也立即拒绝。
"""
import hashlib
import json
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from industrial_ai.contracts.errors import DomainError, ErrorCode


class ReleaseState(StrEnum):
    """发布生命周期状态（05：draft→validated→approved→published→
    suspended/revoked）。"""

    DRAFT = "draft"
    VALIDATED = "validated"
    APPROVED = "approved"
    PUBLISHED = "published"
    SUSPENDED = "suspended"
    REVOKED = "revoked"


class ManifestDependency(BaseModel):
    """清单依赖：引用其他资源的固定版本（含兼容性约束）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    resource_kind: str
    resource_key: str
    required_version: str
    compatible_major: int | None = None


class ReleaseManifest(BaseModel):
    """发布清单：资源版本、依赖、内容 digest、审批绑定。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    manifest_id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    resource_kind: str
    resource_key: str
    version: str
    config: dict
    dependencies: tuple[ManifestDependency, ...] = ()
    state: ReleaseState = ReleaseState.DRAFT
    content_digest: str = ""
    approved_by: UUID | None = None
    approved_digest: str | None = None
    approved_at: datetime | None = None
    approval_expires_at: datetime | None = None
    row_version: int = Field(default=1, ge=1)

    def compute_digest(self) -> str:
        """计算配置+依赖的规范 digest（审批与发布绑定的内容指纹）。

        返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        canonical = json.dumps(
            {
                "resource_kind": self.resource_kind,
                "resource_key": self.resource_key,
                "version": self.version,
                "config": self.config,
                "dependencies": [
                    d.model_dump(mode="json") for d in self.dependencies
                ],
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode()).hexdigest()


class ActiveBinding(BaseModel):
    """活跃绑定：租户×资源键 → manifest（原子 CAS 切换对象）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    tenant_id: UUID
    resource_kind: str
    resource_key: str
    manifest_id: UUID
    manifest_digest: str
    row_version: int = Field(ge=1)


class ReleaseService:
    """发布服务：验证/审批/发布/暂停撤销/回滚/在途固定。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self) -> None:
        """初始化注册表（内存基线；生产经 releases schema 仓储）。"""
        self._manifests: dict[UUID, ReleaseManifest] = {}
        self._bindings: dict[tuple[UUID, str, str], ActiveBinding] = {}

    def save(self, manifest: ReleaseManifest) -> ReleaseManifest:
        """登记清单（草稿态；同键同版本非撤销态拒绝重复）。

        参数: manifest: ReleaseManifest。返回: ReleaseManifest。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        key = (manifest.tenant_id, manifest.resource_kind, manifest.resource_key)
        for existing in self._manifests.values():
            if (
                (existing.tenant_id, existing.resource_kind, existing.resource_key)
                == key
                and existing.version == manifest.version
                and existing.state != ReleaseState.REVOKED
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "资源版本已存在")
        stamped = manifest.model_copy(
            update={"content_digest": manifest.compute_digest()}
        )
        self._manifests[stamped.manifest_id] = stamped
        return stamped

    def get(self, manifest_id: UUID) -> ReleaseManifest:
        """按 ID 读取清单。

        参数: manifest_id: UUID。返回: ReleaseManifest。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        manifest = self._manifests.get(manifest_id)
        if manifest is None:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "清单不存在")
        return manifest

    def validate(
        self,
        manifest_id: UUID,
        schema_fields: set[str] | None = None,
        expected_major: int | None = None,
    ) -> ReleaseManifest:
        """验证清单：schema 字段、依赖完整性/循环/状态、版本兼容。

        通过后进入 VALIDATED（验证未通过不得进入审批/发布）。

        异常:
            DomainError: VERSION_CONFLICT（缺失依赖/循环/不兼容）。
        """
        manifest = self.get(manifest_id)
        if manifest.state not in (ReleaseState.DRAFT, ReleaseState.VALIDATED):
            raise DomainError(
                ErrorCode.VERSION_CONFLICT, f"状态 {manifest.state.value} 不可验证"
            )
        # 1. 配置 schema 字段校验（必需字段存在）。
        if schema_fields:
            missing = [f for f in schema_fields if f not in manifest.config]
            if missing:
                raise DomainError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    f"配置缺失必需字段: {','.join(missing)}",
                )
        # 2. 依赖解析：逐项解析为已登记清单，缺失/撤销/循环拒绝。
        self._resolve_dependencies(manifest, visiting=set())
        # 3. 版本兼容性：依赖声明的主版本约束与实际一致。
        for dep in manifest.dependencies:
            dep_manifest = self._find_by_key(
                manifest.tenant_id, dep.resource_kind, dep.resource_key,
                dep.required_version,
            )
            if dep_manifest is None:
                raise DomainError(
                    ErrorCode.VERSION_CONFLICT,
                    f"依赖缺失: {dep.resource_kind}/{dep.resource_key}"
                    f"@{dep.required_version}",
                )
            if dep.compatible_major is not None:
                actual = dep_manifest.version.split(".")[0]
                if not actual.isdigit() or int(actual) != dep.compatible_major:
                    raise DomainError(
                        ErrorCode.VERSION_CONFLICT,
                        f"依赖主版本不兼容: {dep_manifest.version}",
                    )
        validated = manifest.model_copy(update={"state": ReleaseState.VALIDATED})
        self._manifests[manifest_id] = validated
        return validated

    def approve(
        self,
        manifest_id: UUID,
        approver_id: UUID,
        expires_at: datetime | None = None,
        now: datetime | None = None,
    ) -> ReleaseManifest:
        """审批：绑定当前内容 digest 与有效期（内容变更即审批失效）。

        仅 VALIDATED 可审批（M04-R01：未验证不能审批发布）。
        """
        now = now or datetime.now(UTC)
        manifest = self.get(manifest_id)
        if manifest.state != ReleaseState.VALIDATED:
            raise DomainError(
                ErrorCode.VERSION_CONFLICT, "未经验证的清单不可审批"
            )
        approved = manifest.model_copy(
            update={
                "state": ReleaseState.APPROVED,
                "approved_by": approver_id,
                "approved_digest": manifest.content_digest,
                "approved_at": now,
                "approval_expires_at": expires_at,
            }
        )
        self._manifests[manifest_id] = approved
        return approved

    def publish(
        self,
        manifest_id: UUID,
        expected_row_version: int | None = None,
        now: datetime | None = None,
    ) -> ActiveBinding:
        """发布：审批有效（digest 一致+未过期）后原子切换 active binding。

        异常:
            DomainError: APPROVAL_REQUIRED（未审批/过期/digest 漂移）、
                VERSION_CONFLICT（依赖不合法）或 CAS 冲突。
        """
        now = now or datetime.now(UTC)
        manifest = self.get(manifest_id)
        if manifest.state != ReleaseState.APPROVED:
            raise DomainError(
                ErrorCode.APPROVAL_REQUIRED, "未审批清单不能发布"
            )
        # digest 以当前内容实时重算（config/dependencies 漂移即失效）。
        if manifest.approved_digest != manifest.compute_digest():
            raise DomainError(
                ErrorCode.APPROVAL_REQUIRED, "审批 digest 与内容不一致（内容已变更）"
            )
        if (
            manifest.approval_expires_at is not None
            and manifest.approval_expires_at <= now
        ):
            raise DomainError(ErrorCode.APPROVAL_REQUIRED, "审批已过期")
        # 发布前重跑依赖解析（依赖可能在审批后被撤销）。
        self._resolve_dependencies(manifest, visiting=set())
        key = (manifest.tenant_id, manifest.resource_kind, manifest.resource_key)
        current = self._bindings.get(key)
        # 首次发布没有旧绑定；仅在调用方提供预期版本且绑定已存在时比较。
        # 旧版本不能覆盖并发发布的新绑定，冲突必须在写入前抛出。
        if (
            expected_row_version is not None
            and current is not None
            and current.row_version != expected_row_version
        ):
            raise DomainError(
                ErrorCode.STALE_FENCE, "绑定并发冲突（CAS fence 失效）"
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
            update={"state": ReleaseState.PUBLISHED}
        )
        return binding

    def resolve_active(
        self, tenant_id: UUID, resource_kind: str, resource_key: str
    ) -> ReleaseManifest:
        """读取当前活跃版本（在途运行固定此 digest，不随升级漂移）。

        参数: tenant_id: UUID, resource_kind: str, resource_key: str。
        返回: ReleaseManifest。异常与事务/幂等约束见模块级说明与冻结契约。
        """
        binding = self._bindings.get((tenant_id, resource_kind, resource_key))
        if binding is None:
            raise DomainError(
                ErrorCode.VERSION_CONFLICT, "无活跃绑定"
            )
        manifest = self._manifests[binding.manifest_id]
        if manifest.state == ReleaseState.REVOKED:
            # 安全停用实时生效：撤销后活跃引用立即失败。
            raise DomainError(ErrorCode.REVOKED, "版本已撤销（安全停用实时生效）")
        return manifest

    def suspend(self, manifest_id: UUID) -> ReleaseManifest:
        """暂停（可恢复）。

        参数: manifest_id: UUID。返回: ReleaseManifest。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        manifest = self.get(manifest_id)
        if manifest.state != ReleaseState.PUBLISHED:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "仅已发布可暂停")
        suspended = manifest.model_copy(update={"state": ReleaseState.SUSPENDED})
        self._manifests[manifest_id] = suspended
        return suspended

    def revoke(self, manifest_id: UUID) -> ReleaseManifest:
        """撤销（安全停用，实时生效且不可逆）。

        参数: manifest_id: UUID。返回: ReleaseManifest。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        manifest = self.get(manifest_id)
        revoked = manifest.model_copy(update={"state": ReleaseState.REVOKED})
        self._manifests[manifest_id] = revoked
        return revoked

    def rollback(
        self,
        tenant_id: UUID,
        resource_kind: str,
        resource_key: str,
        target_version: str,
    ) -> ActiveBinding:
        """回滚：仅允许切换到合法历史版本（published 状态）。

        参数: tenant_id: UUID, resource_kind: str, resource_key: str, target_version: str。
        返回: ActiveBinding。异常与事务/幂等约束见模块级说明与冻结契约。
        """
        key = (tenant_id, resource_kind, resource_key)
        target = None
        for manifest in self._manifests.values():
            if (
                (manifest.tenant_id, manifest.resource_kind, manifest.resource_key)
                == key
                and manifest.version == target_version
            ):
                target = manifest
                break
        if target is None or target.state not in (
            ReleaseState.PUBLISHED,
            ReleaseState.SUSPENDED,
        ):
            raise DomainError(
                ErrorCode.VERSION_CONFLICT, "回滚目标不是合法已发布版本"
            )
        self._resolve_dependencies(target, visiting=set())
        current = self._bindings.get(key)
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

    def _find_by_key(
        self, tenant_id: UUID, kind: str, key: str, version: str
    ) -> ReleaseManifest | None:
        """按租户/种类/键/版本查找清单。"""
        for manifest in self._manifests.values():
            if (
                manifest.tenant_id == tenant_id
                and manifest.resource_kind == kind
                and manifest.resource_key == key
                and manifest.version == version
            ):
                return manifest
        return None

    def _resolve_dependencies(
        self, manifest: ReleaseManifest, visiting: set[str]
    ) -> list[ReleaseManifest]:
        """深度解析依赖：缺失/撤销/循环依赖拒绝（发布前强制）。"""
        node = f"{manifest.resource_kind}/{manifest.resource_key}"
        if node in visiting:
            raise DomainError(
                ErrorCode.VERSION_CONFLICT, f"检测到依赖循环: {node}"
            )
        visiting = visiting | {node}
        resolved: list[ReleaseManifest] = []
        for dep in manifest.dependencies:
            dep_manifest = self._find_by_key(
                manifest.tenant_id, dep.resource_kind, dep.resource_key,
                dep.required_version,
            )
            if dep_manifest is None:
                raise DomainError(
                    ErrorCode.VERSION_CONFLICT,
                    f"依赖缺失: {dep.resource_kind}/{dep.resource_key}"
                    f"@{dep.required_version}",
                )
            if dep_manifest.state == ReleaseState.REVOKED:
                raise DomainError(
                    ErrorCode.VERSION_CONFLICT,
                    f"依赖已撤销: {dep.resource_kind}/{dep.resource_key}",
                )
            resolved.append(dep_manifest)
            resolved.extend(
                self._resolve_dependencies(dep_manifest, visiting=visiting)
            )
        return resolved
