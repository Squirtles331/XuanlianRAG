"""验证目录变更在精确授权失效时回滚。

约束：合成授权变化发生在本机实际文件操作或指定版本核验期间。
边界：核对完整目录事务，不把隔离对象遗留当作已登记版本。
"""

from copy import deepcopy
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import (
    Context,
    DocumentVersion,
    KnowledgeSpace,
    State,
)
from tests.wp037.support import harness


@pytest.mark.security
@pytest.mark.parametrize(
    "code", [ErrorCode.DATA_RESTRICTED, ErrorCode.DOC_CORRUPT, ErrorCode.AUTH_INVALID]
)
def test_scan_without_content_verdict_stays_quarantined(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: ErrorCode
) -> None:
    """B1/B01：缺少内容判定时不消耗扫描机会。

    约束：模拟策略端拒绝及隔离文件暂时缺失，保持原错误分类。
    边界：真实摘要不匹配由已有原件篡改测试单独验证。
    """
    h = harness(tmp_path)
    source = h.upload()
    before = deepcopy(h.repository.state)

    def refused(version: DocumentVersion, now: datetime) -> None:
        raise DomainError(code, "synthetic policy refusal")

    if code == ErrorCode.DOC_CORRUPT:
        path = h.objects.root / source.tenant_id.hex / source.blob_id.hex
        path.rename(path.with_suffix(".unavailable"))
    else:
        monkeypatch.setattr(h.objects, "scan_result", refused)
    with pytest.raises(DomainError) as error:
        h.service.scan(h.context, source.id)
    assert error.value.code == code
    assert h.repository.state == before


@pytest.mark.security
@pytest.mark.parametrize("content", [b"valid", b"PK invalid"])
@pytest.mark.parametrize(
    "code", [ErrorCode.ACL_DENIED, ErrorCode.DEPENDENCY_UNAVAILABLE, ErrorCode.DATA_RESTRICTED]
)
def test_scan_final_denial_rolls_back_both_outcomes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: bytes, code: ErrorCode
) -> None:
    """B1/B01：有权写入时才能提交扫描结论。

    约束：授权端也可能返回内容策略同名错误码，不能仅根据码值落终态。
    边界：恢复授权后只重扫一次，真实内容拒绝仍应留一条失败事件。
    """
    h = harness(tmp_path)
    version = h.upload(content)
    before = deepcopy(h.repository.state)
    require = h.authority.require
    calls = 0

    def deny_final(
        context: Context,
        space: KnowledgeSpace,
        action: str,
        version: DocumentVersion | None,
        now: datetime,
    ) -> None:
        nonlocal calls
        require(context, space, action, version, now)
        calls += 1
        if calls == 2:
            raise DomainError(code, "synthetic authority refusal")

    with monkeypatch.context() as patch:
        patch.setattr(h.authority, "require", deny_final)
        with pytest.raises(DomainError) as error:
            h.service.scan(h.context, version.id)
    assert error.value.code == code
    assert calls == 2
    assert h.repository.state == before
    if content == b"valid":
        assert h.service.scan(h.context, version.id).state == State.READY
        outcome = State.READY
    else:
        with pytest.raises(DomainError) as error:
            h.service.scan(h.context, version.id)
        assert error.value.code == ErrorCode.DOC_UNSUPPORTED
        outcome = State.FAILED
    saved = h.repository.state.versions[version.id]
    assert saved.state == outcome and saved.row_version == version.row_version + 1
    assert h.repository.state.events[:-1] == before.events
    assert h.repository.state.events[-1][2:4] == (version.id, outcome.value)


@pytest.mark.security
@pytest.mark.parametrize("action", ["share", "bind"])
@pytest.mark.parametrize("existing", [False, True])
def test_bind_rechecks_both_sides_after_get(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str, existing: bool
) -> None:
    """B2：原件读取期间撤回任一写许可都要阻断绑定。

    约束：保留源检索许可，覆盖创建及已存在链接的幂等返回。
    边界：失败不能遗留暂存的检索事件或改变既存关系。
    """
    h = harness(tmp_path)
    source = h.published()
    target = h.space.model_copy(update={"id": uuid4()})
    h.authority.allow(h.context, target)
    h.service.create_space(h.context, target)
    if existing:
        h.service.bind(h.context, source.id, target.id)
    before = deepcopy(h.repository.state)
    get = h.objects.get
    space = h.space if action == "share" else target
    grant = (h.context.tenant_id, h.context.actor_id, space.id, action)

    def withdrawing(version: DocumentVersion) -> bytes:
        data = get(version)
        h.authority.grants.remove(grant)
        return data

    with monkeypatch.context() as patch:
        patch.setattr(h.objects, "get", withdrawing)
        with pytest.raises(DomainError) as error:
            h.service.bind(h.context, source.id, target.id)
    assert error.value.code == ErrorCode.ACL_DENIED
    assert grant not in h.authority.grants
    assert h.repository.state == before
    h.authority.grants.add(grant)
    binding = h.service.bind(h.context, source.id, target.id)
    assert h.repository.state.bindings == {binding.id: binding}
    assert sum(event[3] == "bound" for event in h.repository.state.events) == 1


@pytest.mark.security
def test_upload_rechecks_exact_predecessor_after_put(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B3：落盘前后都必须持有最新版许可。

    约束：空间及第一版授权保留，只撤回作为更新依据的第二版。
    边界：孤立对象仍隔离，同键恢复与回放只登记一次。
    """
    h = harness(tmp_path)
    first = h.upload()
    previous = h.upload(document_id=first.document_id, expected_version=1)
    command = h.command(document_id=first.document_id, expected_version=2)
    before = deepcopy(h.repository.state)
    put = h.objects.put
    isolated: list[UUID] = []

    def withdrawing(tenant_id: UUID, content: bytes) -> UUID:
        blob = put(tenant_id, content)
        isolated.append(blob)
        h.authority.denied_versions.add(previous.id)
        return blob

    with monkeypatch.context() as patch:
        patch.setattr(h.objects, "put", withdrawing)
        with pytest.raises(DomainError) as error:
            h.service.upload(h.context, h.space.id, command, b"third")
    assert error.value.code == ErrorCode.ACL_DENIED
    assert h.repository.state == before
    assert len(isolated) == 1
    assert (h.objects.root / h.context.tenant_id.hex / isolated[0].hex).is_file()
    h.authority.denied_versions.remove(previous.id)
    third = h.service.upload(h.context, h.space.id, command, b"third")
    committed = deepcopy(h.repository.state)
    assert third.version == 3 and third.blob_id != isolated[0]
    assert committed.versions == before.versions | {third.id: third}
    assert len(committed.commands) == len(before.commands) + 1
    assert committed.events[:-1] == before.events
    assert committed.events[-1][2:4] == (third.id, "quarantined")
    assert h.service.upload(h.context, h.space.id, command, b"third") == third
    assert h.repository.state == committed


@pytest.mark.security
@pytest.mark.parametrize("delete", [False, True], ids=["revoke", "delete"])
@pytest.mark.parametrize("code", [ErrorCode.ACL_DENIED, ErrorCode.DEPENDENCY_UNAVAILABLE])
def test_document_management_requires_every_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, delete: bool, code: ErrorCode
) -> None:
    """B02：中间版缺许可或授权端故障时整文档操作原子失败。

    约束：通过最新版请求，恢复后全版失效，重放和原链接不能复活。
    边界：同空间无关文档不属于核权及失效范围。
    """
    h = harness(tmp_path)
    first = h.published()
    binding = h.service.bind(h.context, first.id, h.space.id)
    command = h.command(document_id=first.document_id, expected_version=1)
    middle = h.service.upload(h.context, h.space.id, command, b"middle")
    last = h.upload(document_id=first.document_id, expected_version=2)
    other = h.upload()
    h.authority.denied_versions.add(other.id)
    before = deepcopy(h.repository.state)
    action = "delete" if delete else "revoke"
    require = h.authority.require

    def reject_middle(
        context: Context,
        space: KnowledgeSpace,
        operation: str,
        version: DocumentVersion | None,
        now: datetime,
    ) -> None:
        require(context, space, operation, version, now)
        if operation == action and version == middle:
            raise DomainError(code, "synthetic management denial")

    with monkeypatch.context() as patch:
        patch.setattr(h.authority, "require", reject_middle)
        with pytest.raises(DomainError) as error:
            h.service.invalidate(h.context, last.id, delete=delete)
    assert error.value.code == code
    assert h.repository.state == before
    h.service.invalidate(h.context, last.id, delete=delete)
    committed = deepcopy(h.repository.state)
    assert set(committed.tombstones) == {(first.tenant_id, first.space_id, first.document_id)}
    assert committed.versions[other.id] == other
    affected = (first, middle, last)
    for item in affected:
        saved = committed.versions[item.id]
        assert saved.state == (State.DELETED if delete else State.REVOKED)
        assert saved.row_version == item.row_version + 1
    events = committed.events[len(before.events) :]
    assert len(events) == 3
    assert {(e[2], e[3]) for e in events} == {(item.id, action) for item in affected}
    with pytest.raises(DomainError) as error:
        h.service.read_binding(h.context, binding.id)
    assert error.value.code == ErrorCode.REVOKED
    with pytest.raises(DomainError) as error:
        h.service.upload(h.context, h.space.id, command, b"middle")
    assert error.value.code == ErrorCode.REVOKED
    assert h.repository.state == committed
