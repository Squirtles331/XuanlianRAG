"""IO2：恢复计划读取已枚举的登记原件时，超时由目录事务分类。

约束：保留真实文件、合成授权与校验过程，只向目标底层读取操作注入故障。
边界：共享的 get 和 precheck 没有请求上下文，继续返回原有领域错误。
"""

import hashlib
import os
from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import DocumentVersion
from industrial_ai.knowledge.catalog.domain.precheck import BINARY_TYPES
from industrial_ai.knowledge.catalog.domain.recovery import RecoveryAction, RecoveryItem
from tests.wp037.binary_support import binary_harness, envelope
from tests.wp037.support import NOW, harness

_MARKER = r"X:\synthetic-io2\private-object"
_FLAGS = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)


def _snapshot(root: Path) -> dict[Path, tuple[int, int, int, int, int, int, bytes]]:
    """记录隔离目录和原件，识别意外新增、替换或改写。

    约束：仅核验本例合成文件，在注入窗口外读取。
    边界：访问时间会受读取影响，不纳入比较。
    """
    snapshot: dict[Path, tuple[int, int, int, int, int, int, bytes]] = {}
    for path in root.rglob("*"):
        info = path.lstat()
        key = path.relative_to(root)
        digest = hashlib.sha256(path.read_bytes()).digest() if path.is_file() else b""
        snapshot[key] = (
            info.st_dev,
            info.st_ino,
            info.st_mode,
            info.st_nlink,
            info.st_size,
            info.st_mtime_ns,
            digest,
        )
    return snapshot


def _keep(path: Path, version: DocumentVersion) -> RecoveryItem:
    """从调用前的物理身份和登记版本独立计算指纹。

    约束：测试原件已经发布，唯一合法动作是保留。
    边界：不调用计划生成代码构造预期结果。
    """
    info = path.lstat()
    basis = (
        str(version.blob_id),
        info.st_ino,
        info.st_dev,
        info.st_mtime_ns,
        version.sha256,
        version.row_version,
        version.state.value,
    )
    fingerprint = hashlib.sha256(repr(basis).encode()).hexdigest()
    return RecoveryItem(version.blob_id, RecoveryAction.KEEP, "referenced", fingerprint)


def _observe(
    patch: pytest.MonkeyPatch, target: Path, failure: OSError | None, after_read: bool
) -> list[str]:
    """分开记录枚举完成、只读打开和原件读完后的复核。

    约束：仅匹配目标路径与只读标志，读后故障还须匹配同一描述符及文件末尾。
    边界：枚举完整委托给真实目录，缺失通过打开异常模拟，不删除文件。
    """
    iterdir, open_file, fstat = Path.iterdir, os.open, os.fstat
    events: list[str] = []
    size = target.stat().st_size
    descriptor: int | None = None

    def observed_entries(path: Path) -> Iterator[Path]:
        yield from iterdir(path)
        if path == target.parent:
            events.append("enumerated")

    def observed_open(
        file: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None
    ) -> int:
        nonlocal descriptor
        if file == target and flags == _FLAGS and dir_fd is None:
            events.append("open")
            if failure is not None and not after_read:
                raise failure
            descriptor = open_file(file, flags, mode, dir_fd=dir_fd)
            return descriptor
        return open_file(file, flags, mode, dir_fd=dir_fd)

    def observed_fstat(fd: int) -> os.stat_result:
        if fd == descriptor and os.lseek(fd, 0, os.SEEK_CUR) == size:
            events.append("after_read")
            if failure is not None and after_read:
                raise failure
        return fstat(fd)

    patch.setattr(Path, "iterdir", observed_entries)
    patch.setattr(os, "open", observed_open)
    patch.setattr(os, "fstat", observed_fstat)
    return events


def _assert_fields(
    error: DomainError,
    code: ErrorCode,
    message: str,
    retryable: bool,
    trace: UUID | None = None,
) -> None:
    """逐字段核对原生错误及公开字典，避免路径或额外明细泄露。

    约束：只有目录事务提供唯一请求关联，底层端口不伪造 trace。
    边界：异常原因仅内部核对，不能混入公开消息。
    """
    details = [] if trace is None else [{"type": "trace_id", "message": str(trace)}]
    expected = {"code": code.value, "message": message, "retryable": retryable, "details": details}
    native = {
        "code": error.code.value,
        "message": error.message,
        "retryable": error.retryable,
        "details": [detail.model_dump() for detail in error.details],
    }
    public = error.to_problem()
    for fields in (native, public):
        assert _MARKER not in fields["message"]
        assert fields["details"] == details
    exact = native == expected, public == expected
    assert exact == (True, True), (error.code.value, error.retryable, error.message)
    assert error.code is code and error.retryable is retryable and public["retryable"] is retryable


def _assert_storage_error(error: DomainError, failure: OSError) -> None:
    """核对共享对象端口的安全包装。

    约束：保留原始异常身份，不透传其消息。
    边界：此处尚无服务层 trace。
    """
    _assert_fields(error, ErrorCode.DEPENDENCY_UNAVAILABLE, "隔离对象读取失败", True)
    assert error.__cause__ is failure


@pytest.mark.unit
@pytest.mark.parametrize(
    "scenario", ["normal", "open_timeout", "after_read_timeout", "os_error", "missing", "deadline"]
)
def test_recovery_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str) -> None:
    """已登记原件的底层读取故障不能泄露部分恢复计划。

    约束：仅入口截止组耗尽请求预算，其他组在真实枚举完成后检查原件。
    边界：已列出后打开失败为损坏项，普通故障和超时均中止本次调用。
    """
    h = harness(tmp_path)
    version = h.published()
    h.authority.allow(h.context, h.space, {"reconcile_tenant"})
    h.authority.calls.clear()
    path = h.objects.root / version.tenant_id.hex / version.blob_id.hex
    expected = _keep(path, version)
    context = h.context
    failure: OSError | None = None
    if scenario == "deadline":
        context = context.model_copy(update={"deadline_at": NOW})
    elif scenario == "missing":
        failure = FileNotFoundError(_MARKER)
        expected = RecoveryItem(version.blob_id, RecoveryAction.CORRUPT, "object_unsafe", "")
    elif scenario == "os_error":
        failure = OSError(_MARKER)
    elif scenario in {"open_timeout", "after_read_timeout"}:
        failure = TimeoutError(_MARKER)
    assert (context.deadline_at <= NOW) == (scenario == "deadline")
    state, objects = deepcopy(h.repository.state), _snapshot(h.objects.root)
    with monkeypatch.context() as patch:
        events = _observe(patch, path, failure, scenario == "after_read_timeout")
        if scenario in {"normal", "missing"}:
            assert h.service.plan_recovery(context, h.space.id) == (expected,)
        else:
            with pytest.raises(DomainError) as caught:
                h.service.plan_recovery(context, h.space.id)

    assert h.repository.state == state and _snapshot(h.objects.root) == objects
    if scenario == "deadline":
        assert events == [] and h.authority.calls == []
        _assert_fields(
            caught.value,
            ErrorCode.DEADLINE_EXCEEDED,
            "目录操作截止时间已到",
            False,
            context.trace_id,
        )
        assert caught.value.__cause__ is None
        return
    expected_events = ["enumerated", "open"]
    if scenario in {"normal", "after_read_timeout"}:
        expected_events.append("after_read")
    assert events == expected_events
    if scenario in {"normal", "missing"}:
        assert h.authority.calls == ["reconcile_tenant"] * 2
        return
    assert h.authority.calls == ["reconcile_tenant"]
    error = caught.value
    if isinstance(failure, TimeoutError):
        _assert_fields(error, ErrorCode.DEADLINE_EXCEEDED, "目录依赖超时", False, context.trace_id)
        assert error.__cause__ is failure
    else:
        _assert_fields(
            error, ErrorCode.DEPENDENCY_UNAVAILABLE, "目录操作未完成", True, context.trace_id
        )
        assert isinstance(error.__cause__, DomainError) and failure is not None
        _assert_storage_error(error.__cause__, failure)


@pytest.mark.unit
@pytest.mark.parametrize("entry", ["get", "precheck"])
@pytest.mark.parametrize("scenario", ["open_timeout", "after_read_timeout", "os_error"])
def test_default_read_wrapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str, scenario: str
) -> None:
    """默认对象端口必须维持原有的领域包装和原始原因。

    约束：预检使用显式准入的合成外壳，两入口均真实打开目标对象。
    边界：直接调用对象端口，不授予维护许可或生成服务层关联明细。
    """
    h = binary_harness(tmp_path)
    version = h.upload(envelope("pdf"), filename="fixture.pdf", media_type=BINARY_TYPES[".pdf"])
    path = h.objects.root / version.tenant_id.hex / version.blob_id.hex
    state, objects = deepcopy(h.repository.state), _snapshot(h.objects.root)
    failure = OSError(_MARKER) if scenario == "os_error" else TimeoutError(_MARKER)
    after_read = scenario == "after_read_timeout"
    with monkeypatch.context() as patch:
        events = _observe(patch, path, failure, after_read)
        with pytest.raises(DomainError) as caught:
            if entry == "get":
                h.objects.get(version)
            else:
                h.objects.precheck(version)
    assert events == (["open", "after_read"] if after_read else ["open"])
    assert h.repository.state == state and _snapshot(h.objects.root) == objects
    _assert_storage_error(caught.value, failure)
