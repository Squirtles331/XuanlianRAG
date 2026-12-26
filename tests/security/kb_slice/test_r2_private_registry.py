"""R2本机登记的真实权限、句柄和重载边界回归。

目的：宽权限不能被当作授权；约束：仅临时虚构资料；边界：保留所有旧断言和冻结错误协议。
"""

import os
import subprocess
from pathlib import Path

import pytest
from tests.unit.kb_slice.private_support import protect_private
from tests.unit.kb_slice.support import BASE, Harness

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Environment, Settings
from industrial_ai.kb_slice import private_registry as reader
from industrial_ai.kb_slice.errors import SliceError
from industrial_ai.kb_slice.registry import load_registry

pytestmark = pytest.mark.security


def _settings():
    return Settings(
        environment=Environment.DEV, database_url="sqlite:///:memory:", broker_url="memory://"
    )


@pytest.mark.parametrize("target", ["file", "directory"])
@pytest.mark.parametrize("null_acl", [False, True])
def test_r2_broad_acl_rejected_before_payload(tmp_path, monkeypatch, target, null_acl):
    """启动与重载都拒绝宽权限，拒绝必须发生在读取凭据之前。

    约束：真实Windows DACL而非权限mock；边界：已有业务状态不变且不返回路径或正文。
    """
    h = Harness(tmp_path, monkeypatch)
    h.create()
    before = h.counts()
    protect_private(
        h.registry_path if target == "file" else tmp_path, public=True, null_acl=null_acl
    )
    reads = []
    monkeypatch.setattr(reader._Windows, "_read", lambda *args: reads.append(True))
    with pytest.raises(RuntimeError, match="开发切片配置未就绪"):
        create_app(_settings())
    result = h.client.get(BASE, headers=h.headers())
    assert result.status_code == 503 and result.json()["code"] == "UPSTREAM_UNAVAILABLE"
    assert result.json()["details"] == []
    assert str(tmp_path) not in result.text
    assert h.counts() == before and reads == []


def test_r2_atomic_replace_revalidates_and_recovers(tmp_path, monkeypatch):
    """替换后的宽ACL不能使用旧授权，合法替换可恢复。

    约束：完整JSON与真实原子替换；边界：恢复不重启，不丢已有会话。
    """
    h = Harness(tmp_path, monkeypatch)
    h.create()
    before = h.counts()
    replacement = tmp_path / "replacement.json"
    replacement.write_bytes(h.registry_path.read_bytes())
    protect_private(replacement, public=True)
    replacement.replace(h.registry_path)
    assert h.client.get(BASE, headers=h.headers()).status_code == 503
    assert h.counts() == before
    h.save()
    assert h.client.get(BASE, headers=h.headers()).status_code == 200
    assert h.counts() == before
    h.data["credentials"][0]["enabled"] = False
    h.save()
    assert h.client.get(BASE, headers=h.headers()).status_code == 401


@pytest.mark.parametrize(
    "name",
    [
        r"\\server\share\private\x.json",
        r"\\?\C:\private\x.json",
        r"C:\private\x.json:secret",
        r"C:\private\..\x.json",
        r"C:\private.\x.json",
        r"C:\private \x.json",
        "relative.json",
    ],
)
def test_r2_unsafe_path_never_opens(tmp_path, monkeypatch, name):
    """网络、设备、ADS与非规范路径不访问文件系统。

    约束：只传文本不访问网络；边界：断言在原生API实例化前拒绝。
    """
    calls = []
    monkeypatch.setattr(reader, "_Windows", lambda: calls.append(True))
    with pytest.raises(SliceError) as error:
        load_registry(Path(name))
    assert error.value.code == "UPSTREAM_UNAVAILABLE" and calls == []


@pytest.mark.parametrize("drive_type", [0, 1, 2, 4, 5, 6])
def test_r2_only_fixed_drive_before_open(tmp_path, monkeypatch, drive_type):
    """未知、不可用、可移除、网络等卷均拒绝。

    约束：本机合成卷分类无网络挂载；边界：拒绝前未打开登记或祖先路径。
    """
    api = reader._Windows()
    monkeypatch.setattr(api.kernel, "GetDriveTypeW", lambda path: drive_type)
    monkeypatch.setattr(reader, "_Windows", lambda: api)
    opened = []
    monkeypatch.setattr(api, "_open", lambda *args: opened.append(True))
    with pytest.raises(OSError):
        reader.read_private_registry(tmp_path / "delegation.json")
    assert opened == []


def test_r2_hardlink_rejected_before_read(tmp_path, monkeypatch):
    """同一文件的第二个硬链接导致失败关闭。

    约束：真实本机NTFS硬链接；边界：未读取内容。
    """
    h = Harness(tmp_path, monkeypatch)
    os.link(h.registry_path, tmp_path / "alias.json")
    calls = []
    monkeypatch.setattr(reader._Windows, "_read", lambda *args: calls.append(True))
    assert h.client.get(BASE, headers=h.headers()).status_code == 503
    assert calls == []


def test_r2_junction_ancestor_rejected(tmp_path, monkeypatch):
    """目录junction不能用于跳出受限路径。

    约束：只在本次临时目录构建本机链接；边界：检查发生在内容读取前。
    """
    actual = tmp_path / "actual"
    actual.mkdir()
    h = Harness(actual, monkeypatch)
    alias = tmp_path / "alias"
    result = subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(alias), str(actual)], capture_output=True, timeout=5
    )
    assert result.returncode == 0
    try:
        with pytest.raises(SliceError):
            load_registry(alias / h.registry_path.name)
    finally:
        alias.rmdir()


def test_r2_read_uses_validated_handle_during_replace(tmp_path, monkeypatch):
    """检查后替换路径仍只读取已经核验的同一文件句柄。

    约束：真实重命名再替换路径；边界：下一次重载拒绝不可信新文件，原子替换另有用例。
    """
    h = Harness(tmp_path, monkeypatch)
    replacement = tmp_path / "replacement.json"
    replacement.write_bytes(h.registry_path.read_bytes())
    protect_private(replacement, public=True)
    original = reader._Windows._read

    def _replace_then_read(api, handle, size):
        h.registry_path.rename(tmp_path / "previous.json")
        replacement.replace(h.registry_path)
        return original(api, handle, size)

    monkeypatch.setattr(reader._Windows, "_read", _replace_then_read)
    assert load_registry(h.registry_path).version == 1
    with pytest.raises(SliceError):
        load_registry(h.registry_path)


def test_r2_disabled_slice_keeps_platform_entrypoint(tmp_path, monkeypatch):
    """未启用切片时原平台无需Windows私有登记。

    约束：登记路径故意非法；边界：不得实例化文件边界或注册切片。
    """
    monkeypatch.setenv("KB_DEV_ENABLED", "false")
    monkeypatch.setenv("KB_DEV_REGISTRY_PATH", r"\\invalid\share\registry.json")
    called = []
    monkeypatch.setattr(reader, "_Windows", lambda: called.append(True))
    app = create_app(_settings())
    assert not hasattr(app.state, "kb_service") and called == []


@pytest.mark.parametrize(
    "function,result",
    [("GetSecurityInfo", 5), ("EqualSid", 0), ("GetAclInformation", 0), ("GetAce", 0)],
)
def test_r2_unconfirmable_security_fails_closed(tmp_path, monkeypatch, function, result):
    """无法查询权限或所有者不符时禁止读取。

    约束：仅合成原生API失败，不改真实账户；边界：失败返回503且未读内容。
    """
    h = Harness(tmp_path, monkeypatch)
    api = reader._Windows()
    monkeypatch.setattr(api.security, function, lambda *args: result)
    monkeypatch.setattr(reader, "_Windows", lambda: api)
    reads = []
    monkeypatch.setattr(api, "_read", lambda *args: reads.append(True))
    assert h.client.get(BASE, headers=h.headers()).status_code == 503
    assert reads == []
