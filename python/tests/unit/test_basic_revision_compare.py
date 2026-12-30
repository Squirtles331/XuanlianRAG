"""离线核对材料对比结果，不使用模板或模型外部数据。

明确检查纯锁状态变更、版本顺序及事实口径。
"""

from uuid import uuid4

import pytest
from tests.unit.test_wp057_writing import example
from tests.unit.test_wp058_editing import modify

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.editing import preview
from industrial_ai.engines.writing.material import compare_revisions

pytestmark = pytest.mark.unit


def test_compare_tracks_lock_and_omits_unchanged_chapters() -> None:
    """没有改动文字时也要显示人工锁变化。

    不向返回体重复写入未改动的章节。
    """
    actor = uuid4()
    original = example(actor)
    revised = preview(original, modify(original, actor, locked=True), actor).result
    diff = compare_revisions(original, revised)
    assert (diff.base_revision, diff.target_revision) == (1, 2)
    assert len(diff.changes) == 1
    assert diff.changes[0].before == original.chapters[0]
    assert diff.changes[0].after.paragraphs[0].locked


@pytest.mark.parametrize("change", ["order", "other", "snapshot"])
def test_compare_rejects_unrelated_versions(change: str) -> None:
    """只有相同口径下的前后两个修订才允许自动逐章比较。

    不把替换事实快照当成普通改字。
    """
    actor = uuid4()
    original = example(actor)
    revised = preview(original, modify(original, actor, locked=True), actor).result
    if change == "order":
        original, revised = revised, original
    elif change == "other":
        revised = revised.model_copy(update={"material_id": uuid4()})
    else:
        plan = original.outline.model_copy(update={"snapshot": example(actor).outline.snapshot})
        revised = revised.model_copy(update={"outline": plan})
    with pytest.raises(DomainError) as exc:
        compare_revisions(original, revised)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
