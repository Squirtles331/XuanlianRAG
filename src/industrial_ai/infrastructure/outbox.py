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
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session, sessionmaker

from industrial_ai.infrastructure.persistence.models import (
    InboxReceipt,
    OutboxDelivery,
    OutboxEvent,
    OutboxStatus,
)

# 退避候选值：真实 broker 负载验证后按配置基线调整。
BACKOFF_BASE_S = 2
MAX_ATTEMPTS_BEFORE_BACKOFF_CAP = 6

SessionFn = Callable[..., Any]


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
        """初始化投递记录列表（供测试断言投递次数）。"""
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


class OutboxRelay:
    """Outbox 投递器：租约领取、投递、失败退避与幂等记录。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def __init__(self, engine: Engine, transport: QueueTransport | None = None) -> None:
        """绑定引擎与传输实现。

        参数:
            engine: 权威 PG/测试引擎。
            transport: 队列传输；None 时使用内存传输（仅测试）。
        """
        self._engine = engine
        self.transport = transport or MemoryTransport()
        self._lease_seq = 0

    def _next_fence(self) -> int:
        """生成单调递增 fence 值（内存实现；PG 权威实现随 M09 扩展）。"""
        self._lease_seq += 1
        return self._lease_seq

    def enqueue(
        self,
        session: Session,
        tenant_id: str,
        event_id: str,
        aggregate_type: str,
        aggregate_id: str,
        aggregate_version: int,
        operation: str,
        payload: dict[str, Any],
        target: str,
    ) -> None:
        """在权威事务内写入 outbox 事件与目标投递行。

        参数:
            session: 权威事务会话（调用方保证在同一业务事务内）。
            其余参数: 06 outbox_event/delivery 冻结字段。
        """
        phash = payload_hash_of(payload)
        session.add(
            OutboxEvent(
                tenant_id=tenant_id,
                event_id=event_id,
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                aggregate_version=aggregate_version,
                operation=operation,
                payload_hash=phash,
            )
        )
        # 显式 flush：两表间无 ORM relationship，SQLAlchemy 无依赖排序依据
        # （真实 PG FK 约束已实测暴露字母序插入违反），必须先落事件再落投递行。
        session.flush()
        session.add(
            OutboxDelivery(
                tenant_id=tenant_id,
                event_id=event_id,
                target=target,
                status=OutboxStatus.PENDING,
            )
        )

    def deliver_batch(self, session_scope: Callable[..., Any], batch_size: int = 10) -> int:
        """领取一批到期投递行并投递（至少一次；消费侧靠 inbox 去重）。

        参数:
            session_scope: 会话作用域工厂（每批独立短事务）。
            batch_size: 单批上限（候选值，容量批准后调整）。
        返回:
            int: 本批成功投递条数。
        """
        now = datetime.now(UTC)
        delivered = 0
        with session_scope(self._session_factory()) as session:
            rows = (
                session.execute(
                    select(OutboxDelivery)
                    .where(OutboxDelivery.status.in_((OutboxStatus.PENDING, OutboxStatus.FAILED)))
                    .where(
                        (OutboxDelivery.next_retry_at.is_(None))
                        | (OutboxDelivery.next_retry_at <= now)
                    )
                    .limit(batch_size)
                )
                .scalars()
                .all()
            )
            for row in rows:
                fence = self._next_fence()
                session.execute(
                    update(OutboxDelivery)
                    .where(OutboxDelivery.id == row.id, OutboxDelivery.fence == row.fence)
                    .values(
                        status=OutboxStatus.LEASED,
                        fence=fence,
                        lease_owner="relay",
                        lease_expires=now + timedelta(seconds=30),
                    )
                )
                row.fence = fence
            leased = [(row.id, row.event_id, row.target) for row in rows]
        for delivery_id, event_id, target in leased:
            delivered += self._deliver_one(session_scope, delivery_id, event_id, target)
        return delivered

    def _session_factory(self) -> sessionmaker[Session]:
        """构建会话工厂（延迟导入避免循环依赖）。"""
        from industrial_ai.infrastructure.persistence.base import make_session_factory

        return make_session_factory(self._engine)

    def _deliver_one(
        self,
        session_scope: Callable[..., Any],
        delivery_id: int,
        event_id: str,
        target: str,
    ) -> int:
        """投递单条并写回结果；失败按指数退避记录。

        返回:
            int: 成功计 1，失败计 0。
        """
        now = datetime.now(UTC)
        try:
            self.transport.dispatch(event_id, target, event_id)
        except Exception as exc:
            with session_scope(self._session_factory()) as session:
                row = session.get(OutboxDelivery, delivery_id)
                if row is not None:
                    attempts = row.attempt_count + 1
                    backoff = min(
                        BACKOFF_BASE_S ** min(attempts, MAX_ATTEMPTS_BEFORE_BACKOFF_CAP), 300
                    )
                    row.status = OutboxStatus.FAILED
                    row.attempt_count = attempts
                    row.next_retry_at = now + timedelta(seconds=backoff)
                    row.last_error = f"{type(exc).__name__}"
            return 0
        with session_scope(self._session_factory()) as session:
            row = session.get(OutboxDelivery, delivery_id)
            if row is not None:
                row.status = OutboxStatus.DELIVERED
                row.attempt_count += 1
                row.last_error = None
        return 1

    def consume_dedup(
        self,
        session: Session,
        tenant_id: str,
        target: str,
        event_id: str,
        payload_hash: str,
    ) -> bool:
        """目标侧幂等消费：首次记录回执返回 True，重复投递返回 False。

        参数:
            session: 目标侧权威事务会话。
            tenant_id/target/event_id/payload_hash: 去重键与摘要。
        返回:
            bool: True=首次（应执行业务投影），False=重复（no-op）。
        """
        exists = session.execute(
            select(InboxReceipt.id).where(
                InboxReceipt.tenant_id == tenant_id,
                InboxReceipt.target == target,
                InboxReceipt.event_id == event_id,
            )
        ).first()
        if exists:
            return False
        session.add(
            InboxReceipt(
                tenant_id=tenant_id,
                target=target,
                event_id=event_id,
                payload_hash=payload_hash,
            )
        )
        # 立即 flush：保证同一权威事务内的重复消费也能命中唯一索引查询，
        # 否则同事务第二次查询看不到未落库的回执（真实集成已暴露该缺陷）。
        session.flush()
        return True
