"""知识目录原件端口与服务专用的本机隔离存储。

目录只接收服务端生成的 UUID。调用者负责在 PG 校验租户、授权、扫描状态与保留规则。
文件落盘和 PG 不原子，先持久化，再登记引用。回收使用同一写锁与权威库回查。
"""

import os
import re
import stat
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Protocol, runtime_checkable
from uuid import UUID, uuid4

from industrial_ai.contracts.clock import SystemClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.scanning import MAX_BYTES

_NAME = re.compile(r"([a-f0-9]{32})\.(?:blob|[a-f0-9]{32}\.part)")


class BlobStore(Protocol):
    """知识版本原件的受控读写接口。

    不接受外部路径、下载地址或用户输入的租户名称，身份及对象引用由业务层核定。
    """

    def put(self, tenant_id: UUID, blob_id: UUID, data: bytes, digest: str) -> None:
        """按租户、对象编号和原件 SHA256 写入隔离区。

        同键同内容允许重投，不同内容禁止覆盖已登记原件。
        """
        ...

    def read(self, tenant_id: UUID, blob_id: UUID, digest: str, size: int) -> bytes:
        """按权威引用中的摘要与大小核验后读取。

        原件丢失或损坏须阻断读取，调用者不得降级到缓存。
        """
        ...

    def collect(self, before: datetime, referenced: Callable[[UUID, UUID], bool]) -> int:
        """回收严格早于截止时刻且权威回查确认无引用的文件，返回实际删除数。

        回查方持有与写入相同的事务锁直至本次回收完成，任何不确定状态禁止删除。
        """
        ...


@runtime_checkable
class RetiringBlobs(BlobStore, Protocol):
    """只有具备可核验处置结果的存储端口才能删除登记原件。

    已有只读或只支持无引用对象回收的端口不可替代本能力。
    """

    def purge(
        self,
        tenant_id: UUID,
        blob_id: UUID,
        digest: str,
        size: int,
        receipt: UUID,
        *,
        completed: bool,
        checkpoint: Callable[[], None],
    ) -> None:
        """在同一处置意图下确认字节已移除，丢失和已清理必须可区分。

        若已存在主库完成回执，只允许只读核对，禁止自动删除恢复出的异常副本。
        """
        ...


@contextmanager
def _storage_errors() -> Iterator[None]:
    """统一文件系统故障，去除目录与原始异常详情。

    已登记对象缺失需要经过对账恢复，普通设备故障可由调用者受控重试。
    """
    try:
        yield
    except FileNotFoundError:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "原件或隔离目录缺失") from None
    except OSError:
        raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "原件存储不可用") from None


def _check_entry(entry: os.stat_result, *, directory: bool) -> None:
    """仅允许真实目录或普通文件。

    Windows 的目录联接和其他重解析点同样会将访问重定向到隔离目录外。
    """
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    attrs = getattr(entry, "st_file_attributes", 0)
    if not expected(entry.st_mode) or attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "隔离路径类型异常")


def _directory(path: Path, *, create: bool) -> os.stat_result:
    """逐级检查祖先目录，避免递归创建时隐式穿越已有链接。

    POSIX 目录须由服务账号独占，Windows 须由部署方预设服务私有 ACL。
    """
    for parent in (*reversed(path.parents), path):
        try:
            entry = parent.lstat()
        except FileNotFoundError:
            if not create:
                raise
            parent.mkdir(mode=0o700, exist_ok=True)
            entry = parent.lstat()
        _check_entry(entry, directory=True)
    if sys.platform != "win32" and (entry.st_uid != os.geteuid() or entry.st_mode & 0o077):
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "隔离目录权限不满足要求")
    return entry


def _open_private(name: str, flags: int) -> int:
    """限制新文件访问权限，平台支持时在打开文件的系统调用中禁用跟随链接。

    读取时还要比较打开文件与目录项的设备和文件编号，避免检查后被替换。
    """
    return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), 0o600)


def _verified(path: Path, digest: str, size: int, error: ErrorCode) -> bytes:
    """只交付与权威大小、摘要完全匹配的单链接普通文件。

    先核对文件大小再限量读取，多读一字节用于发现并发追加。
    """
    entry = path.lstat()
    _check_entry(entry, directory=False)
    if entry.st_nlink != 1:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "原件链接异常")
    if entry.st_size != size:
        raise DomainError(error, "原件大小不一致")
    with open(path, "rb", opener=_open_private) as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(opened, entry) or opened.st_nlink != 1:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "读取期间原件被替换")
        data = stream.read(size + 1)
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise DomainError(error, "原件校验失败")
    return data


def _publish(part: Path, target: Path, digest: str, size: int) -> None:
    """在同一卷原子占用最终名称，竞争失败时核验已登记对象。

    Windows 重命名天然拒绝覆盖。POSIX 以目录锁串行化占名与去掉临时链接，
    避免同时到达的重试看到短暂的双链接。目录锁不能替代权威库事务锁。
    """
    if sys.platform == "win32":
        try:
            part.rename(target)
        except FileExistsError:
            _verified(target, digest, size, ErrorCode.VERSION_CONFLICT)
        return

    import fcntl

    folder = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX)
        try:
            os.link(
                part.name, target.name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False
            )
        except FileExistsError:
            _verified(target, digest, size, ErrorCode.VERSION_CONFLICT)
        else:
            os.unlink(part.name, dir_fd=folder)
        os.fsync(folder)
    finally:
        os.close(folder)


def _present(path: Path) -> os.stat_result | None:
    """拒绝将符号链接、重解析点、硬链接或存储错误解释为对象不存在。

    只有确切的条目缺失才返回空，处置意图和目录身份由上层复核。
    """
    try:
        entry = path.lstat()
    except FileNotFoundError:
        return None
    _check_entry(entry, directory=False)
    if entry.st_nlink != 1:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "处置对象链接异常")
    return entry


def _sync_folder(folder: Path) -> None:
    """在支持目录刷盘的平台持久化同卷改名。

    本机存储故障须通过主库意图与原件、处置标记联合复核。
    """
    if sys.platform != "win32":
        handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)


class PrivateBlobs:
    """单机服务私有文件系统适配器，隔离根及其祖先不得允许非受信进程改名或替换。

    只支持本机文件系统。对象编号不可复用。写入方从 put 前至引用登记提交持锁，
    回收方在同一锁下读取最新已提交引用并完成删除，可选独占维护窗口执行。
    """

    def __init__(self, root: Path) -> None:
        """初始化独立隔离目录并保存目录身份。

        禁止磁盘根目录、父级跳转与网络共享，重启前不可切换存储目录。
        """
        if (
            ".." in root.parts
            or root.absolute().parent == root.absolute()
            or root.drive.startswith("\\\\")
        ):
            raise DomainError(ErrorCode.DATA_RESTRICTED, "隔离目录配置无效")
        self._root = root.absolute()
        with _storage_errors():
            self._identity = _directory(self._root, create=True)

    def _guard(self) -> None:
        """核查运行期间隔离目录未被替换。

        每次入口都重新比对根目录的设备、编号与路径层级。
        """
        if not os.path.samestat(self._identity, _directory(self._root, create=False)):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "隔离目录身份变化")

    def _target(self, tenant_id: UUID, blob_id: UUID, *, create: bool) -> Path:
        """用租户和原件编号定位内部路径。

        严格拒绝字符串、路径或可重写 hex 的对象，读取不会创建缺失目录。
        """
        if type(tenant_id) is not UUID or type(blob_id) is not UUID:
            raise DomainError(ErrorCode.DATA_RESTRICTED, "原件标识无效")
        self._guard()
        folder = self._root / tenant_id.hex
        _directory(folder, create=create)
        return folder / f"{blob_id.hex}.blob"

    def put(self, tenant_id: UUID, blob_id: UUID, data: bytes, digest: str) -> None:
        """在同一租户目录排他创建临时对象，刷盘并回读校验后原子登记不可变文件名。

        相同内容重试只验证既有对象。后续 PG 事务失败时保留孤儿供延迟回收。
        """
        if type(data) is not bytes or len(data) > MAX_BYTES:
            raise DomainError(ErrorCode.DOC_LIMIT, "原件超出存储限制")
        if type(digest) is not str or sha256(data).hexdigest() != digest:
            raise DomainError(ErrorCode.DOC_CORRUPT, "上传摘要不符")
        with _storage_errors():
            target = self._target(tenant_id, blob_id, create=True)
            # 处置开始后该编号永不复用。即使收到迟到的原件写入，也不能在
            # 主库拒绝登记前先把已经移除的字节重新写回隔离区。
            try:
                target.with_suffix(".retired").lstat()
            except FileNotFoundError:
                pass
            else:
                raise DomainError(ErrorCode.REVOKED, "原件已进入处置")
            part = target.with_suffix(f".{uuid4().hex}.part")
            created = False
            try:
                with open(part, "xb", opener=_open_private) as stream:
                    created = True
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                _verified(part, digest, len(data), ErrorCode.RECOVERY_REQUIRED)
                _publish(part, target, digest, len(data))
            finally:
                if created:
                    part.unlink(missing_ok=True)

    def read(self, tenant_id: UUID, blob_id: UUID, digest: str, size: int) -> bytes:
        """凭已授权版本元数据读取原件。

        所有缺失、损坏及存储异常均显式阻断，原文和路径不进入错误。
        """
        if type(size) is not int or not 0 <= size <= MAX_BYTES or type(digest) is not str:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "原件元数据异常")
        with _storage_errors():
            target = self._target(tenant_id, blob_id, create=False)
            return _verified(target, digest, size, ErrorCode.RECOVERY_REQUIRED)

    def purge(
        self,
        tenant_id: UUID,
        blob_id: UUID,
        digest: str,
        size: int,
        receipt: UUID,
        *,
        completed: bool,
        checkpoint: Callable[[], None],
    ) -> None:
        """在主库已提交处置意图后，独占原件并移除正文。

        原件和处置中间文件必须恰好存在一个。先改名再清空，中断后仍可校验
        完整内容或确认空标记。标记绑定原件和意图，普通孤儿回收不会触碰它。
        """
        if (
            type(receipt) is not UUID
            or not receipt.int
            or type(size) is not int
            or not 0 < size <= MAX_BYTES
            or type(digest) is not str
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or type(completed) is not bool
        ):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "处置元数据异常")
        with _storage_errors():
            source = self._target(tenant_id, blob_id, create=False)
            folder = source.with_suffix(".retired")
            original = _present(source)
            if original is not None:
                if completed:
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "已处置原件出现异常副本")
                _verified(source, digest, size, ErrorCode.RECOVERY_REQUIRED)
                checkpoint()
            _directory(folder, create=original is not None)
            marker = folder / f"{receipt.hex}.retired"
            # 隔离恢复可能同时带入旧的处置目录。即便当前回执已有空标记，
            # 也须阻断其他回执或遗留正文，不能据此误报处置完成。
            if any(entry.name != marker.name for entry in folder.iterdir()):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "存在其他处置副本")
            staged = _present(marker)
            if (original is None) == (staged is None):
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "处置原件缺失或存在冲突副本")
            if staged is not None and staged.st_size == 0:
                # 截断成功后主库提交可能失败。只认可此意图形成的空标记，
                # 不能把任意找不到原件的情形当作删除成功。
                with open(marker, "r+b", opener=_open_private) as stream:
                    opened = os.fstat(stream.fileno())
                    if (
                        not os.path.samestat(staged, opened)
                        or opened.st_size
                        or opened.st_nlink != 1
                    ):
                        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "处置标记异常")
                    os.fsync(stream.fileno())
                _sync_folder(folder)
                _sync_folder(source.parent)
                return
            if completed:
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "已处置原件出现异常副本")
            if original is not None:
                checkpoint()
                current = _present(self._target(tenant_id, blob_id, create=False))
                if (
                    current is None
                    or not os.path.samestat(original, current)
                    or _present(marker) is not None
                ):
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "处置前原件发生变化")
                # 主库对象锁与私有目录独占约束覆盖改名和截断。中断后的中间文件
                # 不再是可下载对象，也不能由其他处置意图继续使用。
                source.rename(marker)
                staged = _present(marker)
                if staged is None or not os.path.samestat(original, staged):
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "处置文件身份变化")
            if staged is None:
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "处置文件缺失")
            _sync_folder(folder)
            _sync_folder(source.parent)
            with open(marker, "r+b", opener=_open_private) as stream:
                opened = os.fstat(stream.fileno())
                if (
                    not os.path.samestat(staged, opened)
                    or opened.st_nlink != 1
                    or opened.st_size != size
                    or sha256(stream.read(size + 1)).hexdigest() != digest
                ):
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "处置前原件校验失败")
                checkpoint()
                current = _present(marker)
                if (
                    current is None
                    or not os.path.samestat(current, opened)
                    or current.st_mtime_ns != opened.st_mtime_ns
                    or _present(self._target(tenant_id, blob_id, create=False)) is not None
                ):
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "处置期间原件发生变化")
                stream.truncate(0)
                os.fsync(stream.fileno())
            final = _present(marker)
            if final is None or not os.path.samestat(final, opened) or final.st_size:
                raise DomainError(ErrorCode.RECOVERY_REQUIRED, "无法确认原件处置结果")

    def collect(self, before: datetime, referenced: Callable[[UUID, UUID], bool]) -> int:
        """删除过期、权威确认无引用、回查后仍未改变的隔离文件。

        截止时间需包含事务和上传的安全宽限。回查失败终止本轮，已清理文件无需重做。
        """
        if before.utcoffset() is None or before > SystemClock().now():
            raise DomainError(ErrorCode.DATA_RESTRICTED, "清理时间无效")
        cutoff = before.timestamp()
        removed = 0
        with _storage_errors():
            self._guard()
            for folder in self._root.iterdir():
                if not re.fullmatch("[a-f0-9]{32}", folder.name):
                    continue
                _directory(folder, create=False)
                tenant = UUID(hex=folder.name)
                for path in folder.iterdir():
                    match = _NAME.fullmatch(path.name)
                    if match:
                        removed += self._discard(
                            path, tenant, UUID(hex=match[1]), cutoff, referenced
                        )
        return removed

    def _discard(
        self,
        path: Path,
        tenant: UUID,
        blob: UUID,
        cutoff: float,
        referenced: Callable[[UUID, UUID], bool],
    ) -> int:
        """核验目标与权威引用，删除前复核目录和文件身份。

        回查只能返回明确的布尔值，数据库连接中断、异常与未知结果一律停止。
        """
        try:
            old = path.lstat()
        except FileNotFoundError:
            return 0
        _check_entry(old, directory=False)
        if old.st_mtime >= cutoff:
            return 0
        try:
            keep = referenced(tenant, blob)
        except DomainError:
            raise
        except Exception:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "原件引用核查失败") from None
        if keep is True:
            return 0
        if keep is not False:
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "原件引用状态未知")
        target = self._target(tenant, blob, create=False)
        try:
            new = path.lstat()
            _check_entry(new, directory=False)
            if not os.path.samestat(old, new) or old.st_mtime_ns != new.st_mtime_ns:
                return 0
            # 崩溃可能留下占名成功但未移除的临时硬链接。只拆除能与同一对象
            # 最终名称对应的临时链接，其余未知链接保留给存储巡检。
            if new.st_nlink != 1 and not (
                new.st_nlink == 2
                and path.suffix == ".part"
                and os.path.samestat(new, target.lstat())
            ):
                return 0
            path.unlink()
        except FileNotFoundError:
            return 0
        return 1
