"""M01 ACL 评估器：角色绑定×资源 ACL 求交，默认拒绝（WP-013）。

实现 M01-R01：
- 授权求交：主体角色动作 ∩ 资源 ACL 显式条目；无交集即拒绝。
- 默认拒绝：任何未显式授权的组合（包括未知动作/未知角色）拒绝。
- 对象版本绑定：授权可绑定对象版本，版本不匹配拒绝（撤权/旧版本重放）。
- 策略版本：决策携带 policy_revision；实时二次校验用当前版本比对。
- 主席权防线：supervisor/管理角色不能跨租户，不能给自己提权。
- 用户可见（can_view）与模型可外发（can_egress）独立判定。
- 拒绝/放行决策经可注入审计端口（AuditWriter）自动记录（M01-R02）。
"""

from contextlib import suppress
from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import BaseModel

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.audit import AuditWriter
from industrial_ai.platform.security.contracts import (
    Action,
    PolicyDecision,
    Principal,
    Scope,
)


class AclEntry(BaseModel):
    """资源 ACL 条目：scope + 动作 + 可选对象版本绑定。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    tenant_id: UUID
    project_id: UUID | None = None
    resource_id: UUID
    subject_id: UUID | None = None
    role: str | None = None
    actions: frozenset[Action]
    required_object_version: str | None = None


class ResourceAcl:
    """单一资源的 ACL 视图（由仓储按当前 policy_revision 加载）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        entries: list[AclEntry],
        object_version: str,
        policy_revision: int,
    ) -> None:
        """初始化资源 ACL。

        参数:
            entries: ACL 条目（同租户内）。
            object_version: 资源当前版本（版本绑定校验依据）。
            policy_revision: 当前策略版本（实时二次校验依据）。
        """
        self.entries = entries
        self.object_version = object_version
        self.policy_revision = policy_revision


class AclEvaluator:
    """权限求交评估器：默认拒绝，判定携带原因与版本。

    拒绝/放行决策经可注入审计端口（AuditWriter）自动记录；审计为
    best-effort，失败不得吞掉或替换原始 fail-closed 拒绝。
    """

    def __init__(self, audit: AuditWriter | None = None) -> None:
        """初始化评估器。

        参数:
            audit: 可选审计端口；None 时不审计（向后兼容，AclEvaluator()
                无参调用仍可用）。
        """
        self._audit = audit

    def evaluate(
        self,
        principal: Principal,
        scope: Scope,
        action: Action,
        acl: ResourceAcl,
        object_version: str | None = None,
        egress: bool = False,
        now: datetime | None = None,
    ) -> PolicyDecision:
        """判定主体对资源执行动作是否允许。

        参数:
            principal: 已验证主体。
            scope: 请求范围。
            action: 请求动作。
            acl: 资源当前 ACL 视图。
            object_version: 请求针对的对象版本（授权版本绑定时必须匹配）。
            egress: 是否为模型可外发路径（与用户可见权限分离判定）。
            now: 当前时刻（principal 过期检查）。

        返回:
            PolicyDecision: 携带 policy_revision 的判定结果。

        异常:
            DomainError: 决策被拒绝时以 ACL_DENIED 抛出（拒绝自动审计）。
        """
        now = now or datetime.now(UTC)
        # 1. 租户隔离：跨租户无条件拒绝（supervisor 也不例外）。
        if scope.tenant_id != principal.tenant_id:
            raise self._deny(principal, scope, action, "跨租户访问拒绝")
        # 2. 主体有效期。
        if principal.expires_at is not None and principal.expires_at <= now:
            raise self._deny(principal, scope, action, "主体凭据已过期")
        # 3. 实时策略版本二次校验：撤权/降级后旧 Principal 立即失效。
        if principal.policy_revision != acl.policy_revision:
            raise self._deny(principal, scope, action, "策略版本已变更，需重新授权")
        # 4. 授权求交：主体角色动作 ∩ ACL 条目动作（subject 或 role 匹配）。
        held: set[Action] = set()
        for role in principal.roles:
            held |= ROLE_ACTIONS.get(role, set())
        # 批量查询不能把某一资源的动作拼到另一资源上。旧的单对象
        # 调用可以省略资源号，但只有视图明确绑定一个对象才允许推断。
        resource = scope.resource_id
        if resource is None:
            candidates = {entry.resource_id for entry in acl.entries}
            if len(candidates) != 1:
                raise self._deny(principal, scope, action, "授权对象不唯一")
            resource = candidates.pop()
        if object_version is not None and object_version != acl.object_version:
            raise self._deny(principal, scope, action, "授权绑定对象版本不匹配")
        allowed_actions: set[Action] = set()
        for entry in acl.entries:
            if entry.resource_id != resource:
                continue
            if entry.required_object_version not in (None, acl.object_version):
                continue
            subject_match = (
                entry.subject_id == principal.principal_id
                if entry.subject_id is not None
                else entry.role in principal.roles and entry.subject_id is None
            )
            tenant_match = entry.tenant_id == principal.tenant_id
            project_match = entry.project_id is None or entry.project_id == scope.project_id
            if subject_match and tenant_match and project_match:
                allowed_actions |= entry.actions
        effective = held & allowed_actions
        # 5. 外发路径使用独立权限位（can_egress 与 can_view 分离）。
        if egress and Action.EGRESS not in effective:
            raise self._deny(principal, scope, action, "模型可外发权限不足")
        if action not in effective:
            raise self._deny(principal, scope, action, f"动作 {action.value} 未授权（默认拒绝）")
        # 放行决策同样记录审计（best-effort），reason 与返回判定一致。
        self._audit_record(
            tenant_id=principal.tenant_id,
            actor_id=principal.principal_id,
            action=action.value,
            object_ref=str(resource),
            allowed=True,
            reason="授权求交通过",
        )
        return PolicyDecision(
            allowed=True,
            reason="授权求交通过",
            policy_revision=acl.policy_revision,
            decision_id=uuid4(),
        )

    def _deny(
        self,
        principal: Principal,
        scope: Scope,
        action: Action,
        reason: str,
    ) -> DomainError:
        """构造拒绝错误并记录审计（best-effort）。

        边界：审计失败不影响拒绝；统一 ACL_DENIED，携带可诊断原因。
        """
        self._audit_record(
            tenant_id=principal.tenant_id,
            actor_id=principal.principal_id,
            action=action.value,
            object_ref=str(scope.resource_id or scope.tenant_id),
            allowed=False,
            reason=reason,
        )
        return DomainError(ErrorCode.ACL_DENIED, reason)

    def _audit_record(
        self,
        *,
        tenant_id: UUID,
        actor_id: UUID,
        action: str,
        object_ref: str,
        allowed: bool,
        reason: str,
    ) -> None:
        """经注入审计端口记录事件（best-effort）。

        边界：audit 未注入（None）时跳过；audit.record 异常被隔离，不得吞掉
        或替换原始 fail-closed 拒绝（M01-R02 安全优先）。
        """
        if self._audit is None:
            return
        with suppress(Exception):
            self._audit.record(
                tenant_id=tenant_id,
                actor_id=actor_id,
                action=action,
                object_ref=object_ref,
                allowed=allowed,
                reason=reason,
            )


# 角色→动作基线（与 identity.py 保持同一映射真源：此模块为权威，identity 导入）。
from industrial_ai.platform.security.identity import ROLE_ACTIONS  # noqa: E402
