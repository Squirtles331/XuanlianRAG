"""覆盖人工保存、单章重生成和锁保护。

不依赖外部存储或真实客户文本。
"""

from uuid import uuid4

import pytest
from tests.unit.test_wp057_writing import example

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.editing import CandidatePatch, preview
from industrial_ai.engines.writing.material import Reference

pytestmark = pytest.mark.unit


def test_confirmed_preview_binds_both_references() -> None:
    """同内容的新对象不得沿用原底稿或候选确认。

    绑定不改变原文差异，也不接受指向同一对象的覆盖式修改。
    """
    actor = uuid4()
    source = example(actor)
    view = preview(source, modify(source, actor, locked=True), actor)
    base = Reference(ref=uuid4(), digest_hex=view.base)
    target = Reference(ref=uuid4(), digest_hex=view.result.digest())
    bound = view.bind(base, target)
    assert bound.diff == view.diff and bound.digest() == view.bind(base, target).digest()
    assert bound.digest() != view.digest()
    assert bound.digest() != view.bind(base.model_copy(update={"ref": uuid4()}), target).digest()
    assert bound.digest() != view.bind(base, target.model_copy(update={"ref": uuid4()})).digest()
    with pytest.raises(DomainError):
        view.bind(base, target.model_copy(update={"ref": base.ref}))
    with pytest.raises(DomainError):
        view.bind(base, target.model_copy(update={"digest_hex": "0" * 64}))


def test_preview_cannot_repair_an_unverified_base() -> None:
    """候选即使恢复了缺掉的段落也不能替无效底稿背书。

    修改后的摘要与不完整底稿一致时仍应阻断预览。
    """
    actor = uuid4()
    source = example(actor)
    first, second = source.chapters
    broken = first.model_copy(update={"paragraphs": first.paragraphs[:1]})
    base = source.model_copy(update={"chapters": (broken, second)})
    patch = modify(source, actor, locked=True).model_copy(
        update={"base_chapter_hash": broken.digest()}
    )
    with pytest.raises(DomainError) as exc:
        preview(base, patch, actor)
    assert exc.value.code == ErrorCode.RECOVERY_REQUIRED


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


def test_unlock_only_selected_paragraph() -> None:
    """只解除选定的段落，保留其余人工锁。

    解锁同一请求不允许改字、添加锁或由模型发起。
    """
    actor = uuid4()
    doc = example(actor)
    patch = modify(doc, actor, locked=True)
    chapter = patch.replacement
    both = tuple(p.model_copy(update={"locked": True}) for p in chapter.paragraphs)
    two = chapter.model_copy(update={"paragraphs": both})
    locked = preview(doc, patch.model_copy(update={"replacement": two}), actor).result
    unlock = modify(locked, actor, locked=False).model_copy(update={"unlock": True})
    result = preview(locked, unlock, actor).result
    assert [p.locked for p in result.chapters[0].paragraphs] == [False, True]
    rewritten = modify(locked, actor, locked=False, text="设备功率 2 kW")
    with pytest.raises(DomainError):
        preview(locked, rewritten.model_copy(update={"unlock": True}), actor)
    generated = unlock.replacement.model_copy(
        update={"run_id": uuid4(), "model": doc.outline.snapshot, "prompt": doc.outline.template}
    )
    with pytest.raises(DomainError):
        preview(locked, unlock.model_copy(update={"replacement": generated}), actor)
    swap = modify(result, actor, locked=True).model_copy(update={"unlock": True})
    with pytest.raises(DomainError):
        preview(result, swap, actor)
