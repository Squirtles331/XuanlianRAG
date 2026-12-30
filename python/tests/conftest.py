"""pytest 全局基座：离线网络阻断与公共 fixture。

约束（specs/11_ENGINEERING_OPERATIONS.md）：
- 单元与 contract 测试离线运行，禁止对外公网访问（autouse 阻断 socket）；
- localhost 回环放行（TestClient/本地组件需要），公网/外网一律失败。
"""

import socket

import pytest

from industrial_ai.bootstrap.settings import Environment, Settings

# 允许连接的本机回环地址（仅限本地测试组件使用）。
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
# 打补丁前捕获真实 socket 类，避免子类 connect 自引用递归。
_REAL_SOCKET = socket.socket


class _GuardedSocket(_REAL_SOCKET):
    """离线测试守护 socket：仅放行回环连接，公网连接产生可诊断失败。"""

    def connect(self, address):  # type: ignore[override]
        """连接前校验目标地址。

        异常:
            AssertionError: 目标为公网/外网地址时立即失败（禁止对外网络）。
        """
        host = address[0] if isinstance(address, tuple) else str(address)
        if host in _LOOPBACK_HOSTS:
            return _REAL_SOCKET.connect(self, address)
        raise AssertionError(f"离线测试禁止对外网络连接: {host}")


@pytest.fixture(autouse=True)
def offline_network_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """阻断对外 socket 连接；SQLite/内存组件不经过 socket，不受影响。

    参数: monkeypatch: pytest.MonkeyPatch。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    monkeypatch.setattr(socket, "socket", _GuardedSocket)
    # 开发机的 .env 可能指向持久服务。测试只使用显式测试环境变量和夹具，
    # 不允许开发者的数据库地址、凭据或开关悄悄改变测试目标。
    monkeypatch.setitem(Settings.model_config, "env_file", None)


@pytest.fixture()
def test_settings() -> Settings:
    """提供 test 环境配置（sqlite 内存库 + memory broker）。

    返回: Settings。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    return Settings(environment=Environment.TEST)
