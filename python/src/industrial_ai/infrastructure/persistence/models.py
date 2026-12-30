"""ORM 模型：S01 已实现域的权威表（specs/contracts/06/08 冻结基线）。

范围约束（08："不要提前在数据库中建立尚未实现的假业务表"）：
本文件仅包含 S01 底座真实使用的运行时与投递表：
task、task_run、step_run、step_attempt、runtime_variable、task_event、
human_action_request、execution_receipt、outbox_event、outbox_delivery、
inbox_receipt。业务域表（agents/workflows/knowledge 等）随所属模块开发
逐步建立并经迁移评审。

字段遵循 08 公共字段基线：UUID 主键、tenant_id 非空、UTC timestamptz、
revision≥1、row_version（CAS）、status 枚举。
"""

from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

UTC_NOW = func.now()


def new_uuid() -> UUID:
    """生成 UUIDv4 主键（08：主键 UUID）。

    返回: UUID。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    return uuid4()


# sqlite 不支持 BIGINT 自增主键（仅 INTEGER），测试路径使用整型变体；
# PG 生产路径仍为 BigInteger（06 冻结：seq/计数用大整型）。
BigIntPK = BigInteger().with_variant(Integer, "sqlite")


class Base(DeclarativeBase):
    """全部 ORM 模型的声明基类。

    注意：Python 3.14 + SQLAlchemy 2.1 必须使用 PEP 649 原生注解，
    禁止本文件及任何 ORM 模块使用 `from __future__ import annotations`。
    """


class TaskStatus(StrEnum):
    """Task 状态（Task 只记录请求，执行权威在 Run，详情投影）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    OPEN = "open"
    CLOSED = "closed"


class RunStatus(StrEnum):
    """Run 状态枚举（04_RUNTIME_COLLABORATION.md 状态机冻结值）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    CREATED = "created"
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_CHILD = "waiting_child"
    WAITING_HUMAN = "waiting_human"
    PAUSED = "paused"
    CANCEL_REQUESTED = "cancel_requested"
    WAITING_RECONCILIATION = "waiting_reconciliation"
    SUCCEEDED = "succeeded"
    PARTIAL_SUCCEEDED = "partial_succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepStatus(StrEnum):
    """Step 状态枚举（04 冻结值；SKIPPED 仅由未选中分支传播）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    PENDING = "pending"
    READY = "ready"
    DISPATCHED = "dispatched"
    RUNNING = "running"
    WAITING_CHILD = "waiting_child"
    WAITING_HUMAN = "waiting_human"
    RETRY_WAIT = "retry_wait"
    WAITING_RECONCILIATION = "waiting_reconciliation"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class OutboxStatus(StrEnum):
    """Outbox 投递状态（06：每 target 独立 delivery）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    PENDING = "pending"
    LEASED = "leased"
    DELIVERED = "delivered"
    FAILED = "failed"


class HumanActionState(StrEnum):
    """人工待办状态（CAS PENDING→DECIDED/EXPIRED/CANCELLED）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    PENDING = "pending"
    DECIDED = "decided"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class TenantMixin:
    """租户混合列：全部租户对象 tenant_id 非空（06 强制）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    tenant_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)


class TimestampMixin:
    """时间戳混合列：UTC timestamptz（08 公共字段）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=UTC_NOW, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=UTC_NOW, onupdate=UTC_NOW, nullable=False
    )


class Task(Base, TenantMixin, TimestampMixin):
    """用户请求记录表（Task 只记录请求/类型/关联，不承载执行状态）。

    约束：tenant+owner+action+idempotency_key 唯一（08）；异 payload 返回 409。
    """

    __tablename__ = "task"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=new_uuid)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    owner: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    request_type: Mapped[str] = mapped_column(String(64), nullable=False)
    project_id: Mapped[UUID | None] = mapped_column(Uuid())
    agent_id: Mapped[UUID | None] = mapped_column(Uuid())
    purpose: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[TaskStatus] = mapped_column(String(16), default=TaskStatus.OPEN, nullable=False)

    __table_args__ = (
        Index("uq_task_idem", "tenant_id", "owner", "request_type", "idempotency_key", unique=True),
        Index("ix_task_status", "status"),
    )


class TaskRun(Base, TenantMixin, TimestampMixin):
    """运行真源表（M09 唯一运行权威；run 状态唯一）。

    约束：run status 合法 CAS；root/status/updated 索引（08）。
    """

    __tablename__ = "task_run"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=new_uuid)
    task_id: Mapped[UUID] = mapped_column(ForeignKey("task.id"), nullable=False)
    root_run_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    parent_run_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    run_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    row_version: Mapped[int] = mapped_column(BigInteger, default=1, server_default="1")
    retry_of: Mapped[UUID | None] = mapped_column(Uuid())
    trace_id: Mapped[UUID | None] = mapped_column(Uuid())
    release_id: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    status: Mapped[RunStatus] = mapped_column(String(32), default=RunStatus.CREATED, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    terminal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_run_root_status", "root_run_id", "status"),
        Index("ix_run_updated", "updated_at"),
    )


class StepRun(Base, TenantMixin, TimestampMixin):
    """步骤表：step 是 run 内节点的逻辑出现（run+node+occurrence 唯一，08）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    __tablename__ = "step_run"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=new_uuid)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("task_run.id"), nullable=False)
    logical_node_id: Mapped[str] = mapped_column(String(128), nullable=False)
    occurrence: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    step_status: Mapped[StepStatus] = mapped_column(
        String(32), default=StepStatus.PENDING, nullable=False
    )
    input_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    output_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    effect_policy: Mapped[str] = mapped_column(String(32), nullable=False)

    __table_args__ = (
        Index("uq_step_node", "run_id", "logical_node_id", "occurrence", unique=True),
    )


class StepAttempt(Base, TenantMixin, TimestampMixin):
    """尝试表：step+attempt_no 唯一；lease/fence 支撑并发安全领取（08）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    __tablename__ = "step_attempt"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=new_uuid)
    step_id: Mapped[UUID] = mapped_column(ForeignKey("step_run.id"), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fence: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)

    __table_args__ = (
        Index("uq_attempt_no", "step_id", "attempt_no", unique=True),
        Index("ix_attempt_expired", "status", "lease_expires"),
    )


class RuntimeVariable(Base, TenantMixin):
    """运行变量表：CAS 单写（run+namespace+key，08）；跨分支显式 merge。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    __tablename__ = "runtime_variable"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=new_uuid)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("task_run.id"), nullable=False)
    scope_node: Mapped[str] = mapped_column(String(128), nullable=False)
    variable_key: Mapped[str] = mapped_column(String(128), nullable=False)
    value_ref: Mapped[str] = mapped_column(Text, nullable=False)
    value_schema: Mapped[str] = mapped_column(String(128), nullable=False)
    variable_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    __table_args__ = (Index("uq_variable", "run_id", "scope_node", "variable_key", unique=True),)


class TaskEvent(Base, TenantMixin):
    """事件表：PG root run 单调 seq（事务内分配），event_id=root:seq 唯一。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    __tablename__ = "task_event"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    root_run_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    event_version: Mapped[str] = mapped_column(String(16), nullable=False)
    run_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=UTC_NOW, nullable=False
    )
    # 已脱敏数据：SSE/日志均从本表读取，禁止原文/secret。
    sanitized_data: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    __table_args__ = (
        Index("uq_event_seq", "root_run_id", "seq", unique=True),
        Index("ix_event_cursor", "root_run_id", "id"),
    )


class HumanActionRequest(Base, TenantMixin, TimestampMixin):
    """人工待办表：nonce 唯一消耗一次；CAS PENDING→DECIDED/EXPIRED/CANCELLED。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    __tablename__ = "human_action_request"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=new_uuid)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("task_run.id"), nullable=False)
    subject_ref: Mapped[str] = mapped_column(Text, nullable=False)
    subject_version: Mapped[int] = mapped_column(Integer, nullable=False)
    subject_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    required_role: Mapped[str] = mapped_column(String(64), nullable=False)
    nonce_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[HumanActionState] = mapped_column(
        String(16), default=HumanActionState.PENDING, nullable=False
    )
    decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor: Mapped[UUID | None] = mapped_column(Uuid(), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExecutionReceipt(Base, TenantMixin):
    """副作用回执表：tenant+effect_key 唯一；未知 effect 不可自动完成（08）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    __tablename__ = "execution_receipt"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=new_uuid)
    effect_key: Mapped[str] = mapped_column(String(256), nullable=False)
    step_id: Mapped[UUID] = mapped_column(ForeignKey("step_run.id"), nullable=False)
    effect_slot: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_args_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    intent_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    response_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    external_idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    effect_status: Mapped[str] = mapped_column(String(32), nullable=False)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("uq_effect_key", "tenant_id", "effect_key", unique=True),)


class OutboxEvent(Base, TenantMixin):
    """Outbox 事件表：权威事务内写入，event+target 维度投递（06）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    __tablename__ = "outbox_event"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    aggregate_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=UTC_NOW, nullable=False
    )

    __table_args__ = (Index("uq_outbox_event", "event_id", unique=True),)


class OutboxDelivery(Base, TenantMixin):
    """投递状态表：event+target 唯一；lease/fence 驱动至少一次投递与幂等投影。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    __tablename__ = "outbox_delivery"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("outbox_event.event_id"), nullable=False)
    target: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[OutboxStatus] = mapped_column(
        String(16), default=OutboxStatus.PENDING, nullable=False
    )
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fence: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(String(256), nullable=True)

    __table_args__ = (
        Index("uq_delivery", "event_id", "target", unique=True),
        Index("ix_delivery_pending", "status", "next_retry_at"),
    )


class InboxReceipt(Base, TenantMixin):
    """收件回执表：target+event_id 去重键，投递方幂等消费依据（06）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    __tablename__ = "inbox_receipt"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    target: Mapped[str] = mapped_column(String(64), nullable=False)
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=UTC_NOW, nullable=False
    )
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (Index("uq_inbox", "tenant_id", "target", "event_id", unique=True),)
