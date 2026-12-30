"""并发预览和重放的真实主库测试。

使用同一份原文生成两份独立合法候选，验证只能提交其中一份。
"""

from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.editing import MaterialEditor, preview
from industrial_ai.engines.writing.material import Reference
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp057_writing import example
from tests.unit.test_wp058_editing import modify

pytestmark = pytest.mark.integration


def test_chapter_save_cas(fx):
    """重放同一命令不新增章节，另一个旧候选不得覆盖。

    摘要和人工确认不匹配也必须拒绝。
    """
    doc = example(fx.actor)
    fx.grant(doc.material_id)
    objects = {}

    def keep(value):
        """为当前测试主体登记对象。

        引用携带实际计算的内容摘要。
        """
        ref = Reference(ref=uuid4(), digest_hex=value.digest())
        objects[ref] = value
        fx.grant(ref.ref)
        return ref

    editor = MaterialEditor(fx.engine, fx.access, lambda *a: True, lambda a, r: objects[r])
    base = keep(doc)
    editor.create(base, uuid4())
    first = modify(doc, fx.actor, locked=True)
    second = modify(doc, fx.actor, text="设备功率 2 kW")
    a, b = (preview(doc, p, fx.actor) for p in (first, second))
    r1, r2 = keep(a.result), keep(b.result)
    with pytest.raises(DomainError):
        editor.apply(base, r1, first, b.digest(), uuid4())
    key = uuid4()
    assert editor.apply(base, r1, first, a.digest(), key) == 2
    assert editor.apply(base, r1, first, a.digest(), key) == 2
    with pytest.raises(DomainError) as error:
        editor.apply(base, r2, second, b.digest(), uuid4())
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    assert editor.current(doc.material_id) == a.result
