"""结构化日志与敏感信息脱敏（WP-012 可观测性基座）。

依据 specs/11_ENGINEERING_OPERATIONS.md 可观测性要求：
- JSON 单行结构化输出（level/ts/logger/trace_id/message/fields）；
- 敏感字段脱敏（password/secret/token/authorization/api_key 一律掩码），
  生产强制开启（settings.log_sanitization fail-closed）；
- trace_id 贯穿日志与事件（contracts.ids.new_trace_id 生成）。
"""

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

# 敏感字段名匹配（键级脱敏；值中出现密钥前缀由 check_secrets 门禁拦截）。
SENSITIVE_KEY = re.compile(
    r"(?i)(password|passwd|secret|token|authorization|api[_-]?key|credential)"
)
# 掩码占位（保留长度信息便于排查格式问题）。
MASK = "***MASKED***"


def sanitize(value: Any) -> Any:
    """递归脱敏：敏感键掩码，普通值原样保留。

    参数:
        value: 任意日志字段值（dict/list/标量）。
    返回:
        脱敏后的值（同构；仅敏感键的值被替换）。
    """
    if isinstance(value, dict):
        return {
            k: (MASK if SENSITIVE_KEY.search(str(k)) else sanitize(v)) for k, v in value.items()
        }
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    return value


class JsonFormatter(logging.Formatter):
    """JSON 单行日志格式器：携带 UTC 时间、trace_id 与脱敏字段。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, trace_id: str = "", enabled: bool = True) -> None:
        """初始化格式器。

        参数:
            trace_id: 当前进程/请求的追踪 ID（空串表示未设置）。
            enabled: 脱敏开关；生产必须为 True（fail-closed 由 settings 保证）。
        """
        super().__init__()
        self._trace_id = trace_id
        self._sanitize_enabled = enabled

    def format(self, record: logging.LogRecord) -> str:
        """格式化一条日志为单行 JSON。

        参数:
            record: 日志记录。
        返回:
            str: 单行 JSON（ensure_ascii=False，保持中文可读）。
        """
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if self._trace_id:
            payload["trace_id"] = self._trace_id
        extra = {
            k: v
            for k, v in record.__dict__.items()
            if k not in logging.makeLogRecord({}).__dict__
            and not k.startswith("_")
            and k not in ("message", "asctime")
        }
        if extra:
            payload["fields"] = sanitize(extra) if self._sanitize_enabled else extra
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(trace_id: str = "", sanitization: bool = True) -> None:
    """配置根日志器为结构化 JSON 输出。

    参数:
        trace_id: 进程级追踪 ID。
        sanitization: 脱敏开关；生产环境由 Settings 强制为 True。
    """
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter(trace_id=trace_id, enabled=sanitization))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
