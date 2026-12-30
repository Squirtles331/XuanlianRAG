"""覆盖人工保存、单章重生成和锁保护。

不依赖外部存储或真实客户文本。
"""

from uuid import uuid4

import pytest
from tests.unit.test_wp057_writing import example

from industrial_ai.contracts.errors import DomainError
from industrial_ai.engines.writing.editing import CandidatePatch, preview

pytestmark = pytest.mark.unit


def modify(doc, actor, **changes):
    """替换首段且保持后续段落不动。

    用于构建独立的锁变更和二次编辑请求。
    """
    old = doc.chapters[0]
    rewritten = old.paragraphs[0].model_copy(update=changes)
    return CandidatePatch(
        base_revision=doc.revision,
        base_chapter_hash=old.digest(),
        replacement=old.model_copy(
            update={
                "revision": old.revision + 1,
                "editor": actor,
                "paragraphs": (rewritten, *old.paragraphs[1:]),
            }
        ),
    )


def test_lock_and_preview():
    """加锁、单独解锁和再次编辑必须顺序发生。

    不允许在换版后拼接旧候选，独立章节保持原版。
    """
    actor = uuid4()
    doc = example(actor)
    add = modify(doc, actor, locked=True)
    result = preview(doc, add, actor)
    assert "locked" in result.diff
    assert result.result.chapters[1] == doc.chapters[1]
    locked = result.result
    with pytest.raises(DomainError):
        preview(locked, add, actor)
    with pytest.raises(DomainError):
        preview(locked, modify(locked, actor, text="额定功率 2 kW"), actor)
    unlock = modify(locked, actor, locked=False).model_copy(update={"unlock": True})
    changed = preview(locked, unlock, actor).result
    assert not changed.chapters[0].paragraphs[0].locked
    with pytest.raises(DomainError):
        preview(changed, modify(changed, actor, text="功率为 3 kW"), actor)
    with pytest.raises(DomainError):
        preview(changed, modify(changed, actor, text="设备功率 2 kW"), uuid4())
