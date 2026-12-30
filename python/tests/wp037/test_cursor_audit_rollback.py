"""验证审计事务的提交边界与分页快照一致。

约束：只在真实事件追加后注入一次故障，同一上传命令用于重试与回放。
边界：合成授权和内存事务仅覆盖本机领域行为，隔离文件不随元数据回滚。
"""

from copy import deepcopy
from pathlib import Path
from uuid import UUID

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import (
    CatalogState,
    Context,
    DocumentVersion,
    Upload,
)
from industrial_ai.knowledge.catalog.domain.pagination import CatalogCursor, CatalogPage
from tests.wp037.support import Harness, harness


def _fail_audit(h: Harness, command: Upload, monkeypatch: pytest.MonkeyPatch) -> None:
    """确认上传进入审计追加阶段后才失败，排除前置校验失败造成的假通过。

    约束：保留原有事件写入和错误转换，校验异常链指向本次故障。
    边界：只替换当前服务实例的方法，退出作用域即恢复。
    """
    append = h.service._event
    fault = OSError("synthetic audit failure")

    def fail_after_append(
        state: CatalogState, context: Context, version_id: UUID, operation: str
    ) -> None:
        append(state, context, version_id, operation)
        assert state.events[-1][1:] == (
            context.tenant_id,
            version_id,
            "quarantined",
            context.trace_id,
        )
        key = (context.tenant_id, context.actor_id, h.space.id, command.idempotency_key)
        assert state.commands[key][1] == version_id
        assert state.versions[version_id].version == command.expected_version + 1
        raise fault

    with monkeypatch.context() as patch:
        patch.setattr(h.service, "_event", fail_after_append)
        with pytest.raises(DomainError) as failed:
            h.service.upload(h.context, h.space.id, command, b"fourth")
    assert failed.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert failed.value.__cause__ is fault


@pytest.mark.contract
@pytest.mark.parametrize("scope", ["space", "document"])
def test_cursor_survives_audit_rollback_until_retry_commits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str
) -> None:
    """区分审计失败、重试提交和幂等回放对旧游标的影响。

    约束：固定查询和页长，比较完整对照页及其后继游标，避免依赖随机 ID 顺序。
    边界：同空间另有一篇文档，单文档查询只应看到目标文档的版本。
    """
    h = harness(tmp_path)
    first = h.upload()
    for number in (1, 2):
        h.upload(document_id=first.document_id, expected_version=number)
    other = h.upload()
    document_id = first.document_id if scope == "document" else None

    def page(cursor: CatalogCursor | None = None) -> CatalogPage[DocumentVersion]:
        return h.service.page_versions(
            h.context, h.space.id, document_id=document_id, cursor=cursor, limit=1
        )

    cursor = page().next_cursor
    assert cursor is not None
    reference = page(cursor)
    assert len(reference.items) == 1 and reference.items[0].id != cursor.after
    assert reference.next_cursor is not None
    before = deepcopy(h.repository.state)
    command = h.command(document_id=first.document_id, expected_version=3)
    key = (h.context.tenant_id, h.context.actor_id, h.space.id, command.idempotency_key)
    _fail_audit(h, command, monkeypatch)
    assert h.repository.state == before
    assert page(cursor) == reference

    version = h.service.upload(h.context, h.space.id, command, b"fourth")
    committed = deepcopy(h.repository.state)
    assert (version.document_id, version.version) == (first.document_id, 4)
    assert version.id not in before.versions and key not in before.commands
    assert committed.versions == before.versions | {version.id: version}
    assert committed.commands == before.commands | {key: committed.commands[key]}
    assert committed.commands[key][1] == version.id
    assert committed.events[:-1] == before.events
    assert committed.events[-1][1:] == (
        h.context.tenant_id,
        version.id,
        "quarantined",
        h.context.trace_id,
    )
    with pytest.raises(DomainError) as stale:
        page(cursor)
    assert stale.value.code == ErrorCode.VERSION_CONFLICT
    new_page = page()
    assert new_page.next_cursor is not None
    assert new_page.next_cursor.snapshot != cursor.snapshot
    assert h.service.upload(h.context, h.space.id, command, b"fourth") == version
    assert h.repository.state == committed
    assert page() == new_page
    fresh = h.service.page_versions(h.context, h.space.id, document_id=document_id)
    expected = set(committed.versions)
    if scope == "document":
        expected.remove(other.id)
    assert {item.id for item in fresh.items} == expected
    assert len(fresh.items) == len(expected)
