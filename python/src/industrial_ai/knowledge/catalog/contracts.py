"""知识目录第一版合同。

上传只携带文件、来源和已分配的资源标识。主体、项目、密级、保留期、
扫描结果和发布凭据只从服务端取得。命令和回执均拒绝未知字段。
"""

import base64
import binascii
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.contracts import DataLevel

type Revision = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
type Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class _Contract(BaseModel):
    """限制协议扩展和命令可变性。

    防止客户端偷偷提交租户、审批等额外字段或更改已校验的命令。
    """

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class ScopeKind(StrEnum):
    """资料的用途范围。

    公共资料同样受租户和项目的显式授权限制，不存在匿名访问。
    """

    PUBLIC = "public"
    ENTERPRISE = "enterprise"
    PROJECT = "project"
    PERSONAL = "personal"
    AGENT = "agent"


class State(StrEnum):
    """目录可见的原版生命周期。

    READY 只表示原件可进入后续处理，索引核验与发布是单独步骤。
    """

    QUARANTINED = "QUARANTINED"
    READY = "READY"
    PUBLISHED = "PUBLISHED"
    REVOKED = "REVOKED"
    DELETED = "DELETED"


class CreateSpace(_Contract):
    """新建一个资料空间。

    项目由请求上下文绑定。智能体空间必须附带授权对象的精确标识。
    """

    name: str = Field(min_length=1, max_length=128)
    kind: ScopeKind
    agent_id: UUID | None = None

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        """限制用途与智能体的组合。

        规范名称避免控制字符和空白名称造成目录混淆。
        """
        if (self.kind == ScopeKind.AGENT) != (self.agent_id is not None):
            raise ValueError("智能体绑定与空间类型不符")
        if not self.name.isprintable() or self.name.strip() != self.name:
            raise ValueError("空间名称无效")
        return self


class KnowledgeSpace(CreateSpace):
    """目录中的空间摘要。

    修订号每次变更共享规则都会增加，用于并发控制。
    """

    space_id: UUID
    project_id: UUID
    owner_id: UUID
    revision: Revision


class SpacePage(_Contract):
    """已授权的空间页。

    游标只能指向本页已返回的对象。
    """

    items: list[KnowledgeSpace]
    next_cursor: UUID | None


class ShareSpace(_Contract):
    """由所有者显式挂接或撤销同项目主体的共享。

    共享仅增加候选可见性，读取仍逐次与 M01 和批准范围取交。
    """

    subject_id: UUID
    active: bool = Field(strict=True)
    expected_revision: Revision


class Binding(_Contract):
    """共享修订的公开视图。

    只返回目标和授权结果，不返回其他接收人的信息。
    """

    space_id: UUID
    subject_id: UUID
    active: bool
    revision: Revision


class _File(_Contract):
    """隔离原件，使用标准 Base64 传递。

    来源是受控记录引用，目录不会按用户提供的路径或地址读取数据。
    """

    filename: str = Field(min_length=1, max_length=255)
    media_type: str = Field(min_length=1, max_length=128)
    source_ref: UUID
    content_base64: str = Field(repr=False, min_length=4, max_length=11184812)

    def decode(self) -> bytes:
        """严格校验标准编码和填充位。

        相同原件只接受一种编码表示，便于核对命令指纹。
        """
        try:
            data = base64.b64decode(self.content_base64, validate=True)
        except (binascii.Error, ValueError):
            raise DomainError(ErrorCode.DOC_CORRUPT, "无效的原件编码") from None
        if base64.b64encode(data).decode("ascii") != self.content_base64:
            raise DomainError(ErrorCode.DOC_CORRUPT, "原件编码不规范")
        return data


class Upload(_File):
    """首次登记原件。

    文档、原版和存储引用标识均由服务端分配。
    """

    space_id: UUID


class AddVersion(_File):
    """在指定文档的现有修订上追加原版。

    旧版本不会因为上传或处理新版本而自动撤销。
    """

    expected_revision: Revision


class VersionCommand(_Contract):
    """只接受精确的版本定位和文档级并发前置条件。

    不接受由外部声明的扫描结果、索引就绪状态或审批信息。
    """

    version_id: UUID
    expected_revision: Revision


class ReindexCommand(VersionCommand):
    """将指定原版切换到一个已完成构建和核验的候选代际。

    目标编号只用于定位。版本归属、投影状态和有效签核必须由主库端口复核。
    """

    target_generation_id: UUID


class DocumentVersion(_Contract):
    """原版元数据。

    修订号属于文档，版本序号属于不可变原件。没有存储路径、内部摘要或原文。
    """

    space_id: UUID
    document_id: UUID
    version_id: UUID
    version: Revision
    revision: Revision
    owner_id: UUID
    filename: str
    media_type: str
    source_ref: UUID
    size: int
    retain_until: datetime
    classification: DataLevel | None
    state: State
    generation_id: UUID | None


class VersionProgress(_Contract):
    """只列出一个精确原版的已登记事实。

    目录状态与解析修订相互独立，不能由 READY 推断解析、索引或发布成功。
    """

    document_id: UUID
    version_id: UUID
    state: State
    parsed: bool


class BatchProgress(_Contract):
    """按请求次序返回本批原版的处理进度。

    统计已通过扫描和已有当前解析修订的数量，不推测失败原因或后台运行状态。
    """

    items: tuple[VersionProgress, ...] = Field(min_length=1, max_length=20)
    scanned: int
    parsed: int


class Original(_Contract):
    """处理端口必须绑定的原始对象和安全域。

    每次扫描或核验都由主库重建，外部请求无法指定这些字段。
    """

    tenant_id: UUID
    project_id: UUID
    space_id: UUID
    document_id: UUID
    version_id: UUID
    digest: Digest


class ScanReceipt(_Contract):
    """可信扫描服务返回的本地安全判定和分类。

    回执只适用于该份原件，拒绝将未知结果或字符串当作安全。
    """

    original: Original
    receipt_id: UUID
    clean: bool = Field(strict=True)
    classification: DataLevel


class GenerationRef(_Contract):
    """由索引核验和发布授权端口联合给出的证明引用。

    已构建、可见性及内容核验、审批缺一不可，引用须与原件和密级一致。
    """

    original: Original
    classification: DataLevel
    generation_id: UUID
    approval_id: UUID
    built: bool = Field(strict=True)
    verified: bool = Field(strict=True)
    approved: bool = Field(strict=True)
