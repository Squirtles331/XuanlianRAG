"""Worker 进程组合根：Celery 应用装配与任务队列基座。

依据 ADR01（API 及多队列 Worker 同代码库独立进程）与
specs/contracts/06_DATA_CONSISTENCY.md：
- Celery/Redis 仅作队列传输，非真源；权威状态在 PG；
- 本 S01 阶段仅装配传输与 Outbox 投递基元，业务任务在 S03 注册。
"""

from celery import Celery

from industrial_ai.bootstrap.settings import Settings, load_settings


def create_celery_app(settings: Settings | None = None) -> Celery:
    """构建 Celery 应用实例。

    参数:
        settings: 配置对象；None 时从环境变量加载。
    返回:
        Celery: 已配置 broker/序列化与幂等防护开关的应用。
    """
    settings = settings or load_settings()
    # broker_url 缺失时由 pydantic 校验对非 test 环境报错；test 用内存传输。
    app = Celery(
        "industrial_ai",
        broker=settings.broker_url or "memory://",
        backend=None,  # 结果后端不使用 broker 状态为真源，运行状态归 PG（M09）。
    )
    app.conf.update(
        # 任务幂等：业务侧去重键由 effect_key/inbox 承担，broker 仅至少一次投递。
        task_acks_late=False,  # late ack 仅对幂等任务开放（ADR02），S01 保守关闭。
        task_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        worker_hijack_root_logger=False,
    )
    return app


def main() -> None:
    """Worker 进程入口：按部署配置启动 Celery worker。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    app = create_celery_app()
    app.worker_main(argv=["worker", "--loglevel=INFO", "--concurrency=2"])
