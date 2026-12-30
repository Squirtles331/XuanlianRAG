"""M01 审计：append-only 审计事件与脱敏（WP-013/014）。

实现 M01-R02：
- 一切拒绝/放行决策写入 audit_event（append-only，禁改写删除）。
- 审计内容脱敏：声明/细节中的敏感字段掩码（复用 bootstrap.logging
  脱敏表），无 secret/原文入库（M01-R02、05 安全约束）。
- 关联 ID：decision/grant/run/task/trace 贯穿，满足追溯要求。
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from industrial_ai.bootstrap.logging import sanitize


class AuditEvent(BaseModel):
    """审计事件（append-only；禁止更新删除）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    event_id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    actor_id: UUID
    action: str
    object_ref: str
    allowed: bool
    reason: str
    details: dict[str, Any] = Field(default_factory=dict)
    trace_id: UUID | None = None
    created_at: datetime | None = None


def mask_sensitive(details: dict[str, Any]) -> dict[str, Any]:
    """递归掩码审计细节中的敏感字段（无 secret 入库）。

    复用 bootstrap.logging.sanitize（与运行日志同一脱敏真源）。
    """
    return sanitize(details)


class AuditWriter:
    """审计写入器：内存收集器基线 + 仓储注入（生产写 governance.audit_event）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self) -> None:
        """初始化内存缓冲（测试基线；生产实现经仓储持久化）。"""
        self._events: list[AuditEvent] = []

    def record(
        self,
        tenant_id: UUID,
        actor_id: UUID,
        action: str,
        object_ref: str,
        allowed: bool,
        reason: str,
        details: dict[str, Any] | None = None,
        trace_id: UUID | None = None,
        at: datetime | None = None,
    ) -> AuditEvent:
        """记录一条审计事件（细节先脱敏再入库）。

        返回:
            AuditEvent: 已记录事件。
        """
        event = AuditEvent(
            tenant_id=tenant_id,
            actor_id=actor_id,
            action=action,
            object_ref=object_ref,
            allowed=allowed,
            reason=reason,
            details=mask_sensitive(details or {}),
            trace_id=trace_id,
            created_at=at,
        )
        self._events.append(event)
        return event

    def events(self) -> tuple[AuditEvent, ...]:
        """读取已缓冲事件（测试断言用）。

        返回: tuple[AuditEvent, ...]。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return tuple(self._events)
