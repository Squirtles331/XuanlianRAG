"""Outbox/Inbox 投递基元与租约栅栏（WP-010）。

语义（specs/contracts/06_DATA_CONSISTENCY.md）：
- 至少一次投递：relay 领取（lease+fence）→ 投递 → 标记 delivered；
- 业务去重：目标侧以 inbox（target+event_id 唯一）幂等消费；
- 失败可恢复：投递失败记录 last_error 与 next_retry（指数退避）；
- 非 broker 权威：broker 只是传输，投递状态以 PG outbox_delivery 为准。
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID, uuid4

from sqlalchemy import Engine, and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.infrastructure.persistence.base import make_session_factory
from industrial_ai.infrastructure.persistence.models import (
    InboxReceipt,
    OutboxDelivery,
    OutboxEvent,
    OutboxStatus,
)

# 退避候选值：真实 broker 负载验证后按配置基线调整。
BACKOFF_BASE_S = 2
MAX_ATTEMPTS_BEFORE_BACKOFF_CAP = 6

LEASE_SECONDS = 30


class QueueTransport(Protocol):
    """队列传输协议：broker 适配器边界（Redis/Celery 或内存测试实现）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def dispatch(self, event_id: str, target: str, payload_hash: str) -> None:
        """投递一条事件到目标队列。

        参数:
            event_id: 事件唯一键。
            target: 目标队列名。
            payload_hash: 载荷摘要（传输不携带原文，敏感内容走授权引用）。
        异常:
            传输故障原样抛出，由 relay 分类并退避。
        """
        ...


class MemoryTransport:
    """内存传输实现：仅用于离线测试与本地演练，非生产路径。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def __init__(self) -> None:
        """初始化独立的离线投递记录。

        用例通过记录次数检查是否重复发送，不在此保存原文。
        """
        self.delivered: list[tuple[str, str]] = []

    def dispatch(self, event_id: str, target: str, payload_hash: str) -> None:
        """记录一次投递（真实调用记录，供幂等断言）。

        参数: event_id/target/payload_hash 标识与摘要。
        异常: 传输故障原样抛出（幂等约束见模块级说明）。
        """
        self.delivered.append((event_id, target))


def build_effect_key(
    tenant: str, root_run: str, logical_step: str, effect_slot: str, args_hash: str
) -> str:
    """构造 effect_key（04 冻结：tenant+root_run+logical_step+effect_slot+args）。

    约束：不含 attempt_no；同输入同键，输入变化必须产生新键。
    """
    raw = "|".join((tenant, root_run, logical_step, effect_slot, args_hash))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def payload_hash_of(payload: dict[str, Any]) -> str:
    """计算规范 JSON 载荷摘要（键排序，保证幂等键稳定）。

    参数: payload: dict[str, Any]。 返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _Lease:
    """一次领取后跨事务传递的不可变凭据。

    标识和摘要来自同租户的权威事件，网络往返期间不持有数据库锁。
    """

    delivery_id: int
    event_id: str
    target: str
    payload_hash: str
    owner: str
    fence: int


def _insert_once(session: Session, model: type[Any], keys: list[str], **values: Any) -> bool:
    """借助数据库唯一键完成并发幂等插入。

    只处理明确列出的唯一冲突，其他约束错误仍使业务事务失败。
    """
    insert = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = (
        insert(model)
        .values(**values)
        .on_conflict_do_nothing(index_elements=keys)
        .returning(model.id)
    )
    return session.scalar(statement) is not None


def _now(session: Session) -> datetime:
    """以 PostgreSQL 当前时间裁决租约，避免不同调度进程时钟漂移。

    离线 SQLite 事务使用本机 UTC，保留微秒精度。
    """
    if session.get_bind().dialect.name == "postgresql":
        return session.execute(select(func.clock_timestamp())).scalar_one()
    return datetime.now(UTC)


class OutboxRelay:
    """Outbox 投递器：租约领取、投递、失败退避与幂等记录。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def __init__(self, engine: Engine, transport: QueueTransport | None = None) -> None:
        """绑定引擎与传输实现。

        参数:
            engine: 权威 PG/测试引擎。
            transport: 队列传输；只有离线 SQLite 测试可省略。
        """
        if transport is None and engine.dialect.name != "sqlite":
            raise RuntimeError("持久化投递必须显式配置传输")
        self._factory = make_session_factory(engine)
        self.transport = transport if transport is not None else MemoryTransport()

    @staticmethod
    def enqueue(
        session: Session,
        tenant_id: UUID | str,
        event_id: str,
        aggregate_type: str,
        aggregate_id: UUID | str,
        aggregate_version: int,
        operation: str,
        payload: dict[str, Any],
        target: str,
        *,
        not_before: datetime | None = None,
    ) -> None:
        """在权威事务内写入 outbox 事件与目标投递行。

        参数:
            session: 权威事务会话（调用方保证在同一业务事务内）。
            not_before: 目标首次领取的最早时刻，须带时区。重投保留原领取时间。
            其余参数: 06 outbox_event/delivery 冻结字段。
        """
        if not_before is not None and not_before.utcoffset() is None:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "投递时间缺少时区")
        tenant = UUID(str(tenant_id))
        event = dict(
            tenant_id=tenant,
            event_id=event_id,
            aggregate_type=aggregate_type,
            aggregate_id=UUID(str(aggregate_id)),
            aggregate_version=aggregate_version,
            operation=operation,
            payload_hash=payload_hash_of(payload),
        )
        # 事件只登记一次，多目标各自维护投递状态。只有全部不可变字段一致
        # 才能复用事件，跨租户碰撞和内容变化统一报冲突，不能覆盖已有目标。
        inserted = _insert_once(session, OutboxEvent, ["event_id"], **event)
        if not inserted and session.scalar(select(OutboxEvent.id).filter_by(**event)) is None:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "事件标识与已登记内容冲突")
        _insert_once(
            session,
            OutboxDelivery,
            ["event_id", "target"],
            tenant_id=tenant,
            event_id=event_id,
            target=target,
            status=OutboxStatus.PENDING,
            next_retry_at=not_before,
        )

    def deliver_batch(self, session_scope: Callable[..., Any], batch_size: int = 10) -> int:
        """领取一批到期投递行并投递（至少一次；消费侧靠 inbox 去重）。

        参数:
            session_scope: 会话作用域工厂（每批独立短事务）。
            batch_size: 单批上限（候选值，容量批准后调整）。
        返回:
            int: 本批成功投递条数。
        """
        if batch_size <= 0:
            raise ValueError("投递批次必须为正数")
        with session_scope(self._factory) as session:
            leases = self._claim(session, batch_size)
        return sum(self._deliver_one(session_scope, lease) for lease in leases)

    def _claim(self, session: Session, batch_size: int) -> list[_Lease]:
        """领取新消息、退避到期的失败目标和失联进程遗留的过期租约。

        持久栅栏按投递行递增，只有成功更新的行才可进入发送列表。
        """
        now = _now(session)
        owner = uuid4().hex
        delivery = OutboxDelivery
        due = or_(
            and_(
                delivery.status.in_((OutboxStatus.PENDING, OutboxStatus.FAILED)),
                or_(delivery.next_retry_at.is_(None), delivery.next_retry_at <= now),
            ),
            and_(delivery.status == OutboxStatus.LEASED, delivery.lease_expires <= now),
        )
        # 只锁本次投递行，避免同事件多个目标因锁住事件行互相阻塞。
        # SQLite 不支持跳过锁，故更新时仍须校验状态、旧栅栏和到期时间。
        rows = session.execute(
            select(delivery, OutboxEvent.payload_hash)
            .join(
                OutboxEvent,
                and_(
                    OutboxEvent.event_id == delivery.event_id,
                    OutboxEvent.tenant_id == delivery.tenant_id,
                ),
            )
            .where(due)
            .order_by(delivery.id)
            .limit(batch_size)
            .with_for_update(of=delivery, skip_locked=True)
        ).all()
        leases = []
        for row, digest in rows:
            fence = session.scalar(
                update(delivery)
                .where(delivery.id == row.id, delivery.fence == row.fence, due)
                .values(
                    status=OutboxStatus.LEASED,
                    fence=delivery.fence + 1,
                    lease_owner=owner,
                    lease_expires=now + timedelta(seconds=LEASE_SECONDS),
                    next_retry_at=None,
                )
                .returning(delivery.fence)
                .execution_options(synchronize_session=False)
            )
            if fence is not None:
                leases.append(
                    _Lease(
                        row.id,
                        row.event_id,
                        row.target,
                        digest,
                        owner,
                        fence,
                    )
                )
        return leases

    def _deliver_one(self, session_scope: Callable[..., Any], lease: _Lease) -> int:
        """在事务外投递，回执只能写入仍由当前栅栏持有的有效租约。

        迟到响应不计为成功，也不能覆盖接手者的投递状态或重试时间。
        """
        delivery = OutboxDelivery
        owned = and_(
            delivery.id == lease.delivery_id,
            delivery.status == OutboxStatus.LEASED,
            delivery.fence == lease.fence,
            delivery.lease_owner == lease.owner,
        )
        # 前面目标的网络延迟可能耗尽本批后续行的租约，开始发送前重新核对。
        # 尝试次数在发起前持久化，进程中途退出也能保留本次尝试的记录。
        # 网络期间仍可能失去租约，故最终写回同样要校验，消费者还需幂等。
        with session_scope(self._factory) as session:
            if session.scalar(select(delivery.id).where(owned).with_for_update()) is None:
                return 0
            attempt = session.scalar(
                update(delivery)
                .where(owned, delivery.lease_expires > _now(session))
                .values(attempt_count=delivery.attempt_count + 1)
                .returning(delivery.attempt_count)
                .execution_options(synchronize_session=False)
            )
            if attempt is None:
                return 0
        failure = None
        try:
            self.transport.dispatch(lease.event_id, lease.target, lease.payload_hash)
        except Exception as exc:
            # 错误原文可能含连接凭据或业务数据，只持久化错误类型。
            failure = type(exc).__name__[:256]
        with session_scope(self._factory) as session:
            # 等待其他事务释放行锁也会消耗租期，须在取得锁之后读取数据库时间。
            # 若其他投递器已接手，旧事务到此终止，不能把新一轮投递标为完成。
            if session.scalar(select(delivery.id).where(owned).with_for_update()) is None:
                return 0
            now = _now(session)
            retry = None
            if failure:
                delay = min(BACKOFF_BASE_S ** min(attempt, MAX_ATTEMPTS_BEFORE_BACKOFF_CAP), 300)
                retry = now + timedelta(seconds=delay)
            accepted = session.scalar(
                update(delivery)
                .where(owned, delivery.lease_expires > now)
                .values(
                    status=OutboxStatus.FAILED if failure else OutboxStatus.DELIVERED,
                    next_retry_at=retry,
                    lease_owner=None,
                    lease_expires=None,
                    last_error=failure,
                )
                .returning(delivery.id)
                .execution_options(synchronize_session=False)
            )
        return int(accepted is not None and failure is None)

    def consume_dedup(
        self,
        session: Session,
        tenant_id: UUID | str,
        target: str,
        event_id: str,
        payload_hash: str,
    ) -> bool:
        """目标侧幂等消费，投影成功后与回执一起提交。

        参数:
            session: 目标侧权威事务会话。
            tenant_id/target/event_id/payload_hash: 去重键与摘要。
        返回:
            bool: 新版本首次到达返回 True；重复或过旧版本返回 False。
        异常:
            DomainError: 投递不属于该租户或目标，或摘要与权威记录冲突。
        """
        tenant = UUID(str(tenant_id))
        event = session.scalar(
            select(OutboxEvent)
            .join(OutboxDelivery, OutboxDelivery.event_id == OutboxEvent.event_id)
            .where(
                OutboxEvent.event_id == event_id,
                OutboxEvent.tenant_id == tenant,
                OutboxDelivery.tenant_id == tenant,
                OutboxDelivery.target == target,
            )
        )
        if event is None:
            # 仅离线 SQLite 允许用没有来源事件的独立回执演练。
            # 只要存在来源，就不能把租户或目标不匹配降级成独立回执。
            if (
                session.get_bind().dialect.name != "sqlite"
                or session.scalar(select(OutboxEvent.id).where(OutboxEvent.event_id == event_id))
                is not None
            ):
                raise DomainError(ErrorCode.ACL_DENIED, "投递来源或目标无效")
        elif event.payload_hash != payload_hash:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "消息摘要与已登记事件冲突")
        elif not self._accept_version(session, event, target):
            return False

        # 回执与调用方业务投影使用同一事务。若投影失败，外层回滚使重投仍可执行。
        # 冲突只表示已有同键回执，还要复核摘要才能判为幂等重放。
        key = dict(tenant_id=tenant, target=target, event_id=event_id)
        if _insert_once(session, InboxReceipt, list(key), **key, payload_hash=payload_hash):
            return True
        if session.scalar(select(InboxReceipt.payload_hash).filter_by(**key)) != payload_hash:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "回执摘要与已登记内容冲突")
        return False

    def _accept_version(self, session: Session, event: OutboxEvent, target: str) -> bool:
        """对同一租户、目标和聚合串行裁决投影版本。

        使用已提交回执关联不可变事件，旧版本和同版本同摘要不执行投影。
        """
        if session.get_bind().dialect.name == "postgresql":
            # 不能只锁单个事件。相邻版本的事件号不同，首次投影也没有回执可锁。
            # 事务级锁随提交或回滚自动释放，散列碰撞只会串行化不相干的聚合。
            identity = [str(event.tenant_id), target, event.aggregate_type, str(event.aggregate_id)]
            digest = hashlib.sha256(json.dumps(identity).encode()).digest()
            lock_id = int.from_bytes(digest[:8], signed=True)
            session.execute(select(func.pg_advisory_xact_lock(lock_id)))
        latest = session.execute(
            select(OutboxEvent.aggregate_version, InboxReceipt.payload_hash)
            .join(InboxReceipt, InboxReceipt.event_id == OutboxEvent.event_id)
            .where(
                OutboxEvent.tenant_id == event.tenant_id,
                InboxReceipt.tenant_id == event.tenant_id,
                InboxReceipt.target == target,
                OutboxEvent.aggregate_type == event.aggregate_type,
                OutboxEvent.aggregate_id == event.aggregate_id,
            )
            .order_by(OutboxEvent.aggregate_version.desc())
            .limit(1)
        ).first()
        if latest is None or latest.aggregate_version < event.aggregate_version:
            return True
        if (
            latest.aggregate_version == event.aggregate_version
            and latest.payload_hash != event.payload_hash
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "同一聚合版本的消息摘要冲突")
        return False
