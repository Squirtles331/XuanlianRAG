"""指标基元：OTel API 计数器/直方图封装（WP-012）。

约束（specs/11 可观测性）：
- 使用 opentelemetry-api（no-op 默认实现）；SDK 导出与采集端点由部署
  配置在 staging/prod 接入，禁止代码内硬编码收集端点；
- 指标命名统一 industrial.<域>.<动作>，维度最小化（避免基数爆炸）。
"""

from opentelemetry import metrics

# 全局 Meter（no-op 提供器时全部调用为安全空操作）。
_METER = metrics.get_meter("industrial_ai")


class OutboxMetrics:
    """Outbox 投递指标：批次/成功/失败/退避计数。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self) -> None:
        """注册 outbox 域计数器。"""
        self.batch = _METER.create_counter("industrial.outbox.delivered", unit="1")
        self.failed = _METER.create_counter("industrial.outbox.failed", unit="1")

    def record_delivered(self, target: str, count: int) -> None:
        """记录一批成功投递。

        参数:
            target: 目标队列（低基数维度）。
            count: 数量。
        """
        self.batch.add(count, {"target": target})

    def record_failed(self, target: str) -> None:
        """记录一次投递失败。

        参数:
            target: 目标队列（低基数维度）。
        """
        self.failed.add(1, {"target": target})
