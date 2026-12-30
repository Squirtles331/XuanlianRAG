"""WP-012 可观测性测试：结构化日志与脱敏（TC-012-POS/NEG 离线轨）。

归属: tests/unit/test_logging.py；分层契约见 specs/02 与 specs/contracts。
"""

import json
import logging

import pytest

from industrial_ai.bootstrap.logging import JsonFormatter, configure_logging, sanitize

# 本文件全部用例属 UNIT 轨（离线，禁公网）。
pytestmark = pytest.mark.unit


class TestSanitize:
    """脱敏行为。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def test_sensitive_keys_masked_recursively(self) -> None:
        """POS/NEG：嵌套结构中的敏感键全部掩码，非敏感键保留。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        data = {
            "user": "u1",
            "password": "plain-should-not-appear",
            "nested": {"api_key": "K", "note": "ok", "items": [{"token": "T"}]},
        }
        out = sanitize(data)
        assert out["password"] == "***MASKED***"
        assert out["nested"]["api_key"] == "***MASKED***"
        assert out["nested"]["items"][0]["token"] == "***MASKED***"
        assert out["user"] == "u1"
        assert out["nested"]["note"] == "ok"

    def test_non_sensitive_keys_untouched(self) -> None:
        """POS：普通业务字段（含中文）不受影响。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        data = {"消息": "工单已创建", "count": 3}
        assert sanitize(data) == data


class TestJsonFormatter:
    """结构化输出行为。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def _format(self, enabled: bool, msg: str, **extra: object) -> dict[str, object]:
        """构造格式化后的 JSON（测试辅助）。"""
        formatter = JsonFormatter(trace_id="tr-123", enabled=enabled)
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg=msg,
            args=(),
            exc_info=None,
        )
        for k, v in extra.items():
            setattr(record, k, v)
        return json.loads(formatter.format(record))

    def test_structure_with_trace_and_masking(self) -> None:
        """POS：JSON 单行含 ts/level/trace_id，敏感字段脱敏。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        out = self._format(True, "投递完成", count=1, db_password="x")
        assert out["trace_id"] == "tr-123"
        assert out["level"] == "INFO"
        assert out["message"] == "投递完成"
        assert out["fields"]["db_password"] == "***MASKED***"
        assert out["fields"]["count"] == 1

    def test_sanitization_disabled_only_for_non_prod(self) -> None:
        """NEG：关闭脱敏时明文保留（仅限非生产；生产由 settings 强制开启）。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        out = self._format(False, "调试", db_password="x")
        assert out["fields"]["db_password"] == "x"

    def test_configure_logging_wires_root_handler(self) -> None:
        """POS：configure_logging 装配根日志器（JSON 格式器）。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        configure_logging(trace_id="tr-9", sanitization=True)
        root = logging.getLogger()
        assert root.handlers, "根日志器必须配置处理器"
        assert isinstance(root.handlers[0].formatter, JsonFormatter)
        # 清理，避免影响其他用例的日志配置。
        root.handlers.clear()
