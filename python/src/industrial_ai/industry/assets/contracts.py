"""工业公共资产的作用域、来源、依赖和版本合同。

同名资源由类型和作用域区分，不能根据模糊名称检索或顺序覆盖。
专业内容由其所属模块保存，此处仅固定可复查的版本。
"""

import json
from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.contracts import (
    ManifestDependency,
    ReleaseManifest,
    ReleaseState,
)
from industrial_ai.runtime.agent_registry.contracts import ResourceRef

Key = Annotated[str, Field(strict=True, min_length=1, max_length=128, pattern=r"^[\w.:-]+$")]
Digest = Annotated[str, Field(strict=True, pattern="^[a-f0-9]{64}$")]
Version = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
Kind = Literal["I01", "I02", "I03", "I04", "I05", "I06", "I07", "I08", "I09", "I10", "I11", "I12"]
Scope = Literal["public", "industry", "enterprise", "project", "agent"]


def digest(value: Any) -> str:
    """生成跨字典键序稳定的内容摘要。

    禁止非有限数。集合顺序由合同显式固定。
    """
    raw = json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    return sha256(raw.encode()).hexdigest()


class Data(BaseModel):
    """不接受额外控制字段。

    跨端口重新校验对象，异常不显示原始业务字段。
    """

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True, revalidate_instances="always"
    )


class RegisterAsset(Data):
    """创建独立定义。

    scope_id 只选择已有作用域，不能授予访问权限。
    """

    kind: Kind
    asset_key: Key
    scope_kind: Scope
    scope_id: UUID


class Asset(RegisterAsset):
    """目录中具有固定归属的定义。

    不可变元数据参与后续版本审批，行版本用于并发追加。
    """

    asset_id: UUID
    tenant_id: UUID
    project_id: UUID
    row_version: Version


class Resource(ResourceRef):
    """引用技能、工具、评测或其他已注册的治理资源。

    类型来自封闭枚举，必须由 M04 对完整依赖闭包审批。
    """

    kind: Literal[
        "skill",
        "tool",
        "dataset",
        "retrieval_profile",
        "model_profile",
        "context_profile",
        "prompt_revision",
        "memory_policy",
        "eval_profile",
    ]


class Content(Data):
    """固定来源、专业卡、有效期及跨模块依赖。

    若存在覆盖关系，必须引用原版本，授权回调负责验证可覆盖项清单。
    """

    source_ref: UUID
    source_version: Key
    card_ref: UUID
    card_digest: Digest
    valid_from: AwareDatetime
    valid_to: AwareDatetime
    dependencies: tuple[UUID, ...] = Field(default=(), max_length=64)
    resources: tuple[Resource, ...] = Field(default=(), max_length=64)
    overrides: UUID | None = None

    @model_validator(mode="after")
    def consistency(self) -> Self:
        """要求有效区间非空，同类键只固定一版。

        明确列出原修订，以便原版撤销后阻断依赖。
        """
        if (
            self.valid_to <= self.valid_from
            or len(set(self.dependencies)) != len(self.dependencies)
            or len({(x.kind, x.resource_key) for x in self.resources}) != len(self.resources)
            or (self.overrides is not None and self.overrides not in self.dependencies)
        ):
            raise ValueError("有效期、覆盖或版本依赖无效")
        return self


class AppendAsset(Data):
    """按定义版本追加草稿。

    业务修订号由服务分配，不能指定旧版进行覆盖。
    """

    expected_revision: Version
    content: Content


class AssetRevision(Data):
    """从受权目录取出的独立修订。

    关联清单不等于仍然有效，使用时须实时复核。
    """

    asset: Asset
    revision_id: UUID
    version: Version
    content: Content
    digest: Digest
    manifest_id: UUID | None

    @property
    def kind(self) -> Kind:
        """返回不可变资产类别。

        不允许调用者选择另一类专业卡片解析方法。
        """
        return self.asset.kind

    @property
    def asset_id(self) -> UUID:
        """返回所属定义编号。

        该编号与本次固定的修订号含义不同。
        """
        return self.asset.asset_id


class ReleaseAsset(Data):
    """关联真实审批后的当前固定清单。

    同一版本不可绑定到其他审批。
    """

    revision_id: UUID
    manifest_id: UUID


class BundleSpec(Data):
    """显式订阅的资产集合。

    每个包只收录同名同类资产的一份最终修订。
    """

    bundle_key: Key
    version: Version
    revisions: tuple[UUID, ...] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def unique(self) -> Self:
        """同一修订只能登记一次。

        固定顺序参与摘要，不擅自合并同名版本。
        """
        if len(set(self.revisions)) != len(self.revisions):
            raise ValueError("重复修订")
        return self


class BindBundle(Data):
    """在受信项目中绑定已发布资产包。

    订阅由消费智能体自行办理，登记不改变任何已选版本。
    """

    spec: BundleSpec
    manifest_id: UUID


class AssetBundle(BindBundle):
    """包含固定版本和登记摘要的业务包。

    不存放任何技能、工具或评测结果状态。
    """

    bundle_id: UUID
    digest: Digest


class Manifest(Data):
    """无审批字段的 M04 发布模板。

    由登记内容和直接依赖生成，不能作为发布证明。
    """

    resource_kind: Literal["industrial_asset", "industry_bundle"]
    resource_key: Key
    version: str
    config: dict[str, str]
    dependencies: tuple[ManifestDependency, ...]

    def verify(self, tenant: UUID, record: ReleaseManifest) -> None:
        """核实受权解析器返回的清单未被替换。

        主库审批还须由发布端在本次事务独立核准。
        """
        if (
            record.tenant_id != tenant
            or record.resource_kind != self.resource_kind
            or record.resource_key != self.resource_key
            or record.version != self.version
            or record.dependencies != self.dependencies
            or record.config != self.config
            or record.state != ReleaseState.PUBLISHED
            or record.approved_by is None
            or record.approved_at is None
            or record.compute_digest() != record.content_digest
            or record.approved_digest != record.content_digest
            or (
                record.approval_expires_at is not None
                and record.approval_expires_at <= datetime.now(UTC)
            )
        ):
            raise DomainError(ErrorCode.APPROVAL_REQUIRED, "资产清单当前不可用")


def revision_digest(asset: Asset, version: int, content: Content) -> str:
    """摘要绑定不可变身份与修订内容。

    追加草稿后并发版本递增，不影响旧订阅。
    """
    return digest(
        [
            asset.model_dump(mode="json", exclude={"row_version"}),
            version,
            content.model_dump(mode="json"),
        ]
    )


def check_override(asset: Asset, content: Content, base: AssetRevision) -> None:
    """禁止把其他语义键或低层范围冒充继承来源。

    通过结构判定后仍需独立的每项覆盖授权。
    """
    levels = ("public", "industry", "enterprise", "project", "agent")
    if (
        base.revision_id != content.overrides
        or asset.kind != base.kind
        or asset.tenant_id != base.asset.tenant_id
        or asset.asset_key != base.asset.asset_key
        or levels.index(asset.scope_kind) <= levels.index(base.asset.scope_kind)
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "不允许此资产覆盖")


def bundle_template(spec: BundleSpec, entries: tuple[AssetRevision, ...]) -> Manifest:
    """将业务包一一绑定至已授权的对象。

    同名定义必须先明确选择策略，禁止依赖查询顺序隐式覆盖。
    """
    if tuple(x.revision_id for x in entries) != spec.revisions or any(
        x.manifest_id is None for x in entries
    ):
        raise DomainError(ErrorCode.APPROVAL_REQUIRED, "资产包包含不可用修订")
    if len({(x.kind, x.asset.asset_key) for x in entries}) != len(entries):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "资产包中存在多个同名口径")
    return Manifest(
        resource_kind="industry_bundle",
        resource_key=spec.bundle_key,
        version=str(spec.version),
        config={
            "bundle_digest": digest([spec.model_dump(mode="json"), [x.digest for x in entries]])
        },
        dependencies=asset_refs(entries),
    )


def asset_refs(entries: tuple[AssetRevision, ...]) -> tuple[ManifestDependency, ...]:
    """将目录身份映射到 M04 资源键。

    使用定义编号而非术语名，避免不同作用域的同名定义发生碰撞。
    """
    return tuple(
        ManifestDependency(
            resource_kind="industrial_asset",
            resource_key=str(x.asset_id),
            required_version=str(x.version),
        )
        for x in entries
    )
