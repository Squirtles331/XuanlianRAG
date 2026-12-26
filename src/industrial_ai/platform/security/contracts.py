"""M01 安全与治理公共契约（specs/modules/M01 + 05_MODEL_SECURITY_RELEASE）。

契约对象：Principal、Delegation、PolicyDecision、EgressGrant。
强制语义（M01-R01/R02）：
- 默认拒绝：任何 scope×action×对象组合未显式授权即拒绝并审计。
- 双权限分离：用户可见（can_view）与模型可外发（can_egress）独立判定。
- 数据分级 D1~D4（05 冻结）：D1 公开批准、D2 内部批准、D3 受限默认禁止、
  D4 禁止；审批绑定对象版本/用途/目的地/有效期。
- 权限版本（policy_revision）与实时二次校验：撤权后重放必须失败。
"""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Scope(BaseModel):
    """访问范围：租户/项目/资源三元组（跨模块经授权端口传递）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    tenant_id: UUID
    project_id: UUID | None = None
    resource_id: UUID | None = None


class Action(StrEnum):
    """动作枚举（最小集合，随模块扩展保持封闭）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    READ = "read"
    WRITE = "write"
    EXECUTE = "execute"
    APPROVE = "approve"
    ADMIN = "admin"
    EGRESS = "egress"


class DataLevel(StrEnum):
    """数据分级 D1~D4（05_MODEL_SECURITY_RELEASE.md 冻结枚举）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    D1_PUBLIC = "D1_public"
    D2_INTERNAL = "D2_internal"
    D3_RESTRICTED = "D3_restricted"
    D4_PROHIBITED = "D4_prohibited"


class Principal(BaseModel):
    """已验证主体：来自身份端口的可信声明（非原始 token）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    principal_id: UUID
    tenant_id: UUID
    roles: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ()
    policy_revision: int = Field(ge=1)
    expires_at: datetime | None = None


class Delegation(BaseModel):
    """委托：范围/动作/有效期有界，可撤销；禁止超授权再委托。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    delegation_id: UUID
    grantor_id: UUID
    grantee_id: UUID
    tenant_id: UUID
    actions: frozenset[Action]
    expires_at: datetime
    policy_revision: int = Field(ge=1)


class PolicyDecision(BaseModel):
    """策略判定结果：决策必须携带原因与依据版本（审计可追溯）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    allowed: bool
    reason: str
    policy_revision: int
    decision_id: UUID


class EgressGrant(BaseModel):
    """外发授权：绑定对象版本/用途/目的地/有效期（05 D1~D4 审批基线）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    grant_id: UUID
    tenant_id: UUID
    subject_id: UUID
    object_version: str
    purpose: str
    destination: str
    max_data_level: DataLevel
    expires_at: datetime
    policy_revision: int = Field(ge=1)


class EgressDecision(BaseModel):
    """外发判定：fail-closed，无授权即拒绝并审计，携带策略版本。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    allowed: bool
    reason: str
    grant_id: UUID | None = None
    decision_id: UUID
    policy_revision: int = Field(ge=1)
