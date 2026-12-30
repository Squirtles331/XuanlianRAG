"""S2 目录与文档快照分页、项目范围及并发写冲突。

约束：真实线程和逐页权限变化均通过既有服务端口。
边界：本地仓储不是 PG；新增游标没有变成公共 DTO。
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import DocumentVersion
from tests.wp037.support import harness


@pytest.mark.contract
def test_s2_document_pages_complete_and_query_bound(tmp_path: Path) -> None:
    """S2：单文档历史跨多页无遗漏且不可换查询。

    约束：每页明确核验同一快照，不能把游标用于其他文档。
    边界：版本排序按内部稳定 ID，未承诺公共排序协议。
    """
    h = harness(tmp_path)
    first = h.upload()
    expected = [first.id]
    for n in range(1, 5):
        expected.append(h.upload(document_id=first.document_id, expected_version=n).id)
    h.upload()
    page = h.service.page_versions(h.context, h.space.id, document_id=first.document_id, limit=2)
    seen = [v.id for v in page.items]
    original_cursor = page.next_cursor
    assert original_cursor is not None
    while page.next_cursor is not None:
        page = h.service.page_versions(
            h.context, h.space.id, document_id=first.document_id, cursor=page.next_cursor, limit=2
        )
        seen.extend(v.id for v in page.items)
    assert set(seen) == set(expected) and len(seen) == len(expected)
    with pytest.raises(DomainError) as error:
        h.service.page_versions(h.context, h.space.id, document_id=uuid4(), cursor=original_cursor)
    assert error.value.code == ErrorCode.ACL_DENIED


@pytest.mark.security
@pytest.mark.parametrize("field", ["tenant_id", "actor_id", "project_id", "scope_id", "after"])
def test_s2_cursor_scope_and_boundary_rejected(tmp_path: Path, field: str) -> None:
    """S2：跨主体/项目/空间游标以及伪造边界拒绝。

    约束：游标不授予权限；篡改边界也不能越过快照。
    边界：该检查不声称游标带外部签名。
    """
    h = harness(tmp_path)
    h.upload()
    h.upload()
    page = h.service.page_versions(h.context, h.space.id, limit=1)
    assert page.next_cursor is not None
    original = page.next_cursor
    cursor = replace(
        original,
        tenant_id=uuid4() if field == "tenant_id" else original.tenant_id,
        actor_id=uuid4() if field == "actor_id" else original.actor_id,
        project_id=uuid4() if field == "project_id" else original.project_id,
        scope_id=uuid4() if field == "scope_id" else original.scope_id,
        after=uuid4() if field == "after" else original.after,
    )
    with pytest.raises(DomainError) as error:
        h.service.page_versions(h.context, h.space.id, cursor=cursor)
    assert error.value.code == (
        ErrorCode.VERSION_CONFLICT if field == "after" else ErrorCode.ACL_DENIED
    )


@pytest.mark.security
@pytest.mark.parametrize("change", ["new_version", "scan", "revoke", "permission"])
def test_s2_next_page_rechecks_version_and_acl(tmp_path: Path, change: str) -> None:
    """S2：翻页间状态/版本/权限变化使旧快照失效。

    约束：旧游标不能漏检最新撤权或悄悄混合快照。
    边界：权威权限为合成端口，真实并发栅栏另待 PG 测试。
    """
    h = harness(tmp_path)
    version = h.upload()
    h.upload()
    cursor = h.service.page_versions(h.context, h.space.id, limit=1).next_cursor
    assert cursor is not None
    if change == "new_version":
        h.upload(document_id=version.document_id, expected_version=1)
    elif change == "scan":
        h.service.scan(h.context, version.id)
    elif change == "revoke":
        h.service.invalidate(h.context, version.id)
    else:
        h.authority.denied_versions.add(version.id)
    with pytest.raises(DomainError) as error:
        h.service.page_versions(h.context, h.space.id, cursor=cursor)
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    if change in {"revoke", "permission"}:
        assert version.id not in {
            v.id for v in h.service.page_versions(h.context, h.space.id).items
        }


@pytest.mark.contract
def test_s2_directory_projects_and_space_change(tmp_path: Path) -> None:
    """S2：目录列表不跨项目，新增空间使原分页重新开始。

    约束：只有同分区且逐个获准的空间可见。
    边界：目录读取不授予跨项目绑定许可。
    """
    h = harness(tmp_path)
    for _ in range(3):
        space = h.space.model_copy(update={"id": uuid4()})
        h.authority.allow(h.context, space)
        h.service.create_space(h.context, space)
    other = h.space.model_copy(update={"id": uuid4(), "project_id": uuid4()})
    context = h.context.model_copy(update={"project_id": other.project_id})
    h.authority.allow(context, other)
    h.service.create_space(context, other)
    page = h.service.page_spaces(h.context, h.space.id, limit=2)
    assert page.next_cursor is not None
    second = h.service.page_spaces(h.context, h.space.id, cursor=page.next_cursor)
    ids = {s.id for s in (*page.items, *second.items)}
    assert len(ids) == 4 and other.id not in ids
    with pytest.raises(DomainError) as error:
        h.service.page_spaces(context, other.id, cursor=page.next_cursor)
    assert error.value.code == ErrorCode.ACL_DENIED
    added = h.space.model_copy(update={"id": uuid4()})
    h.authority.allow(h.context, added)
    h.service.create_space(h.context, added)
    with pytest.raises(DomainError) as error:
        h.service.page_spaces(h.context, h.space.id, cursor=page.next_cursor)
    assert error.value.code == ErrorCode.VERSION_CONFLICT


@pytest.mark.unit
def test_s2_parallel_new_versions_and_publication_cas(tmp_path: Path) -> None:
    """S2：并发分配与发布只有一个成功，冲突不多写事件。

    约束：真实线程竞争同一测试事务锁。
    边界：此处只验证仓储契约，不替代多进程 PG 锁。
    """
    h = harness(tmp_path)
    doc = uuid4()
    commands = [h.command(document_id=doc) for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(h.service.upload, h.context, h.space.id, cmd, b"fixture")
            for cmd in commands
        ]
    successes: list[DocumentVersion] = []
    failures = []
    for future in futures:
        try:
            successes.append(future.result(timeout=3))
        except DomainError as error:
            failures.append(error.code)
    assert len(successes) == 1 and failures == [ErrorCode.VERSION_CONFLICT]
    ready = h.service.scan(h.context, successes[0].id)
    h.index.build(ready, b"fixture")
    with ThreadPoolExecutor(max_workers=2) as pool:
        publishes = [
            pool.submit(h.service.publish, h.context, ready.id, ready.row_version) for _ in range(2)
        ]
    results = []
    for future in publishes:
        try:
            future.result(timeout=3)
            results.append("success")
        except DomainError as error:
            results.append(error.code.value)
    assert sorted(results) == sorted(["success", ErrorCode.VERSION_CONFLICT.value])
    assert sum(event[3] == "published" for event in h.repository.state.events) == 1
