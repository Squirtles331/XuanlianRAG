"""在真实目录请求内验证共享原件读取故障的失败安全性。

约束：仅在合成授权后向指定原件的第 N 次 read 注入，业务方法均真实执行。
边界：只覆盖本地事务和文件，存储超时的优先级单独记录，留待裁定。
"""

import hashlib
import os
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from functools import partial
from pathlib import Path
from types import FrameType
from typing import Any
from uuid import UUID, uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain import isolation, service
from industrial_ai.knowledge.catalog.domain.models import Binding, Context, DocumentVersion, State
from industrial_ai.knowledge.catalog.domain.precheck import BINARY_TYPES
from tests.wp037.binary_support import binary_harness, envelope
from tests.wp037.support import Harness, LocalIndexInventory, harness

_TEXT = b"synthetic shared read fixture"
_SCANS = {"S1", "S2", "S3"}
_RETRIEVALS = {"R", "B", "E", "L"}
# 故障前的授权顺序、显式新请求的后置复核、恢复后新增的事件。
_PATHS = {
    "S1": (["scan"], ["scan"], ["READY"]),
    "S2": (["scan"], ["scan"], ["READY"]),
    "S3": (["scan"], [], []),
    "P": (["publish"], ["publish"], ["published"]),
    "D": (["read"], ["read"], ["read"]),
    "R": (["retrieve"], ["retrieve"], ["retrieve"]),
    "B": (["share", "bind", "retrieve"], ["retrieve", "share", "bind"], ["retrieve", "bound"]),
    "E": (["share", "bind", "retrieve"], ["retrieve", "share", "bind"], ["retrieve"]),
    "L": (["read", "retrieve"], ["retrieve", "read"], ["retrieve"]),
}


def _prepare(
    h: Harness, case: str
) -> tuple[DocumentVersion, Callable[[Context], object], UUID | None]:
    """准备可真正到达读取点的服务调用。

    约束：建链和发布使用真实目录流程，绑定使用当前版本和另一显式授权的空间。
    边界：二进制仅允许本地元信息预检，不伪造扫描回执。
    """
    api, ctx = h.service, h.context
    if case in _SCANS:
        if case == "S3":
            v = h.upload(envelope("pdf"), filename="sample.pdf", media_type=BINARY_TYPES[".pdf"])
        else:
            v = h.upload(_TEXT)
        assert v.state is State.QUARANTINED
        return v, partial(api.scan, version_id=v.id), None

    if case in {"D", "P"}:
        v = api.scan(ctx, h.upload(_TEXT).id)
        assert v.state is State.READY
        if case == "P":
            h.index.build(v, _TEXT)
            publish = partial(api.publish, version_id=v.id, expected_row_version=v.row_version)
            return v, publish, None
        return v, partial(api.read, version_id=v.id, retrieval=False), None

    v = h.published(_TEXT)
    assert v.state is State.PUBLISHED and v.generation_id == h.index.refs[v.id].id
    if case == "R":
        return v, partial(api.read, version_id=v.id, retrieval=True), None
    target = h.space.model_copy(update={"id": uuid4()})
    h.authority.allow(ctx, target)
    api.create_space(ctx, target)
    bind = partial(api.bind, version_id=v.id, target_space_id=target.id)
    if case == "B":
        return v, bind, target.id
    existing = bind(ctx)
    if case == "E":
        return v, bind, target.id
    assert case == "L"
    return v, partial(api.read_binding, binding_id=existing.id), target.id


def _snapshot(root: Path) -> dict[Path, tuple[int, int, int, int, int, int, bytes]]:
    """记录文件身份、元数据与内容摘要。

    约束：包括隔离原件、父目录和索引清单，观察窗口外采样。
    边界：读取本身可能改变访问时间，故不比较该字段。
    """
    result = {}
    for path in root.rglob("*"):
        stat = path.lstat()
        digest = hashlib.sha256(path.read_bytes()).digest() if path.is_file() else b""
        result[path.relative_to(root)] = (
            stat.st_dev,
            stat.st_ino,
            stat.st_mode,
            stat.st_nlink,
            stat.st_size,
            stat.st_mtime_ns,
            digest,
        )
    return result


@contextmanager
def _observe(
    target: Path, calls: list[str], case: str, fault: OSError | None
) -> Iterator[list[str]]:
    """只拦截目标只读句柄的读取，按序记录授权后的实际执行点。

    约束：按设备及文件身份匹配，真实打开、身份检查及非故障读取全部保留。
    边界：当前线程仅观察关键函数入口，退出时恢复此前的观察器和文件操作。
    """
    stages: list[str] = []
    watched = {
        isolation.scan_text.__code__: "text",
        isolation.precheck_binary.__code__: "binary",
        service.validate_result.__code__: "receipt",
        LocalIndexInventory.verified_generation.__code__: "index",
        service.CatalogService._event.__code__: "event",
    }
    previous = sys.getprofile()
    identity, fdopen = target.stat(), os.fdopen
    nth = 2 if case == "S2" else 1

    def observe(frame: FrameType, event: str, arg: object) -> None:
        if event == "call" and frame.f_code in watched:
            stages.append(watched[frame.f_code])
        if previous is not None:
            previous(frame, event, arg)

    def open_stream(fd: int, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        stream = fdopen(fd, mode, *args, **kwargs)
        if mode != "rb" or not os.path.samestat(identity, os.fstat(fd)):
            return stream
        read = stream.read

        def read_target(size: int = -1) -> bytes:
            assert calls == _PATHS[case][0]
            stages.append("read")
            if fault is not None and stages.count("read") == nth:
                stages.append("fault")
                raise fault
            return read(size)

        patch.setattr(stream, "read", read_target)
        return stream

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(os, "fdopen", open_stream)
        sys.setprofile(observe)
        try:
            yield stages
        finally:
            sys.setprofile(previous)


def _check_problem(error: DomainError, trace: UUID, fault: OSError) -> None:
    """核对原生错误、对外四字段和原始因果类型。

    约束：消息使用封闭集合，明细只允许当前请求关联，禁止路径、正文或内部标记。
    边界：允许超时由依赖包装或事务直接识别，实际分类和重试位另行取证。
    """
    assert error.code in {ErrorCode.DEPENDENCY_UNAVAILABLE, ErrorCode.DEADLINE_EXCEEDED}
    assert isinstance(error.retryable, bool)
    if not isinstance(fault, TimeoutError):
        assert error.code is ErrorCode.DEPENDENCY_UNAVAILABLE and error.retryable is True
    cause = error.__cause__
    if isinstance(cause, DomainError):
        assert error.message == "目录操作未完成"
        assert cause.message == "隔离对象读取失败"
        cause = cause.__cause__
    else:
        assert error.message in {"目录依赖超时", "目录依赖不可用"}
    assert cause is fault and not isinstance(cause, isolation.ContentRejected)
    details = [{"type": "trace_id", "message": str(trace)}]
    assert [detail.model_dump() for detail in error.details] == details
    public = error.to_problem()
    assert public == {
        "code": error.code.value,
        "message": error.message,
        "retryable": error.retryable,
        "details": details,
    }
    assert public["retryable"] is error.retryable


def _restored_stages(case: str) -> list[str]:
    """列出恢复请求应经过的检查及事件。

    约束：扫描回执在二读前后均须核验，检索必须确认代次。
    边界：二进制预检后仍无可信扫描回执，禁止二读或提升状态。
    """
    if case == "S3":
        return ["read", "binary", "receipt"]
    if case in _SCANS:
        return ["read", "text", "receipt", "read", "receipt", "event"]
    if case == "P":
        return ["read", "index", "index", "event"]
    if case == "D":
        return ["read", "event"]
    stages = ["index", "read", "index", "event"]
    if case == "B":
        stages.append("event")
    return stages


@pytest.mark.unit
@pytest.mark.parametrize("fault_type", [TimeoutError, OSError], ids=["TimeoutError", "OSError"])
@pytest.mark.parametrize("case", list(_PATHS))
def test_shared_read_failure(
    tmp_path: Path, request: pytest.FixtureRequest, case: str, fault_type: type[OSError]
) -> None:
    """共享原件读取失败必须中止当前请求，解除故障后由新请求重新授权。

    约束：每例只注入一次，严格核对读取、索引、回执和事件的先后关系及完整快照。
    边界：JUnit 仅记录分类与步骤，不写入原始异常、请求标识或文件信息。
    """
    h = binary_harness(tmp_path) if case == "S3" else harness(tmp_path)
    version, invoke, target_space = _prepare(h, case)
    target = h.objects.root / version.tenant_id.hex / version.blob_id.hex
    before = deepcopy(h.repository.state)
    disk = _snapshot(tmp_path)
    refs = deepcopy(h.index.refs)
    first, last, events = _PATHS[case]
    failed = h.context.model_copy(update={"trace_id": uuid4()})
    fault = fault_type(r"X:\synthetic-io3\private-object")
    calls = h.authority.calls
    calls.clear()
    with _observe(target, calls, case, fault) as steps, pytest.raises(DomainError) as caught:
        invoke(failed)
    prefix = ["index"] if case in _RETRIEVALS else []
    if case == "S2":
        prefix = ["read", "text", "receipt"]
    assert steps == [*prefix, "read", "fault"]
    assert calls == first
    assert h.repository.state == before
    assert _snapshot(tmp_path) == disk and h.index.refs == refs
    error = caught.value
    _check_problem(error, failed.trace_id, fault)
    props = request.node.user_properties
    props.extend(
        [
            ("code", error.code.value),
            ("retryable", str(error.retryable).lower()),
            ("cause", type(fault).__name__),
            ("wrapped", str(isinstance(error.__cause__, DomainError)).lower()),
            ("authorized", ",".join(calls)),
            ("failed_steps", ",".join(steps)),
        ]
    )

    fresh = h.context.model_copy(update={"trace_id": uuid4()})
    assert fresh.trace_id not in {failed.trace_id, h.context.trace_id}
    calls.clear()
    result: object = None
    with _observe(target, calls, case, None) as restored:
        if case == "S3":
            with pytest.raises(DomainError) as pending:
                invoke(fresh)
            assert pending.value.code is ErrorCode.SCAN_REQUIRED
            assert pending.value.to_problem()["details"] == [
                {"type": "trace_id", "message": str(fresh.trace_id)}
            ]
            assert h.repository.state == before
        else:
            result = invoke(fresh)
    assert restored == _restored_stages(case)
    assert calls == first + last
    assert _snapshot(tmp_path) == disk and h.index.refs == refs
    state = h.repository.state
    count = len(before.events)
    assert state.events[:count] == before.events
    assert [event[1:] for event in state.events[count:]] == [
        (fresh.tenant_id, version.id, action, fresh.trace_id) for action in events
    ]
    if case in {"S1", "S2", "P"}:
        assert isinstance(result, DocumentVersion) and result == state.versions[version.id]
        assert result.row_version == version.row_version + 1
        assert result.scanner_revision and result.failure_code is None
        if case == "P":
            assert result.state is State.PUBLISHED and result.generation_id == refs[version.id].id
        else:
            assert result.state is State.READY
    elif case in {"B", "E"}:
        assert isinstance(result, Binding) and state.bindings == {result.id: result}
        assert result.target_space_id == target_space and result.version_id == version.id
        if case == "B":
            assert not before.bindings and result.trace_id == fresh.trace_id
        else:
            assert state.bindings == before.bindings
    elif case in {"D", "R", "L"}:
        assert result == _TEXT and state.bindings == before.bindings
        if case == "L":
            (link,) = state.bindings.values()
            assert link.target_space_id == target_space and link.version_id == version.id
    props.extend(
        [
            ("fresh_steps", ",".join(restored)),
            ("fresh_authorized", ",".join(calls)),
            ("fresh_events", ",".join(events)),
            ("fresh_result", "SCAN_REQUIRED" if case == "S3" else "success"),
        ]
    )
