"""验证代次、授权耗时和依赖错误在操作结束时的语义。

约束：真实读写本机合成原件和索引清单，时间推进由测试显式控制。
边界：不模拟跨进程原子提交，也不访问真实索引或身份服务。
"""

from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.knowledge.catalog.domain.models import (
    Context,
    DocumentVersion,
    GenerationRef,
    KnowledgeSpace,
)
from tests.wp037.support import NOW, harness


@pytest.mark.security
@pytest.mark.parametrize("operation", ["retrieve", "bind", "read_binding"])
@pytest.mark.parametrize("change", ["switch", "missing", "outage"])
def test_generation_rechecked_after_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str, change: str
) -> None:
    """H01：读出字节时切换、撤去代次或发生故障均应回滚。

    约束：新代次复用原版本与内容摘要，不能只比较正文。
    边界：读原链接和新建链接与直接检索执行同样的末次约束。
    """
    h = harness(tmp_path)
    source = h.published()
    target = h.space.model_copy(update={"id": uuid4()})
    h.authority.allow(h.context, target)
    h.service.create_space(h.context, target)
    binding = h.service.bind(h.context, source.id, h.space.id)
    before = deepcopy(h.repository.state)
    get = h.objects.get

    def outage(version: DocumentVersion) -> GenerationRef:
        raise OSError("synthetic index unavailable")

    def changing(version: DocumentVersion) -> bytes:
        data = get(version)
        if change == "switch":
            assert h.index.build(version, data).id != source.generation_id
        elif change == "missing":
            del h.index.refs[version.id]
        else:
            monkeypatch.setattr(h.index, "verified_generation", outage)
        return data

    monkeypatch.setattr(h.objects, "get", changing)
    with pytest.raises(DomainError) as error:
        if operation == "retrieve":
            h.service.read(h.context, source.id, retrieval=True)
        elif operation == "bind":
            h.service.bind(h.context, source.id, target.id)
        else:
            h.service.read_binding(h.context, binding.id)
    assert error.value.code == (
        ErrorCode.DEPENDENCY_UNAVAILABLE if change == "outage" else ErrorCode.INDEX_NOT_READY
    )
    assert h.repository.state == before


@pytest.mark.security
@pytest.mark.parametrize("change", ["id", "verification_ref"])
def test_publish_rechecks_generation_after_authorization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """H01：发布等待授权时核验记录或代次变化，保持 READY。

    约束：两次索引读取本身均通过版本、摘要和计数校验。
    边界：检查本地观察时点，不对 M15 端提供锁定承诺。
    """
    h = harness(tmp_path)
    ready = h.service.scan(h.context, h.upload().id)
    ref = h.index.build(ready, b"synthetic evidence")
    before = deepcopy(h.repository.state)
    require = h.authority.require

    def switching(
        context: Context,
        space: KnowledgeSpace,
        action: str,
        version: DocumentVersion | None,
        now: datetime,
    ) -> None:
        require(context, space, action, version, now)
        if h.authority.calls[-2:] == ["publish", "publish"]:
            h.index.refs[ready.id] = ref.model_copy(
                update={change: uuid4() if change == "id" else "replacement-check"}
            )

    monkeypatch.setattr(h.authority, "require", switching)
    with pytest.raises(DomainError) as error:
        h.service.publish(h.context, ready.id, ready.row_version)
    assert error.value.code == ErrorCode.INDEX_NOT_READY
    assert h.index.refs[ready.id] != ref
    assert h.repository.state == before


@pytest.mark.security
@pytest.mark.parametrize("seconds", [1, 2], ids=["exact", "past"])
@pytest.mark.parametrize(
    "field,code",
    [
        ("version", ErrorCode.REVOKED),
        ("deadline", ErrorCode.DEADLINE_EXCEEDED),
        ("space", ErrorCode.REVOKED),
        ("command", ErrorCode.DOC_LIMIT),
        ("previous", ErrorCode.REVOKED),
    ],
)
def test_authorization_elapsed_time_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seconds: int, field: str, code: ErrorCode
) -> None:
    """H02：授权等待跨过有效期或恰好到期时不能写入。

    约束：只消耗一至两秒，扫描回执仍在三十秒有效期内。
    边界：只推进合成服务时钟，空间场景使用独立的短期目标。
    """
    h = harness(tmp_path)
    expires = NOW + timedelta(seconds=1)
    context = h.context
    if field == "deadline":
        context = context.model_copy(update={"deadline_at": expires})
    source = h.upload(retention_until=expires) if field in {"version", "previous"} else h.upload()
    target = h.space.model_copy(update={"id": uuid4(), "retention_until": expires})
    if field == "space":
        source = h.published()
        h.authority.allow(context, target)
        h.service.create_space(context, target)
    before = deepcopy(h.repository.state)
    require = h.authority.require
    watched = {"command": "upload", "previous": "upload", "space": "bind"}.get(field, "scan")
    calls = 0

    def delayed(
        context: Context,
        space: KnowledgeSpace,
        action: str,
        version: DocumentVersion | None,
        now: datetime,
    ) -> None:
        nonlocal calls
        require(context, space, action, version, now)
        if action == watched:
            calls += 1
            if calls == (3 if field == "previous" else 2):
                h.service._clock = lambda: NOW + timedelta(seconds=seconds)

    monkeypatch.setattr(h.authority, "require", delayed)
    with pytest.raises(DomainError) as error:
        if field == "command":
            h.upload(retention_until=expires)
        elif field == "previous":
            h.upload(document_id=source.document_id, expected_version=1)
        elif field == "space":
            h.service.bind(context, source.id, target.id)
        else:
            h.service.scan(context, source.id)
    assert error.value.code == code
    assert h.service._clock() >= expires
    assert h.repository.state == before


@pytest.mark.contract
@pytest.mark.parametrize("port", ["authorization", "index", "object"])
@pytest.mark.parametrize(
    "code,retryable",
    [
        (ErrorCode.DEPENDENCY_UNAVAILABLE, False),
        (ErrorCode.STALE_FENCE, True),
    ],
)
def test_explicit_retryability_and_local_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, port: str, code: ErrorCode, retryable: bool
) -> None:
    """M01：包装依赖异常时保留显式重试标志并重新关联本次请求。

    约束：上游私有文案和其他请求的 trace 均不能透传给调用方。
    边界：只检查错误传播，服务不能自行重试。
    """
    h = harness(tmp_path)
    source = h.published()
    before = deepcopy(h.repository.state)
    calls = 0
    foreign = ErrorDetail(type="trace_id", message=str(uuid4()))

    def fail(*args: object) -> None:
        nonlocal calls
        calls += 1
        raise DomainError(code, "synthetic private detail", [foreign], retryable=retryable)

    if port == "authorization":
        monkeypatch.setattr(h.authority, "require", fail)
    elif port == "index":
        monkeypatch.setattr(h.index, "verified_generation", fail)
    else:
        monkeypatch.setattr(h.objects, "get", fail)
    with pytest.raises(DomainError) as error:
        h.service.read(h.context, source.id, retrieval=True)
    assert error.value.code == code and error.value.retryable is retryable
    assert error.value.details == [ErrorDetail(type="trace_id", message=str(h.context.trace_id))]
    assert "synthetic private detail" not in error.value.message
    assert calls == 1
    assert h.repository.state == before
