"""WP-007 配置装配测试：环境分离与生产 fail-closed（TC-007-POS/NEG）。

归属: tests/unit/test_settings.py；见 specs/02 与 specs/contracts。
"""

import pytest
from pydantic import ValidationError

from industrial_ai.bootstrap.settings import Environment, Settings, load_settings

# 本文件全部用例属 UNIT 轨（离线，禁公网）。
pytestmark = pytest.mark.unit


class TestEnvironmentSeparation:
    """环境分离验证：test 默认值不得泄漏到非 test 环境。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def test_test_env_defaults_offline_db_and_broker(self) -> None:
        """test 环境提供离线默认（sqlite 内存 + memory broker），支撑离线测试。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        settings = Settings(environment=Environment.TEST)
        assert settings.database_url == "sqlite:///:memory:"
        assert settings.broker_url == "memory://"

    def test_dev_missing_database_url_rejected(self) -> None:
        """NEG：dev 环境缺 database_url 必须在校验期拒绝，不得隐式默认。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        with pytest.raises(ValidationError):
            Settings(environment=Environment.DEV)

    def test_prod_missing_urls_rejected(self) -> None:
        """NEG：prod 缺显式连接串在字段校验期拒绝（fail-closed 第一层）。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        with pytest.raises(ValidationError):
            Settings(environment=Environment.PROD)

    def test_load_settings_prod_without_security_rejected(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """NEG：生产缺安全配置标志时启动入口拒绝（fail-closed 第二层）。

        连接串已显式提供（第一层校验通过），此时缺安全标志必须被
        fail-closed 第二层拒绝。
        """
        monkeypatch.setenv("INDUSTRIAL_DATABASE_URL", "postgresql+psycopg://u:p@localhost/db")
        monkeypatch.setenv("INDUSTRIAL_BROKER_URL", "redis://localhost:6379/0")
        with pytest.raises(RuntimeError, match="fail-closed"):
            load_settings(env="prod")


class TestLoadSettings:
    """load_settings 组合行为。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def test_explicit_env_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """显式 env 覆盖环境变量（启动入口可强制指定）。

        参数: monkeypatch: pytest.MonkeyPatch。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        monkeypatch.setenv("INDUSTRIAL_DATABASE_URL", "sqlite:///./x.db")
        monkeypatch.setenv("INDUSTRIAL_BROKER_URL", "memory://")
        settings = load_settings(env="test")
        assert settings.environment == Environment.TEST
        assert settings.database_url == "sqlite:///./x.db"

    def test_prod_with_all_required_passes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """生产配置齐全时允许启动（正向）。

        参数: monkeypatch: pytest.MonkeyPatch。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        monkeypatch.setenv("INDUSTRIAL_DATABASE_URL", "postgresql+psycopg://u:p@localhost/db")
        monkeypatch.setenv("INDUSTRIAL_BROKER_URL", "redis://localhost:6379/0")
        monkeypatch.setenv("INDUSTRIAL_SECURITY_CONFIGURED", "true")
        settings = load_settings(env="prod")
        assert settings.environment == Environment.PROD
        assert settings.log_sanitization is True
