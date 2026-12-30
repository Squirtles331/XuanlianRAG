"""IO1：恢复计划必须区分枚举超时、请求截止和普通磁盘故障。

约束：完成合成发布和维护授权后，只拦截本租户的目录枚举。
边界：读取真实隔离文件，异常由测试注入，不依赖设备故障或外部服务。
"""

import hashlib
from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path
from uuid import UUID

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import DocumentVersion
from industrial_ai.knowledge.catalog.domain.recovery import RecoveryAction, RecoveryItem
from tests.wp037.support import NOW, harness

_MARKER = r"X:\synthetic-io1\private-namespace"


def _snapshot(root: Path) -> dict[Path, tuple[int, int, int, int, str]]:
    """核对目录结构、文件身份与内容，防止只读计划修改原件。

    约束：只遍历合成夹具根，避开故障注入窗口。
    边界：读取可能改变访问时间，故只比较修改时间。
    """
    entries = {}
    for path in root.rglob("*"):
        info = path.lstat()
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
        entries[path.relative_to(root)] = (
            info.st_mode,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            digest,
        )
    return entries


def _expected_item(namespace: Path, version: DocumentVersion) -> RecoveryItem:
    """以调用前的文件和已发布版本独立计算唯一计划项。

    约束：原件仍被引用，应保留且指纹绑定物理身份和版本状态。
    边界：不调用待测的计划生成逻辑。
    """
    info = (namespace / version.blob_id.hex).lstat()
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


def _watch_enumeration(
    patch: pytest.MonkeyPatch, namespace: Path, failure: OSError | None, after_one: bool
) -> list[str]:
    """区分调用 iterdir 立即失败与消费首项后失败。

    约束：非目标目录原样委托，记录每次目标调用和真实产出的条目。
    边界：外层函数不能用 yield，否则立即异常会推迟到首次迭代。
    """
    original = Path.iterdir
    events: list[str] = []

    def interrupted(path: Path, error: OSError) -> Iterator[Path]:
        first = next(original(path))
        events.append(first.name)
        yield first
        raise error

    def observed(path: Path) -> Iterator[Path]:
        if path != namespace:
            return original(path)
        events.append("iterdir")
        if failure is None:
            return original(path)
        if after_one:
            return interrupted(path, failure)
        raise failure

    patch.setattr(Path, "iterdir", observed)
    return events


def _assert_problem(error: DomainError, trace_id: UUID, failure: OSError | None) -> None:
    """核对公开字段与内部原因，避免把带路径的底层异常发给调用方。

    约束：直接检查原生错误字典，只允许请求自己的唯一关联明细。
    边界：普通磁盘错误保留中间包装，依赖超时直接保留原始异常。
    """
    if failure is None:
        code, message, retryable = ErrorCode.DEADLINE_EXCEEDED, "目录操作截止时间已到", False
    elif isinstance(failure, TimeoutError):
        code, message, retryable = ErrorCode.DEADLINE_EXCEEDED, "目录依赖超时", False
    else:
        code, message, retryable = ErrorCode.DEPENDENCY_UNAVAILABLE, "目录操作未完成", True

    problem = error.to_problem()
    assert problem == {
        "code": code.value,
        "message": message,
        "retryable": retryable,
        "details": [{"type": "trace_id", "message": str(trace_id)}],
    }
    assert problem["retryable"] is retryable
    assert _MARKER not in problem["message"]
    assert all(_MARKER not in value for value in problem["details"][0].values())
    cause = error.__cause__
    if failure is None or isinstance(failure, TimeoutError):
        assert cause is failure
    else:
        assert isinstance(cause, DomainError)
        assert cause.code == ErrorCode.DEPENDENCY_UNAVAILABLE
        assert cause.message == "隔离目录核对失败" and cause.retryable is True
        assert cause.__cause__ is failure


@pytest.mark.unit
@pytest.mark.parametrize("scenario", ["normal", "timeout", "after_one", "os_error", "deadline"])
def test_recovery_enumeration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    """IO1：枚举失败必须拒绝整份计划，入口截止时不得开始枚举。

    约束：时钟固定，仅截止对照将请求期限设为当前时刻，其他请求仍有预算。
    边界：每次独立发布一份合成原件，不授权清理或自动重试。
    """
    h = harness(tmp_path)
    version = h.published()
    h.authority.allow(h.context, h.space, {"reconcile_tenant"})
    h.authority.calls.clear()
    context = h.context
    failure: OSError | None = None
    if scenario == "deadline":
        context = context.model_copy(update={"deadline_at": NOW})
    elif scenario == "os_error":
        failure = OSError(_MARKER)
    elif scenario in {"timeout", "after_one"}:
        failure = TimeoutError(_MARKER)
    assert (context.deadline_at <= NOW) == (scenario == "deadline")

    namespace = h.objects.root / context.tenant_id.hex
    expected = _expected_item(namespace, version)
    state = deepcopy(h.repository.state)
    objects = _snapshot(h.objects.root)
    with monkeypatch.context() as patch:
        events = _watch_enumeration(patch, namespace, failure, scenario == "after_one")
        if scenario == "normal":
            assert h.service.plan_recovery(context, h.space.id) == (expected,)
        else:
            with pytest.raises(DomainError) as caught:
                h.service.plan_recovery(context, h.space.id)

    assert h.repository.state == state
    assert _snapshot(h.objects.root) == objects
    if scenario == "deadline":
        assert events == [] and h.authority.calls == []
    else:
        expected_events = ["iterdir"]
        if scenario == "after_one":
            expected_events.append(version.blob_id.hex)
        assert events == expected_events
        assert h.authority.calls == ["reconcile_tenant"] * (2 if scenario == "normal" else 1)
    if scenario != "normal":
        _assert_problem(caught.value, context.trace_id, failure)
