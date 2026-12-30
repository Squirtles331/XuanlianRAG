"""智能体注册表的 OpenAPI 成功响应定义。

按业务操作区分定义、修订和用途绑定，避免把修订号、并发版本和固定发布标识混用。
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from industrial_ai.runtime.agent_registry.contracts import RevisionSpec

_Version = Annotated[int, Field(ge=1, description="同一智能体内从 1 开始递增的修订序号")]
_Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$", description="不可变修订的规范内容摘要")]


class AgentSummary(BaseModel):
    """当前可见的智能体定义。

    返回的状态只描述定义是否已注销，启用状态不代表已存在可执行的发布版本。
    """

    agent_id: UUID
    agent_key: str = Field(description="租户内唯一的稳定键")
    name: str
    owner_id: UUID = Field(description="由经验证主体确定的所有者")
    visibility: Literal["project"]
    status: Literal["active", "retired"]
    row_version: int = Field(ge=1, description="定义的乐观锁版本，注销时用于并发检查")


class AgentPage(BaseModel):
    """按权限过滤后的定义列表。

    若仍有后续结果，使用本次响应的游标请求下一页。
    """

    items: list[AgentSummary]
    next_cursor: UUID | None = Field(description="下一页游标，末页为 null")


class RevisionSummary(BaseModel):
    """追加不可变修订后的标识与摘要。

    修订序号与定义的并发版本分别返回。
    """

    agent_id: UUID
    revision_id: UUID
    version: _Version
    digest: _Digest
    row_version: int = Field(ge=1, description="智能体定义的并发版本")


class RevisionDetail(RevisionSummary):
    """指定修订的完整配置与固定依赖。

    内容仅对具有该定义查看权限的调用者可见。
    """

    definition: RevisionSpec


class RevisionValidation(BaseModel):
    """修订校验通过的结果及待发布清单。

    仅证明本次检查通过，不能凭此结果启动运行或代替 M04 审批。
    """

    valid: Literal[True]
    manifest: dict[str, Any] = Field(description="供联合发布使用的候选清单")


class ReleaseBinding(BaseModel):
    """修订与已发布清单在当前项目中的用途绑定。

    绑定不授予访问权限，后续使用需再次校验主体及全部依赖。
    """

    agent_id: UUID
    release_id: UUID = Field(description="后续运行使用的固定发布标识")
    manifest_id: UUID = Field(description="M04 已发布的联合清单引用")
    revision_id: UUID
    purpose: str = Field(min_length=1, max_length=64)
    scope_type: Literal["project"]
    scope_id: UUID = Field(description="绑定所在的项目")
    traffic_weight: Literal[100]


class ReleaseHistory(BaseModel):
    """有权查看的发布绑定。

    列表不替代使用前的实时状态检查。
    """

    items: list[ReleaseBinding]


class ResolvedAgent(ReleaseBinding):
    """按用途解析并复核的发布及其修订。

    返回固定版本，调用者不应在后续步骤中重新解析浮动别名。
    """

    version: _Version
    digest: _Digest
    definition: RevisionSpec
