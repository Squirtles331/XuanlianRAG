"""Scheduler 进程组合根：Outbox 投递循环与就绪检查。

依据 specs/contracts/06_DATA_CONSISTENCY.md 对账语义：
- scheduler 不长期持锁；每轮以租约领取一批 outbox 事件投递，
  失败按指数退避记录 next_retry，故障恢复从持久 cursor 继续；
- 本阶段循环间隔为候选默认（经真实负载验证后按企业配置调整）。
"""

import logging
import time
from urllib.parse import urlsplit

from industrial_ai.bootstrap.settings import Environment, Settings, load_settings
from industrial_ai.infrastructure.outbox import OutboxRelay
from industrial_ai.infrastructure.persistence.base import (
    create_engine_from_settings,
    session_scope,
)
from industrial_ai.infrastructure.queue import RedisTransport

logger = logging.getLogger(__name__)

# Outbox 轮询间隔候选值（秒）：S01 无真实负载基线，标注为候选配置。
OUTBOX_POLL_INTERVAL_S = 1.0


def run_scheduler(settings: Settings | None = None, max_cycles: int | None = None) -> None:
    """执行 scheduler 主循环：领取 outbox 事件并投递到队列传输。

    参数:
        settings: 配置对象；None 时从环境变量加载。
        max_cycles: 最大循环次数；None 表示持续运行（生产模式），
                    测试与演练传入有限次数以真实退出。
    约束:
        - 单次投递失败不中断循环，错误分类记录并等待下一轮；
        - scheduler 不承担业务状态写入，仅驱动 outbox→broker 传输。
    """
    settings = settings or load_settings()
    settings.validate_for_startup()
    # 只有离线 SQLite 测试允许内存传输。配置缺失或错误必须在领取前失败，
    # 否则进程退出时消息已丢失，数据库却会保留投递成功的记录。
    broker = settings.broker_url
    offline = settings.environment == Environment.TEST and broker == "memory://"
    if not offline and (
        not broker
        or not broker.startswith(("redis://", "rediss://"))
        or not urlsplit(broker).hostname
    ):
        raise RuntimeError("调度器需要显式的 Redis 传输配置")
    engine = create_engine_from_settings(settings)
    transport = None
    try:
        if not offline and broker:
            transport = RedisTransport(broker)
        relay = OutboxRelay(engine, transport)
        cycles = 0
        while max_cycles is None or cycles < max_cycles:
            delivered = relay.deliver_batch(session_scope=session_scope)
            if delivered:
                logger.info("outbox_batch_delivered", extra={"count": delivered})
            cycles += 1
            if max_cycles is None or cycles < max_cycles:
                time.sleep(OUTBOX_POLL_INTERVAL_S)
    finally:
        if transport is not None:
            transport.close()
        engine.dispose()


def main() -> None:
    """Scheduler 进程入口：持续运行 outbox 投递循环。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    logging.basicConfig(level=logging.INFO)
    run_scheduler()


if __name__ == "__main__":
    main()
