"""队列传输适配器：Redis 真实传输与内存测试传输。

约束（specs/contracts/06）：
- broker 仅是传输，非真源；投递状态以 PG outbox_delivery 为准；
- 传输载荷仅含事件标识与摘要，敏感内容走授权引用（禁止原文入队列）。
"""

import json
from typing import Any

from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from industrial_ai.infrastructure.outbox import MemoryTransport


class RedisTransport:
    """基于真实 Redis 的 outbox 投递传输（LPUSH 列表，消费侧 RPOP）。

    说明：S01 仅验证真实 broker 传输与幂等去重；Celery 任务注册与
    worker 消费在 S03（M09）接线，避免提前建立未实现的假业务任务。
    """

    def __init__(self, url: str) -> None:
        """以显式连接串构建 Redis 客户端。

        参数:
            url: Redis 连接串（由部署配置提供，禁止硬编码）。
        """
        # 重试由权威投递记录控制。连接或命令超时后 LPUSH 可能已经生效，
        # 客户端不自行重发，后续显式重投仍由消费事务去重。
        self._client = Redis.from_url(
            url,
            protocol=2,
            socket_connect_timeout=2,
            socket_timeout=3,
            retry=Retry(NoBackoff(), 0),
        )

    def close(self) -> None:
        """释放当前适配器创建的 Redis 连接池。

        调度器退出和有限轮次演练结束时调用，不影响其他实例的连接。
        """
        self._client.close()

    def dispatch(self, event_id: str, target: str, payload_hash: str) -> None:
        """投递一条事件到目标 Redis 列表。

        参数:
            event_id: 事件唯一键。
            target: 目标队列名。
            payload_hash: 载荷摘要。
        异常:
            redis 连接/命令异常原样抛出，由 relay 分类退避。
        """
        payload = json.dumps(
            {"event_id": event_id, "target": target, "payload_hash": payload_hash},
            ensure_ascii=False,
        )
        self._client.lpush(f"outbox:{target}", payload)

    def pop(self, target: str, timeout: int = 0) -> dict[str, Any] | None:
        """消费一条投递（测试与对账工具使用）。

        参数:
            target: 目标队列名。
            timeout: 阻塞秒数（0 为非阻塞）。
        返回:
            dict: 事件载荷；队列为空时 None。
        """
        if timeout < 0:
            raise ValueError("等待秒数不能为负数")
        # 阻塞消费也使用有界连接。按最多两秒分段等待，避免长轮询超过
        # 三秒套接字超时而被误报为断连；零秒保持原有立即返回语义。
        raw = None if timeout else self._client.rpop(f"outbox:{target}")
        while timeout and raw is None:
            interval = min(2, timeout)
            item = self._client.brpop(f"outbox:{target}", timeout=interval)
            if item is not None:
                raw = item[1]
            timeout -= interval
        if raw is None:
            return None
        assert isinstance(raw, (str, bytes)), "Redis 返回类型异常"
        return json.loads(raw)


__all__ = ["MemoryTransport", "RedisTransport"]
