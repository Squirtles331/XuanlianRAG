"""WP-037 使用服务独占的临时目录验证原件一致性。

各例均使用全新虚构租户和真实文件系统，故障注入只影响本例。
"""

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from threading import Barrier
from typing import cast
from uuid import UUID, uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog import blobs
from industrial_ai.knowledge.catalog.blobs import BlobStore, PrivateBlobs
from industrial_ai.knowledge.catalog.scanning import MAX_BYTES

pytestmark = pytest.mark.unit

_DATA = b"isolated example"
_HASH = sha256(_DATA).hexdigest()
_OLD = datetime(2024, 1, 1, tzinfo=UTC)
_CUTOFF = _OLD + timedelta(days=1)


def _stored(root: Path) -> tuple[BlobStore, UUID, UUID, Path]:
    """写入一份虚构原件并回拨文件时间。

    仅修改测试目录中的文件，不依赖系统时钟的实际精度。
    """
    store = PrivateBlobs(root)
    tenant, blob = uuid4(), uuid4()
    store.put(tenant, blob, _DATA, _HASH)
    path = root / tenant.hex / f"{blob.hex}.blob"
    os.utime(path, (_OLD.timestamp(), _OLD.timestamp()))
    return store, tenant, blob, path


@pytest.mark.security
def test_scope_and_immutable_replay(tmp_path: Path) -> None:
    """同内容和相同对象编号跨租户仍使用独立物理文件。

    写入重投保留已有对象身份和修改时间，读错租户不能创建空目录。
    """
    store, tenant, blob, path = _stored(tmp_path)
    other = uuid4()
    with pytest.raises(DomainError) as missing:
        store.read(other, blob, _HASH, len(_DATA))
    assert missing.value.code == ErrorCode.RECOVERY_REQUIRED
    assert not (tmp_path / other.hex).exists()
    store.put(other, blob, _DATA, _HASH)
    sibling = tmp_path / other.hex / path.name
    assert not sibling.samefile(path)
    original = path.stat()
    store.put(tenant, blob, _DATA, _HASH)
    assert os.path.samestat(original, path.stat()) and path.stat().st_mtime == _OLD.timestamp()
    for payload in (b"x", b"x" * len(_DATA)):
        with pytest.raises(DomainError) as conflict:
            store.put(tenant, blob, payload, sha256(payload).hexdigest())
        assert conflict.value.code == ErrorCode.VERSION_CONFLICT
    assert store.read(tenant, blob, _HASH, len(_DATA)) == _DATA
    assert store.read(other, blob, _HASH, len(_DATA)) == _DATA
    assert not list(tmp_path.rglob("*.part"))


@pytest.mark.security
@pytest.mark.parametrize("replacement", [None, b"short", b"x" * len(_DATA)])
def test_lost_or_changed_original(tmp_path: Path, replacement: bytes | None) -> None:
    """已登记原件的缺失、长度变化或等长篡改必须阻断后续读取。

    错误只暴露稳定分类，不返回原文、文件位置或可重试建议。
    """
    store, tenant, blob, path = _stored(tmp_path)
    if replacement is None:
        path.unlink()
    else:
        path.write_bytes(replacement)
    with pytest.raises(DomainError) as failure:
        store.read(tenant, blob, _HASH, len(_DATA))
    assert failure.value.code == ErrorCode.RECOVERY_REQUIRED
    assert not failure.value.retryable
    assert str(tmp_path) not in str(failure.value) and _DATA.decode() not in str(failure.value)


def test_invalid_uploads_do_not_leave_files(tmp_path: Path) -> None:
    """不符合摘要或超过上传容量时拒绝存储。

    异常读取长度也不得触发超大分配。
    """
    store = PrivateBlobs(tmp_path)
    tenant, blob = uuid4(), uuid4()
    with pytest.raises(DomainError) as invalid:
        store.put(tenant, blob, _DATA, "0" * 64)
    assert invalid.value.code == ErrorCode.DOC_CORRUPT
    with pytest.raises(DomainError) as excessive:
        store.put(tenant, blob, bytes(MAX_BYTES + 1), _HASH)
    assert excessive.value.code == ErrorCode.DOC_LIMIT
    with pytest.raises(DomainError) as bad_size:
        store.read(tenant, blob, _HASH, 2**65)
    assert bad_size.value.code == ErrorCode.RECOVERY_REQUIRED
    assert not list(tmp_path.iterdir())


def test_disk_failure_cleans_only_own_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """临时名碰撞和刷盘失败后可恢复，不删除别人的待提交文件。

    故障期间目录内始终不存在本次未完成对象的正式文件。
    """
    store, tenant, blob, path = _stored(tmp_path)
    attempt = uuid4()
    part = path.with_suffix(f".{attempt.hex}.part")
    part.write_bytes(b"other upload")

    def fail_flush(fd: int) -> None:
        """模拟本例中设备刷盘失败。

        异常带有虚构的设备详情，用于验证对外错误脱敏。
        """
        raise OSError(f"device {fd}")

    with monkeypatch.context() as patch:
        patch.setattr(blobs, "uuid4", lambda: attempt)
        with pytest.raises(DomainError) as collision:
            store.put(tenant, blob, _DATA, _HASH)
        assert collision.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    next_blob = uuid4()
    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", fail_flush)
        with pytest.raises(DomainError) as error:
            store.put(tenant, next_blob, _DATA, _HASH)
        assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
        assert error.value.retryable and "device" not in str(error.value)
    assert set(path.parent.iterdir()) == {path, part}
    assert part.read_bytes() == b"other upload"
    store.put(tenant, next_blob, _DATA, _HASH)
    assert store.read(tenant, next_blob, _HASH, len(_DATA)) == _DATA


@pytest.mark.security
def test_no_path_supplied_by_caller(tmp_path: Path) -> None:
    """租户和对象编号不能替换为外部字符串或路径。

    存储根的父目录跳转、根目录替换也必须被阻断。
    """
    root = tmp_path / "isolated"
    store = PrivateBlobs(root)
    unsafe = cast(UUID, "../other")
    for tenant, blob in ((unsafe, uuid4()), (uuid4(), unsafe)):
        with pytest.raises(DomainError) as rejected:
            store.put(tenant, blob, _DATA, _HASH)
        assert rejected.value.code == ErrorCode.DATA_RESTRICTED
    with pytest.raises(DomainError, match="目录配置"):
        PrivateBlobs(root / ".." / "other")
    root.rename(tmp_path / "original")
    root.mkdir(mode=0o700)
    with pytest.raises(DomainError, match="目录身份"):
        store.put(uuid4(), uuid4(), _DATA, _HASH)
    assert not list(root.iterdir()) and not (tmp_path / "other").exists()


@pytest.mark.security
def test_refuse_hardlink_to_another_file(tmp_path: Path) -> None:
    """不可将已有硬链接当成上传版本或读取来源。

    即使大小与摘要相同也拒绝跨对象共享物理字节。
    """
    store, tenant, blob, path = _stored(tmp_path)
    sibling = tmp_path / "outside"
    sibling.hardlink_to(path)
    with pytest.raises(DomainError, match="链接异常"):
        store.read(tenant, blob, _HASH, len(_DATA))
    with pytest.raises(DomainError, match="链接异常"):
        store.put(tenant, blob, _DATA, _HASH)
    assert store.collect(_CUTOFF, lambda *_: False) == 0
    assert sibling.read_bytes() == _DATA


@pytest.mark.security
def test_replacement_before_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """即使替代文件与原件内容一致，检查和打开之间的文件替换也要拒绝。

    在文件打开器中切换同一临时目录的文件，复核描述符身份检查实际阻断读取。
    """
    store, tenant, blob, path = _stored(tmp_path)
    replacement = path.with_suffix(".replacement")
    replacement.write_bytes(_DATA)
    original = blobs._open_private

    def swap(name: str, flags: int) -> int:
        """在受控目录中替换即将读取的对象。

        保留真实描述符供文件编号核对。
        """
        replacement.replace(path)
        return original(name, flags)

    monkeypatch.setattr(blobs, "_open_private", swap)
    with pytest.raises(DomainError, match="读取期间原件被替换"):
        store.read(tenant, blob, _HASH, len(_DATA))


@pytest.mark.security
def test_no_follow_directory_links(tmp_path: Path) -> None:
    """真实 Windows 联接或 POSIX 符号链接都不得跳出隔离区。

    构造仅指向同一测试目录内的独立子目录，不依赖特殊系统权限。
    """
    root = tmp_path / "isolated"
    store = PrivateBlobs(root)
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    tenant, blob = uuid4(), uuid4()
    alias = root / tenant.hex
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(outside), str(alias))
    else:
        alias.symlink_to(outside, target_is_directory=True)
    with pytest.raises(DomainError, match="路径类型异常"):
        PrivateBlobs(alias / "nested")
    with pytest.raises(DomainError, match="路径类型异常"):
        store.put(tenant, blob, _DATA, _HASH)
    with pytest.raises(DomainError, match="路径类型异常"):
        store.read(tenant, blob, _HASH, len(_DATA))
    with pytest.raises(DomainError, match="路径类型异常"):
        store.collect(_CUTOFF, lambda *_: False)
    assert not list(outside.iterdir())


def test_concurrent_upload_never_replaces_winner(tmp_path: Path) -> None:
    """同一目标下两个并发写入只有一个版本可登记。

    两个独立实例用真实文件系统竞争，校验冲突方未覆盖成功方的原始字节。
    """
    start = Barrier(2, timeout=10)
    tenant, blob = uuid4(), uuid4()

    def write(payload: bytes) -> bytes | ErrorCode:
        """在屏障同时启动两个不同的版本。

        保留失败分类以区分版本冲突和普通设备故障。
        """
        store = PrivateBlobs(tmp_path)
        start.wait()
        try:
            store.put(tenant, blob, payload, sha256(payload).hexdigest())
        except DomainError as failure:
            return failure.code
        return payload

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, (b"first", b"second")))
    winners = [item for item in results if isinstance(item, bytes)]
    assert len(winners) == 1
    assert ErrorCode.VERSION_CONFLICT in results
    files = list((tmp_path / tenant.hex).iterdir())
    assert len(files) == 1 and files[0].read_bytes() == winners[0]


def test_collect_rechecks_references_and_age(tmp_path: Path) -> None:
    """清理过期未登记对象和中断上传，保留引用、边界时间与无关文件。

    同名跨租户隔离，回调参数必须同时包含租户和对象编号。
    """
    store, tenant, blob, path = _stored(tmp_path)
    other = uuid4()
    store.put(other, blob, _DATA, _HASH)
    stale = tmp_path / other.hex / path.name
    partial_id = uuid4()
    partial = path.parent / f"{partial_id.hex}.{uuid4().hex}.part"
    ignored = path.parent / "unrelated.txt"
    marker = tmp_path / "marker"
    boundary = path.parent / f"{uuid4().hex}.blob"
    for item in (partial, ignored, marker, boundary):
        item.write_bytes(b"test")
    for item in (stale, partial, ignored, marker):
        os.utime(item, (_OLD.timestamp(), _OLD.timestamp()))
    os.utime(boundary, (_CUTOFF.timestamp(), _CUTOFF.timestamp()))
    seen: list[tuple[UUID, UUID]] = []

    def lookup(owner: UUID, key: UUID) -> bool:
        """仅保留第一个租户的已登记原件。

        累积回查参数以检查时间及文件名过滤发生在访问 PG 之前。
        """
        seen.append((owner, key))
        return (owner, key) == (tenant, blob)

    assert store.collect(_CUTOFF, lookup) == 2
    assert set(seen) == {(tenant, blob), (tenant, partial_id), (other, blob)}
    assert path.exists() and ignored.exists() and marker.exists() and boundary.exists()
    assert not partial.exists() and not stale.exists()
    assert store.collect(_CUTOFF, lookup) == 0


def test_collect_recovers_interrupted_link(tmp_path: Path) -> None:
    """模拟原子占名与移除临时名之间的进程中断。

    只允许拆除同一对象的临时链接，后续轮次最终收敛到无孤儿状态。
    """
    store, _, _, path = _stored(tmp_path)
    part = path.with_suffix(f".{uuid4().hex}.part")
    part.hardlink_to(path)
    assert store.collect(_CUTOFF, lambda *_: True) == 0
    removed = sum(store.collect(_CUTOFF, lambda *_: False) for _ in range(2))
    assert removed == 2 and not part.exists() and not path.exists()


def test_collect_is_fail_closed(tmp_path: Path) -> None:
    """权威回查超时、拒绝或不确定以及无效截止时间均不允许删除。

    原始异常只保留脱敏分类，拒绝类领域异常原样上报。
    """
    store, _, _, path = _stored(tmp_path)

    def timeout(*_: UUID) -> bool:
        """模拟租户权威库超时。

        原始故障文本不应出现在回收报错中。
        """
        raise TimeoutError("private")

    def denied(*_: UUID) -> bool:
        """模拟保留规则拒绝操作。

        禁止将拒绝自动转换为可重试错误。
        """
        raise DomainError(ErrorCode.ACL_DENIED, "保留")

    for invalid in (_CUTOFF.replace(tzinfo=None), datetime.now(UTC) + timedelta(days=1)):
        with pytest.raises(DomainError, match="清理时间"):
            store.collect(invalid, lambda *_: False)
    with pytest.raises(DomainError) as failure:
        store.collect(_CUTOFF, timeout)
    assert failure.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert "private" not in str(failure.value)
    with pytest.raises(DomainError, match="保留"):
        store.collect(_CUTOFF, denied)
    with pytest.raises(DomainError, match="状态未知"):
        store.collect(_CUTOFF, lambda *_: cast(bool, None))
    assert path.read_bytes() == _DATA


@pytest.mark.parametrize("change", ["replace", "touch", "gone"])
def test_collect_rechecks_file_after_query(tmp_path: Path, change: str) -> None:
    """数据库回查期间文件发生变更则放弃本次删除。

    同名替换即使保留原修改时间也必须通过文件身份检查发现。
    """
    store, _, _, path = _stored(tmp_path)

    def change_entry(*_: UUID) -> bool:
        """在同一临时目录中模拟外部维护。

        重现文件状态检查与最终删除之间的变更窗口。
        """
        if change == "gone":
            path.unlink()
        elif change == "touch":
            path.touch()
        else:
            updated = path.with_suffix(".updated")
            updated.write_bytes(b"replacement")
            os.utime(updated, (_OLD.timestamp(), _OLD.timestamp()))
            updated.replace(path)
        return False

    assert store.collect(_CUTOFF, change_entry) == 0
    assert path.exists() == (change != "gone")
    if change == "replace":
        assert path.read_bytes() == b"replacement"
