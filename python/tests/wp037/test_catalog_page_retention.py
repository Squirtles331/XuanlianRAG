"""验证目录最后一次授权等待结束时的整页有效性。

约束：保留合成授权和隔离上传，只控制排序与本地时钟。
边界：不推断远端权限快照与目录事务具有原子性。
"""

from collections.abc import Callable
from copy import deepcopy
from datetime import datetime, timedelta
from itertools import count
from pathlib import Path
from uuid import UUID

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain import service
from industrial_ai.knowledge.catalog.domain.models import Context, DocumentVersion, KnowledgeSpace
from industrial_ai.knowledge.catalog.domain.pagination import CatalogPage
from tests.wp037.support import NOW, Harness, harness

EXPIRES = NOW + timedelta(seconds=1)
ENTRIES = ("list_versions", "page_versions", "page_spaces")
type Item = DocumentVersion | KnowledgeSpace
type Result = (
    tuple[DocumentVersion, ...] | CatalogPage[DocumentVersion] | CatalogPage[KnowledgeSpace]
)


def _records(
    h: Harness, monkeypatch: pytest.MonkeyPatch, entry: str, short_index: int = 0
) -> tuple[Item, ...]:
    """按稳定顺序构造带一个短期限的目录。

    约束：显式空间编号排在随机生成的 UUID4 之前。
    边界：版本通过实际上传产生，递增编号也允许事件消耗编号。
    """
    expiries = [h.space.retention_until] * 3
    expiries[short_index] = EXPIRES
    if entry != "page_spaces":
        ids = count(1)
        monkeypatch.setattr(service, "uuid4", lambda: UUID(int=next(ids)))
        return tuple(h.upload(retention_until=expiry) for expiry in expiries)

    spaces = []
    for i, expiry in enumerate(expiries, 1):
        space = h.space.model_copy(update={"id": UUID(int=i), "retention_until": expiry})
        h.authority.allow(h.context, space)
        spaces.append(h.service.create_space(h.context, space))
    return (*spaces, h.space)


def _delay(h: Harness, monkeypatch: pytest.MonkeyPatch, target: UUID, seconds: int) -> list[UUID]:
    """仅在目标项第二次获准时模拟授权等待。

    约束：真实执行合成许可检查，记录初筛和逐项复核的顺序。
    边界：父空间或锚点的检查不会触发目标项延迟。
    """
    require = h.authority.require
    calls: list[UUID] = []

    def delayed(
        context: Context,
        space: KnowledgeSpace,
        action: str,
        version: DocumentVersion | None,
        now: datetime,
    ) -> None:
        require(context, space, action, version, now)
        assert action == "list"
        resource = version.id if version else space.id
        calls.append(resource)
        if resource == target and calls.count(target) == 2:
            h.service._clock = lambda: NOW + timedelta(seconds=seconds)

    monkeypatch.setattr(h.authority, "require", delayed)
    return calls


def _read(h: Harness, entry: str, scope: UUID, limit: int = 2) -> Result:
    if entry == "list_versions":
        return h.service.list_versions(h.context, scope, limit=limit)
    if entry == "page_versions":
        return h.service.page_versions(h.context, scope, limit=limit)
    assert entry == "page_spaces"
    return h.service.page_spaces(h.context, scope, limit=limit)


def _assert_rejected(h: Harness, read: Callable[[], Result], code: ErrorCode) -> None:
    """整次拒绝且仅保留请求自身的错误关联。

    约束：精确比对公开错误体，禁止夹带结果、续页游标或资源标识。
    边界：比较测试仓储全量快照，不检查外部系统。
    """
    before = deepcopy(h.repository.state)
    try:
        result = read()
    except DomainError as exc:
        message = (
            "目录操作截止时间已到" if code == ErrorCode.DEADLINE_EXCEEDED else "资料保留期限已结束"
        )
        assert exc.to_problem() == {
            "code": code.value,
            "message": message,
            "retryable": False,
            "details": [{"type": "trace_id", "message": str(h.context.trace_id)}],
        }
    else:
        items = result if isinstance(result, tuple) else result.items
        cursor = isinstance(result, CatalogPage) and result.next_cursor is not None
        pytest.fail(
            f"expected {code.value}, returned IDs={[x.id.int for x in items]}, "
            f"expired IDs={[x.id.int for x in items if x.retention_until <= h.service._clock()]}, "
            f"next_cursor={cursor}"
        )
    assert h.repository.state == before


@pytest.mark.security
@pytest.mark.parametrize("seconds", [1, 2], ids=["exact", "past"])
@pytest.mark.parametrize("entry", [*ENTRIES, "outside_anchor"])
def test_last_authorization_delay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str, seconds: int
) -> None:
    """末项仍有效时，先前通过的条目或页外锚点到期须整页拒绝。

    约束：请求尚有充足时间，两个返回项都必须执行第二次许可检查。
    边界：第三条留在后页，不能泄漏已经构造的续页游标。
    """
    h = harness(tmp_path)
    outside = entry == "outside_anchor"
    if outside:
        entry = "page_spaces"
    records = _records(h, monkeypatch, entry, 2 if outside else 0)
    scope = records[2].id if entry == "page_spaces" else h.space.id
    calls = _delay(h, monkeypatch, records[1].id, seconds)
    _assert_rejected(h, lambda: _read(h, entry, scope), ErrorCode.REVOKED)
    assert calls == [scope, *(x.id for x in records), scope, records[0].id, records[1].id]


@pytest.mark.security
@pytest.mark.parametrize("entry", ENTRIES)
def test_middle_item_expires(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str) -> None:
    """复核必须覆盖页中间的记录。

    约束：首尾和父空间都未到期，第三项获准时仅第二项过期。
    边界：空间列表使用独立的长期锚点，不复用末项。
    """
    h = harness(tmp_path)
    records = _records(h, monkeypatch, entry, 1)
    calls = _delay(h, monkeypatch, records[2].id, 1)
    _assert_rejected(h, lambda: _read(h, entry, h.space.id, limit=3), ErrorCode.REVOKED)
    assert calls[-3:] == [item.id for item in records[:3]]


@pytest.mark.security
@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize("seconds", [1, 2], ids=["exact", "past"])
def test_deadline_precedes_retention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str, seconds: int
) -> None:
    """请求截止与首项到期重合时优先报告超时。

    约束：截止时间仅缩短至首项保留期限。
    边界：不对失败请求重试。
    """
    h = harness(tmp_path)
    records = _records(h, monkeypatch, entry)
    h.context = h.context.model_copy(update={"deadline_at": EXPIRES})
    scope = records[2].id if entry == "page_spaces" else h.space.id
    calls = _delay(h, monkeypatch, records[1].id, seconds)
    _assert_rejected(h, lambda: _read(h, entry, scope), ErrorCode.DEADLINE_EXCEEDED)
    assert calls.count(records[1].id) == 2


@pytest.mark.contract
@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize("expired", [False, True], ids=["live", "filtered"])
def test_visible_items_and_continuation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str, expired: bool
) -> None:
    """初筛过滤过期项，未到期的条目保持原序和内容。

    约束：无等待时校验完整首页、末页及续页边界。
    边界：旧接口仍使用 after，不引入新游标。
    """
    h = harness(tmp_path)
    records = _records(h, monkeypatch, entry)
    if expired:
        h.service._clock = lambda: EXPIRES
    else:
        _delay(h, monkeypatch, records[1].id, 0)
    scope = records[2].id if entry == "page_spaces" else h.space.id
    visible = records[1:] if expired else records
    first = _read(h, entry, scope)
    if isinstance(first, tuple):
        assert first == visible[:2]
        assert h.service.list_versions(h.context, scope, after=first[-1].id) == visible[2:]
        return
    assert first.items == visible[:2]
    if len(visible) == 2:
        assert first.next_cursor is None
        return
    assert first.next_cursor is not None and first.next_cursor.after == visible[1].id
    if entry == "page_spaces":
        tail = h.service.page_spaces(h.context, scope, cursor=first.next_cursor, limit=2)
        assert tail.items == visible[2:] and tail.next_cursor is None
    else:
        versions = h.service.page_versions(h.context, scope, cursor=first.next_cursor, limit=2)
        assert versions.items == visible[2:] and versions.next_cursor is None


@pytest.mark.security
@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize("expired", [False, True], ids=["live", "expired"])
def test_empty_page_scope(tmp_path: Path, entry: str, expired: bool) -> None:
    """空页在最后一次授权完成后仍须复核父空间或锚点。

    约束：空间页只在初筛时拒绝唯一候选，随后仍校验锚点许可。
    边界：最后一次授权自检仍有效，下一次可信采样才到期。
    """
    h = harness(tmp_path)
    h.authority.calls.clear()
    last = 2
    if entry == "page_spaces":
        h.authority.deny_at = 2
        last = 3
    h.context = h.context.model_copy(
        update={"deadline_at": h.space.retention_until + timedelta(seconds=1)}
    )
    checked = False

    def clock() -> datetime:
        nonlocal checked
        if len(h.authority.calls) == last:
            if checked and expired:
                return h.space.retention_until
            checked = True
        return NOW

    h.service._clock = clock
    if expired:
        _assert_rejected(h, lambda: _read(h, entry, h.space.id), ErrorCode.REVOKED)
    else:
        result = _read(h, entry, h.space.id)
        assert result == (() if entry == "list_versions" else CatalogPage((), None))
    assert h.authority.calls == ["list"] * last
