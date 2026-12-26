"""M04 配置与发布合同对象（ReleaseManifest/ActiveBinding/ConfigRevision 等）。

对应 specs/modules/M04 与 specs/contracts/05 的联合发布语义：
- ``ReleaseManifest``：不可变发布清单（config + 声明的直接依赖 + 校验后
  固定的全传递闭包摘要），生命周期 draft→validated→approved→published→
  suspended/revoked。
- ``ConfigRevision``：按 (tenant, config_key, revision) 唯一且不可变的配置
  revision，携带 schema 绑定、审批 digest 与有效期。
- ``AgentBinding`` / ``ReleaseRollout`` / ``RunReleasePin``：逐 Agent 显式
  opt-in 的活跃绑定、带观察期与回滚条件的灰度，以及运行级固定快照
  （在途运行不随灰度扩量/切换漂移）。
- 所有 digest 均为结构化内容的规范 JSON 的 SHA-256，用作审批与绑定指纹。
"""
import hashlib
import json
from collections.abc import Callable
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

# 配置值类型（config schema 支持的 JSON 标量/容器子集，非任意 JSON Schema）。
ConfigValueType = Literal["string", "integer", "number", "boolean", "object", "array"]


def _canonical_json(value: Any) -> str:
    """将结构化值编码为稳定排序、无多余空白的规范 JSON 文本。

    参数:
        value: 可 JSON 序列化的结构（mode=json 输出的 list/dict 等）。
    返回:
        str: 规范文本，作为 SHA-256 输入保证同内容同摘要。
    """
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
    )


def _sha256(text: str) -> str:
    """计算规范文本的十六进制 SHA-256 摘要。

    参数:
        text: 规范 JSON 文本。
    返回:
        str: 64 位小写十六进制摘要。
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ReleaseState(StrEnum):
    """发布生命周期状态（05：draft→validated→approved→published→
    suspended/revoked；revoked 不可恢复，suspended 可显式恢复）。"""

    DRAFT = "draft"
    VALIDATED = "validated"
    APPROVED = "approved"
    PUBLISHED = "published"
    SUSPENDED = "suspended"
    REVOKED = "revoked"


class ManifestDependency(BaseModel):
    """清单依赖：引用其他资源的固定版本及兼容性约束。

    字段含义：
        resource_kind/resource_key: 被依赖资源的种类与键（同租户内定位）。
        required_version: 精确版本（全依赖固定，禁止浮动范围）。
        compatible_major: 期望主版本号；None 表示不额外约束。
        required_capabilities: 被依赖清单必须提供的能力集合。
        required_schema: 被依赖清单必须声明的 schema 引用（``schema@version``）。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    resource_kind: str
    resource_key: str
    required_version: str
    compatible_major: int | None = None
    required_capabilities: tuple[str, ...] = ()
    required_schema: str | None = None


class PinnedDependency(BaseModel):
    """已固定的传递依赖：种类/键/精确版本/清单 ID/内容摘要。

    发布校验成功后写入 ``ReleaseManifest.pinned_closure``；审批 digest
    覆盖该闭包，依赖摘要漂移会使已审批清单无法发布。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    resource_kind: str
    resource_key: str
    version: str
    manifest_id: UUID
    content_digest: str


def closure_digest(pinned: tuple[PinnedDependency, ...]) -> str:
    """计算全传递依赖固定闭包的摘要。

    参数:
        pinned: 已按去重、稳定排序得到的固定依赖元组。
    返回:
        str: 闭包的 SHA-256 十六进制摘要；空闭包也有稳定摘要。
    """
    return _sha256(_canonical_json([p.model_dump(mode="json") for p in pinned]))


class ReleaseManifest(BaseModel):
    """发布清单：资源版本、配置、依赖闭包、审批与行版本 CAS 的权威对象。

    扩展字段语义：
        schema_ref: 本清单声明遵循的 schema 引用（供依赖方 schema 匹配）。
        capabilities: 本版本提供的能力集合（供依赖方能力匹配）。
        required_capabilities: 本版本要求依赖闭包至少提供的能力集合。
        pinned_closure/closure_digest: 校验通过后固定的全部传递依赖及其摘要。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    manifest_id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    resource_kind: str
    resource_key: str
    version: str
    config: dict[str, Any]
    dependencies: tuple[ManifestDependency, ...] = ()
    state: ReleaseState = ReleaseState.DRAFT
    content_digest: str = ""
    approved_by: UUID | None = None
    approved_digest: str | None = None
    approved_at: datetime | None = None
    approval_expires_at: datetime | None = None
    row_version: int = Field(default=1, ge=1)
    schema_ref: str | None = None
    schema_digest: str | None = None
    capabilities: tuple[str, ...] = ()
    required_capabilities: tuple[str, ...] = ()
    pinned_closure: tuple[PinnedDependency, ...] = ()
    closure_digest: str = ""

    def compute_digest(self) -> str:
        """计算配置+声明依赖+固定闭包+能力/schema 的规范内容指纹。

        返回:
            str: SHA-256 十六进制摘要；审批与 active binding 都绑定该值，
            任一方内容漂移（含解析后的依赖闭包）都会导致绑定失效。
        """
        payload = {
            "resource_kind": self.resource_kind,
            "resource_key": self.resource_key,
            "version": self.version,
            "config": self.config,
            "dependencies": [d.model_dump(mode="json") for d in self.dependencies],
            "schema_ref": self.schema_ref,
            "schema_digest": self.schema_digest,
            "capabilities": list(self.capabilities),
            "required_capabilities": list(self.required_capabilities),
            "pinned_closure": [p.model_dump(mode="json") for p in self.pinned_closure],
        }
        return _sha256(_canonical_json(payload))


class ActiveBinding(BaseModel):
    """租户级活跃绑定：租户×资源键 → manifest（原子 CAS 切换对象）。

    row_version 每次切换自增，调用方可携带 expected_row_version 做乐观
    并发控制；冲突以 ``STALE_FENCE`` 拒绝而不是覆盖。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: UUID
    resource_kind: str
    resource_key: str
    manifest_id: UUID
    manifest_digest: str
    row_version: int = Field(ge=1)


class ConfigFieldSpec(BaseModel):
    """配置 schema 的单字段规格（类型、必填、枚举、范围/模式、数组元素类型）。

    仅覆盖 WP-018 所需的 JSON 配置子集：不承载任意可执行 schema，避免
    通过 schema 注入代码/表达式；未知字段由 ``allow_extra_fields`` 控制。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    type: ConfigValueType
    required: bool = False
    enum: tuple[Any, ...] | None = None
    minimum: float | None = None
    maximum: float | None = None
    pattern: str | None = None
    items_type: Literal["string", "integer", "number", "boolean"] | None = None
    max_length: int | None = Field(default=None, ge=0, le=65536, description="string 最大字符数")
    max_items: int | None = Field(default=None, ge=0, le=4096, description="array 最大元素数")


class ConfigSchema(BaseModel):
    """配置 schema：字段规格 + Agent 私有覆盖白名单 + 所需能力。

    ``overridable_fields`` 是逐 Agent 私有覆盖的显式白名单；安全/权限/
    版本/数据分级/预算/审计/外部 API 等受保护字段绝不允许进入白名单
    （注册与覆盖校验双重拒绝）。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_id: str
    version: str
    fields: dict[str, ConfigFieldSpec] = Field(default_factory=dict)
    overridable_fields: tuple[str, ...] = ()
    allow_extra_fields: bool = False
    required_capabilities: tuple[str, ...] = ()

    def compute_digest(self) -> str:
        """计算 schema 定义的规范摘要（校验时绑定，防止 schema 漂移）。

        返回:
            str: SHA-256 十六进制摘要。
        """
        return _sha256(_canonical_json(self.model_dump(mode="json")))

    def schema_ref(self) -> str:
        """返回 schema 的公开引用文本 ``schema_id@version``。

        返回:
            str: 依赖方声明 ``required_schema`` 时使用的规范引用。
        """
        return f"{self.schema_id}@{self.version}"


class ConfigRevision(BaseModel):
    """配置 revision：草稿→验证→审批→发布的不可变配置快照。

    同一 (tenant, config_key, revision) 一旦登记即不可复用（含已撤销
    版本），内容摘要覆盖 tenant/config_key/revision/config；schema 绑定
    与审批 digest 在验证/审批后固定。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    revision_id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    config_key: str = Field(min_length=1, max_length=128)
    revision: int = Field(ge=1)
    config: dict[str, Any]
    state: ReleaseState = ReleaseState.DRAFT
    content_digest: str = ""
    schema_id: str | None = None
    schema_version: str | None = None
    schema_digest: str | None = None
    approved_by: UUID | None = None
    approved_digest: str | None = None
    approved_at: datetime | None = None
    approval_expires_at: datetime | None = None
    row_version: int = Field(default=1, ge=1)

    def compute_digest(self) -> str:
        """计算配置 revision 的规范内容摘要。

        返回:
            str: 覆盖 tenant/config_key/revision/config 的 SHA-256 摘要。
        """
        payload = {
            "tenant_id": str(self.tenant_id),
            "config_key": self.config_key,
            "revision": self.revision,
            "config": self.config,
            # schema 绑定（验证时写入）纳入内容摘要与审批绑定，防止换 schema。
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "schema_digest": self.schema_digest,
        }
        return _sha256(_canonical_json(payload))


class ConfigBinding(BaseModel):
    """配置活跃绑定：租户×config_key → 已发布 ConfigRevision（CAS）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: UUID
    config_key: str
    revision_id: UUID
    revision_digest: str
    row_version: int = Field(ge=1)


class AgentBinding(BaseModel):
    """逐 Agent 活跃绑定：显式 opt-in 后固定到某个已发布清单。

    共享版本切换（租户级 ActiveBinding）不会修改本表；未显式 opt-in 的
    Agent 不受共享升级影响。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: UUID
    agent_key: str = Field(min_length=1, max_length=128)
    resource_kind: str
    resource_key: str
    manifest_id: UUID
    manifest_digest: str
    row_version: int = Field(ge=1)


class RolloutState(StrEnum):
    """灰度状态：观察中/已扩量完成/暂停/已取消回滚/基准失败自动停止。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    OBSERVING = "observing"
    COMPLETED = "completed"
    PAUSED = "paused"
    ROLLED_BACK = "rolled_back"
    AUTO_STOPPED = "auto_stopped"


class ReleaseRollout(BaseModel):
    """逐 Agent 灰度：明确 tenant/agent/流量/观察时间/基准/回滚条件。

    观察期间按流量确定性分桶路由到候选版本；Agent 活跃绑定保持不变，
    直到观察期结束且显式完成扩量才 CAS 切换。基准回归失败 → AUTO_STOPPED，
    停止向候选版本分流；回滚只可能回到仍合法（未撤销/未暂停）的旧版本。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    rollout_id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    agent_key: str
    resource_kind: str
    resource_key: str
    manifest_id: UUID
    previous_manifest_id: UUID
    previous_binding_row_version: int = Field(ge=1)
    traffic_percent: int = Field(ge=1, le=100)
    baseline_ref: str = Field(min_length=1)
    observation_seconds: int = Field(gt=0)
    rollback_condition: str = Field(min_length=1)
    state: RolloutState = RolloutState.OBSERVING
    started_at: datetime
    observation_ends_at: datetime
    row_version: int = Field(default=1, ge=1)
    rollback_blocked_reason: str | None = None


class RunReleasePin(BaseModel):
    """运行级发布固定：run × 资源 → 解析时刻的 manifest 及摘要（不可漂移）。

    同一 run 的同一资源只固定一次；后续扩量/切换不会改写本记录，而安全
    停用（revoked）仍通过实时读取清单状态生效。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: UUID
    run_id: UUID
    agent_key: str
    resource_kind: str
    resource_key: str
    manifest_id: UUID
    manifest_digest: str
    pinned_at: datetime


ImpactStatus = Literal[
    "already_active",
    "unchanged_requires_opt_in",
    "rollout_in_progress",
    "unsubscribed_no_effect",
]


class AgentImpact(BaseModel):
    """单个 Agent 的独立受影响结论（共享升级默认不自动生效）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    agent_key: str
    current_manifest_id: UUID | None = None
    current_version: str | None = None
    status: ImpactStatus = "unchanged_requires_opt_in"
    rollout_id: UUID | None = None


class ImpactReport(BaseModel):
    """某候选清单对已绑定 Agent 的影响分析（逐 Agent 独立计算）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: UUID
    manifest_id: UUID
    resource_kind: str
    resource_key: str
    candidate_version: str
    opt_in_required: bool = True
    agents: tuple[AgentImpact, ...] = ()


# 实时权限活检端口：每次解析（含固定版本/在途运行）均优先调用；
# 返回 False 或抛 DomainError 即拒绝，绝不因清单固定而绕过实时权限。
AuthorizationProbe = Callable[[UUID, str, str, ReleaseManifest], bool]

__all__ = [
    "ActiveBinding",
    "AgentBinding",
    "AgentImpact",
    "AuthorizationProbe",
    "ConfigBinding",
    "ConfigFieldSpec",
    "ConfigRevision",
    "ConfigSchema",
    "ConfigValueType",
    "ImpactReport",
    "ImpactStatus",
    "ManifestDependency",
    "PinnedDependency",
    "ReleaseManifest",
    "ReleaseRollout",
    "ReleaseState",
    "RolloutState",
    "RunReleasePin",
    "closure_digest",
]
