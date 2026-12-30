"""配置装配：环境分离、fail-closed 与进程级设置。

设计依据（specs/contracts/08_FIELDS_AND_RUNTIME_DEFAULTS.md 配置基线）：
- 配置优先级：编译默认值 → 环境文件 → 安全配置 → 批准 release profile；
- 生产环境（prod）缺显式必填配置时启动即失败（fail-closed），
  禁止默认生产 provider secret 或未授权网络出口；
- test 环境的 sqlite 内存库默认值仅用于离线单元测试，非生产路径。

注意：本工程全部模块禁止 `from __future__ import annotations`
（SQLAlchemy 2.1 在 Python 3.14 下需 PEP 649 原生注解，S00 实测约束）。
"""

from enum import StrEnum

from pydantic import (
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

# 测试环境专用数据库默认值：仅限 test 环境使用，其他环境必须显式提供。
TEST_ONLY_DATABASE_URL = "sqlite:///:memory:"
# 测试环境专用 broker 默认值：Celery 内存传输，仅限离线测试。
TEST_ONLY_BROKER_URL = "memory://"


class Environment(StrEnum):
    """部署环境枚举，与 08 配置基线 dev/test/evaluation/staging/prod 对齐。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    DEV = "dev"
    TEST = "test"
    EVALUATION = "evaluation"
    STAGING = "staging"
    PROD = "prod"


class Settings(BaseSettings):
    """进程级配置对象。

    字段来源：环境变量（前缀 INDUSTRIAL_）或 .env 文件。
    约束：
    - database_url/broker_url 在 dev/evaluation/staging/prod 必须显式提供；
    - prod 环境额外要求 security_configured（外部安全配置就绪标志），
      缺失即启动失败，实现"生产缺 secret 失败"的验收口径；
    - 本类不携带任何密钥明文，secret 仅允许经外部注入引用。
    """

    model_config = SettingsConfigDict(
        env_prefix="INDUSTRIAL_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    environment: Environment = Field(default=Environment.TEST)
    database_url: str | None = None
    broker_url: str | None = None
    # 生产安全配置就绪标志：由部署系统显式置为 true（secret 均经外部注入）。
    security_configured: bool = False
    # 日志敏感字段脱敏开关；生产强制开启，防止原文/secret 进入日志。
    log_sanitization: bool = True

    @field_validator("database_url", "broker_url")
    @classmethod
    def _require_explicit_outside_test(cls, value: str | None, info: ValidationInfo) -> str | None:
        """非 test 环境禁止依赖隐式默认连接串。

        参数:
            value: 字段原始值（可能为 None）。
            info: pydantic 校验上下文，用于读取当前 environment。
        返回:
            原值（合法时）。
        异常:
            ValueError: 非 test 环境下字段缺失。
        """
        env = info.data.get("environment")
        if value is None and env is not None and env != Environment.TEST:
            raise ValueError(f"{info.field_name} 在 {env.value} 环境必须显式配置（fail-closed）")
        return value

    @model_validator(mode="after")
    def _apply_test_only_defaults(self) -> "Settings":
        """test 环境应用离线默认连接（仅 test 路径，其他环境保持必填）。

        返回:
            Settings: 已填充 test 默认值的配置对象。
        """
        if self.environment == Environment.TEST:
            if self.database_url is None:
                self.database_url = TEST_ONLY_DATABASE_URL
            if self.broker_url is None:
                self.broker_url = TEST_ONLY_BROKER_URL
        return self

    def validate_for_startup(self) -> None:
        """启动前最终校验：生产环境强制安全配置与日志脱敏。

        异常:
            RuntimeError: 生产环境缺 security_configured 或关闭日志脱敏。
        """
        if self.environment == Environment.PROD:
            missing = []
            if not self.security_configured:
                missing.append("INDUSTRIAL_SECURITY_CONFIGURED")
            if not self.log_sanitization:
                missing.append("INDUSTRIAL_LOG_SANITIZATION=false 禁止用于生产")
            if missing:
                raise RuntimeError("生产环境启动被拒绝（fail-closed）: " + "; ".join(missing))


def load_settings(env: str | None = None) -> Settings:
    """加载并校验配置。

    参数:
        env: 覆盖环境的显式值（如 "prod"），用于启动入口强制指定；
             None 时从环境变量/默认值解析。
    返回:
        Settings: 已通过字段校验的配置对象。
    异常:
        ValidationError: 字段校验失败（含非 test 环境缺必填项）。
        RuntimeError: 生产环境 fail-closed 校验未通过。
    """
    # 字段校验（含非 test 显式必填）由 pydantic 完成；ValidationError
    # 原样向上抛出，由启动入口转为可诊断的失败（禁止默认值掩盖）。
    settings = Settings(environment=Environment(env)) if env else Settings()
    settings.validate_for_startup()
    return settings
