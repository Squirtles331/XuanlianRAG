"""M11 模块内部的不可变元数据与事务状态。

约束：不修改公共契约；版本正文只增不改，状态使用替换对象推进。
边界：这些对象不是数据库表；持久化适配及迁移仍由 A10 确认。
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class ScopeKind(StrEnum):
    """定义知识范围类型。

    约束：公共范围也必须显式授权。
    边界：类型标记不产生跨租户读取权。
    """

    PUBLIC = "public"
    ENTERPRISE = "enterprise"
    PROJECT = "project"
    PERSONAL = "personal"
    AGENT = "agent"


class State(StrEnum):
    """限制文档生命周期状态。

    约束：只有扫描通过可 READY，只有索引核验通过可 PUBLISHED。
    边界：撤销和删除为终态，失败版本不替换合法旧版。
    """

    QUARANTINED = "QUARANTINED"
    READY = "READY"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"
    REVOKED = "REVOKED"
    DELETED = "DELETED"


class FrozenModel(BaseModel):
    """统一内部模型的严格字段规则。

    约束：拒绝额外字段，实例不可原地修改。
    边界：更新操作仍须领域状态检查，不以模型替换代替授权。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")


class Context(FrozenModel):
    """携带由身份端口验证的请求关联信息。

    约束：领域服务每次重新调用授权端口，不信任调用者自报的权限。
    边界：本对象不是身份认证凭据，不能直接暴露为 HTTP 输入。
    """

    tenant_id: UUID
    actor_id: UUID
    project_id: UUID | None = None
    agent_id: UUID | None = None
    trace_id: UUID
    deadline_at: AwareDatetime


class KnowledgeSpace(FrozenModel):
    """绑定空间所有权、范围和保留上限。

    约束：项目和 Agent 空间必须提供对应标识。
    边界：个人所有者或共享受益人仍需权限端口显式许可。
    """

    id: UUID
    tenant_id: UUID
    owner_id: UUID
    kind: ScopeKind
    project_id: UUID | None = None
    agent_id: UUID | None = None
    retention_until: AwareDatetime
    created_at: AwareDatetime
    revision: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def validate_scope(self) -> "KnowledgeSpace":
        """核对范围标识和生命周期。

        约束：范围字段不得留空或混用；保留必须晚于创建。
        边界：无权限判定副作用，非法模型直接拒绝。
        """
        if (self.kind == ScopeKind.PROJECT) != (self.project_id is not None):
            raise ValueError("项目空间必须且仅能携带项目标识")
        if (self.kind == ScopeKind.AGENT) != (self.agent_id is not None):
            raise ValueError("Agent 空间必须且仅能携带 Agent 标识")
        if self.retention_until <= self.created_at:
            raise ValueError("保留期限必须晚于创建时间")
        return self


class Upload(FrozenModel):
    """约束上传命令的有限输入。

    约束：正文独立传递，命令摘要绑定全部元数据及正文哈希。
    边界：文件名只作元数据，从不作为文件路径；类型错误由适配入口处理。
    """

    document_id: UUID
    filename: str = Field(min_length=1, max_length=160)
    media_type: str = Field(min_length=1, max_length=100)
    source_ref: str = Field(min_length=1, max_length=512)
    classification: int = Field(ge=1, le=4, strict=True)
    retention_until: AwareDatetime
    idempotency_key: UUID
    expected_version: int = Field(ge=0, strict=True)


class DocumentVersion(FrozenModel):
    """保存版本与原件的不可变绑定。

    约束：hash、来源、所有者、分类和版本永远绑定同一原件。
    边界：blob_id 是内部引用，接口适配不得将隔离目录位置暴露给用户。
    """

    id: UUID
    tenant_id: UUID
    space_id: UUID
    document_id: UUID
    version: int = Field(ge=1)
    row_version: int = Field(default=1, ge=1)
    blob_id: UUID
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size: int = Field(gt=0)
    filename: str
    media_type: str
    source_ref: str
    owner_id: UUID
    classification: int = Field(ge=1, le=4)
    retention_until: AwareDatetime
    created_at: AwareDatetime
    trace_id: UUID
    state: State = State.QUARANTINED
    failure_code: str | None = None
    scanner_revision: str | None = None
    generation_id: UUID | None = None


class GenerationRef(FrozenModel):
    """保存索引端口核验后的精确引用。

    约束：同租户、空间、版本和 hash，数量必须匹配且有验证记录。
    边界：调用者不能直接提交此对象作为已核验凭据。
    """

    id: UUID
    tenant_id: UUID
    space_id: UUID
    version_id: UUID
    sha256: str
    expected_count: int = Field(gt=0)
    actual_count: int = Field(ge=0)
    verification_ref: str = Field(min_length=1)


class Binding(FrozenModel):
    """将目标空间链接到原版资料。

    约束：同租户显式共享，读取时同时活检两侧权限与原版状态。
    边界：不复制正文，不把链接作为权限授予，不支持跨租户隐式共享。
    """

    id: UUID
    tenant_id: UUID
    target_space_id: UUID
    version_id: UUID
    created_by: UUID
    trace_id: UUID


@dataclass
class CatalogState:
    """定义一个原子事务需要加载的目录状态。

    约束：适配器必须串行化或 CAS 并原子提交这些记录与审计、墓碑。
    边界：领域服务不实例化数据库，不宣称内存结构是 PG 权威。
    """

    spaces: dict[UUID, KnowledgeSpace] = field(default_factory=dict)
    versions: dict[UUID, DocumentVersion] = field(default_factory=dict)
    bindings: dict[UUID, Binding] = field(default_factory=dict)
    commands: dict[tuple[UUID, UUID, UUID, UUID], tuple[str, UUID]] = field(default_factory=dict)
    tombstones: dict[tuple[UUID, UUID, UUID], datetime] = field(default_factory=dict)
    events: list[tuple[UUID, UUID, UUID, str, UUID]] = field(default_factory=list)
