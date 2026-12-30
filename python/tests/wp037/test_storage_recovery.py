"""S3 磁盘重启、真实 OS 故障和并发审计一致性。

约束：Windows 专用 OS 用例明确平台，仅操作 tmp_path；所有等待有上限。
边界：故障注入单列，不以合成内存事务替代 PG 恢复验证。
"""

import ctypes
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.isolation import MAX_BYTES, QuarantineObjects
from industrial_ai.knowledge.catalog.domain.models import (
    CatalogState,
    Context,
    DocumentVersion,
    State,
)
from tests.wp037.support import NOW, harness


@pytest.mark.integration
def test_s3_real_subprocess_restart_and_corruption(tmp_path: Path) -> None:
    """S3：新进程重新打开实际原件，不依赖对象进程缓存。

    约束：正常重启读得同一 hash，随后真实篡改得到 DOC_CORRUPT。
    边界：未演练 PG 重启或断电恢复。
    """
    h = harness(tmp_path)
    version = h.published()
    metadata = tmp_path / "synthetic-version.json"
    metadata.write_text(version.model_dump_json(), encoding="utf8")
    script = (
        "import sys,hashlib;from pathlib import Path;"
        "from industrial_ai.knowledge.catalog.domain.models import DocumentVersion;"
        "from industrial_ai.knowledge.catalog.domain.isolation import QuarantineObjects;"
        "v=DocumentVersion.model_validate_json(Path(sys.argv[2]).read_text());"
        "print(hashlib.sha256(QuarantineObjects(Path(sys.argv[1])).get(v)).hexdigest())"
    )
    command = [sys.executable, "-X", "utf8", "-c", script, str(h.objects.root), str(metadata)]
    result = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="strict", timeout=10
    )
    assert result.returncode == 0 and result.stdout.strip() == version.sha256
    (h.objects.root / version.tenant_id.hex / version.blob_id.hex).write_bytes(b"tampered")
    damaged = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="strict", timeout=10
    )
    assert damaged.returncode != 0 and "DomainError" in damaged.stderr
    assert h.repository.state.versions[version.id] == version


@pytest.mark.integration
def test_s3_real_windows_exclusive_file_lock(tmp_path: Path) -> None:
    """S3：真实 Windows 排他句柄使读取触发 OS 共享冲突。

    约束：不伪造 fstat 或 PermissionError；句柄在 finally 释放。
    边界：仅本机 Windows 平台，不将其声称跨平台验证。
    """
    assert sys.platform == "win32"
    h = harness(tmp_path)
    version = h.published()
    path = h.objects.root / version.tenant_id.hex / version.blob_id.hex
    kernel: Any = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CreateFileW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
    ]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
    assert handle not in {None, ctypes.c_void_p(-1).value}
    before = deepcopy(h.repository.state)
    try:
        with pytest.raises(DomainError) as error:
            h.service.read(h.context, version.id)
        assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
        assert error.value.__cause__ is not None
    finally:
        assert kernel.CloseHandle(handle)
    assert h.repository.state == before
    assert h.service.read(h.context, version.id) == b"synthetic evidence"


@pytest.mark.integration
def test_s3_real_junction_is_rejected(tmp_path: Path) -> None:
    """S3：实际目录 junction 不能成为隔离根。

    约束：链接和目标都在当前临时夹具，不指向项目目录。
    边界：只创建测试链接，不扫描其外部目标。
    """
    assert sys.platform == "win32"
    target, link = tmp_path / "fixture-target", tmp_path / "fixture-junction"
    target.mkdir()
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, timeout=10
    )
    assert result.returncode == 0 and link.is_junction()
    with pytest.raises(DomainError) as error:
        QuarantineObjects(link)
    assert error.value.code == ErrorCode.DOC_CORRUPT
    assert list(target.iterdir()) == []


@pytest.mark.security
def test_s3_real_replacement_between_stat_and_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S3：受控同步点执行真实文件替换，打开身份必须不匹配。

    约束：没有伪造 inode；新对象使用另一实际文件。
    边界：同步点只控制测试时序，原件均为合成内容。
    """
    h = harness(tmp_path)
    version = h.published()
    path = h.objects.root / version.tenant_id.hex / version.blob_id.hex
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"synthetic evidence")
    original_open = os.open
    changed = False

    def replace_before_open(
        file: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None
    ) -> int:
        nonlocal changed
        if Path(file) == path and not changed:
            os.replace(replacement, path)
            changed = True
        return original_open(file, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", replace_before_open)
    with pytest.raises(DomainError) as error:
        h.service.read(h.context, version.id)
    assert error.value.code == ErrorCode.DOC_CORRUPT and changed


@pytest.mark.unit
@pytest.mark.parametrize("point", ["fsync", "publish_link"])
def test_s3_failed_write_never_publishes_reference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    point: str,
) -> None:
    """S3：写入完成前的 I/O 故障不能登记成功版本。

    约束：在真实文件写入后注入明确错误，pending 保留且回执/事件回滚。
    边界：这两项是故障注入，不冒充设备真实断电。
    """
    h = harness(tmp_path)
    before = deepcopy(h.repository.state)

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("synthetic disk fault")

    monkeypatch.setattr(os, "fsync" if point == "fsync" else "link", fail)
    with pytest.raises(DomainError) as error:
        h.upload()
    assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert h.repository.state == before
    pending = tuple((h.objects.root / h.context.tenant_id.hex).iterdir())
    assert len(pending) == 1 and pending[0].suffix == ".pending"
    reopened = QuarantineObjects(h.objects.root)
    assert reopened.root == h.objects.root and pending[0].exists()


@pytest.mark.unit
def test_s3_audit_failure_rolls_back_state_and_idempotent_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S3：审计追加失败使元数据事务回滚，后续同键只登记一次。

    约束：失败原件保留隔离，不能冒充已有回执。
    边界：验证的是仓储契约，不是真实 PG 审计原子性。
    """
    h = harness(tmp_path)
    before = deepcopy(h.repository.state)
    original = h.service._event

    def fail_audit(state: CatalogState, context: Context, version_id: Any, operation: str) -> None:
        original(state, context, version_id, operation)
        raise OSError("synthetic audit failure")

    command = h.command()
    with monkeypatch.context() as patch:
        patch.setattr(h.service, "_event", fail_audit)
        with pytest.raises(DomainError):
            h.service.upload(h.context, h.space.id, command, b"fixture")
    assert h.repository.state == before
    version = h.service.upload(h.context, h.space.id, command, b"fixture")
    assert h.service.upload(h.context, h.space.id, command, b"fixture") == version
    assert sum(e[3] == "quarantined" for e in h.repository.state.events) == 1
    assert len(list((h.objects.root / h.context.tenant_id.hex).iterdir())) == 2


@pytest.mark.integration
def test_s3_revoke_and_read_two_serial_orders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S3：并发读取/撤销的两种提交顺序有确定安全结果。

    约束：read 先持锁可完成先授权读取，撤销提交后的新读取必须拒绝。
    边界：只证明单进程串行仓储；PG 跨连接线性化仍未验证。
    """
    h = harness(tmp_path)
    version = h.published()
    entered, release, revoker_started = Event(), Event(), Event()
    original = h.objects.get

    def wait_read(item: DocumentVersion) -> bytes:
        entered.set()
        assert release.wait(5)
        return original(item)

    def revoke() -> None:
        revoker_started.set()
        h.service.invalidate(h.context, version.id)

    monkeypatch.setattr(h.objects, "get", wait_read)
    with ThreadPoolExecutor(max_workers=2) as pool:
        reading = pool.submit(h.service.read, h.context, version.id)
        assert entered.wait(5)
        revoking = pool.submit(revoke)
        assert revoker_started.wait(5) and not revoking.done()
        release.set()
        assert reading.result(timeout=5) == b"synthetic evidence"
        revoking.result(timeout=5)
    with pytest.raises(DomainError) as error:
        h.service.read(h.context, version.id)
    assert error.value.code == ErrorCode.REVOKED
    events = [event[3] for event in h.repository.state.events]
    assert events[-2:] == ["read", "revoke"]
    stamp = dict(h.repository.state.tombstones)
    h.service._clock = lambda: NOW + timedelta(seconds=1)
    h.service.invalidate(h.context, version.id)
    assert h.repository.state.tombstones == stamp
    assert [e[3] for e in h.repository.state.events] == events


@pytest.mark.unit
def test_s3_cancel_and_scan_failure_atomicity(tmp_path: Path) -> None:
    """S3：取消和扫描失败状态与审计同事务保存。

    约束：提交失败时保留原隔离状态，不能单独提交失败或审计。
    边界：没有自动第四轮重试或旧缺陷变更。
    """
    h = harness(tmp_path)
    version = h.upload(b"PK archive")
    before = deepcopy(h.repository.state)
    h.repository.fail_commit = True
    with pytest.raises(DomainError):
        h.service.scan(h.context, version.id)
    assert h.repository.state == before
    h.repository.fail_commit = False
    with pytest.raises(DomainError):
        h.service.scan(h.context, version.id)
    assert h.repository.state.versions[version.id].state == State.FAILED
    assert h.repository.state.events[-1][3] == "FAILED"
    other = h.upload()
    h.service.cancel(h.context, other.id)
    assert h.repository.state.versions[other.id].state == State.FAILED
    assert h.repository.state.events[-1][3] == "cancelled"


@pytest.mark.security
def test_s3_storage_boundary_independent_of_service(tmp_path: Path) -> None:
    """S3：直接存储端口也不能绕过尺寸/标识和根目录检查。

    约束：防止未来 worker 绕过服务层造成无界写入。
    边界：没有为覆盖率直接调用抽象端口占位方法。
    """
    h = harness(tmp_path)
    for content in [b"", b"x" * (MAX_BYTES + 1)]:
        with pytest.raises(DomainError) as error:
            h.objects.put(h.context.tenant_id, content)
        assert error.value.code == ErrorCode.DOC_LIMIT
    occupied = tmp_path / "occupied"
    occupied.write_bytes(b"synthetic")
    with pytest.raises(DomainError) as error:
        QuarantineObjects(occupied)
    assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
