"""并发预览和重放的真实主库测试。

使用同一份原文生成两份独立合法候选，验证只能提交其中一份。
"""

from uuid import uuid4

import pytest
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.editing import MaterialEditor, preview
from industrial_ai.engines.writing.material import Reference
from industrial_ai.platform.security.contracts import Action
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
        editor.apply(base, r1, first, b.bind(base, r2).digest(), uuid4())
    key = uuid4()
    other_base = keep(doc)
    other_target = keep(a.result)
    confirmation = a.bind(base, r1).digest()
    for source, target, token in (
        (other_base, r1, confirmation),
        (other_base, r1, a.bind(other_base, r1).digest()),
        (base, other_target, confirmation),
        (base, r1, a.digest()),
    ):
        with pytest.raises(DomainError) as changed:
            editor.apply(source, target, first, token, uuid4())
        assert changed.value.code == ErrorCode.VERSION_CONFLICT
    assert editor.current(doc.material_id) == doc
    assert editor.apply(base, r1, first, confirmation, key) == 2
    assert editor.apply(base, r1, first, confirmation, key) == 2
    assert editor.apply(base, r1, first, a.digest(), key) == 2
    for source, target in ((other_base, r1), (base, other_target)):
        with pytest.raises(DomainError) as stale:
            editor.apply(source, target, first, a.digest(), key)
        assert stale.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(DomainError) as error:
        editor.apply(base, r2, second, b.bind(base, r2).digest(), uuid4())
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    assert editor.current(doc.material_id) == a.result


@pytest.mark.parametrize("cause", ["base_revoked", "cancelled", "write_revoked"])
def test_edit_rechecks_after_candidate_read(fx, cause):
    """跨对象读取期间撤权或取消，最终版本必须保持不变。

    只使用测试租户，取消状态由任务授权端口回报，不新建运行状态表。
    """
    doc = example(fx.actor)
    base = Reference(ref=uuid4(), digest_hex=doc.digest())
    patch = modify(doc, fx.actor, text="设备功率 2 kW")
    replacement = patch.replacement.model_copy(
        update={"run_id": uuid4(), "model": doc.outline.snapshot, "prompt": doc.outline.template}
    )
    patch = patch.model_copy(update={"replacement": replacement})
    view = preview(doc, patch, fx.actor)
    target = Reference(ref=uuid4(), digest_hex=view.result.digest())
    for ref in (doc.material_id, base.ref, target.ref):
        fx.grant(ref)
    cancelled = set()

    def read(access, ref):
        """在写事务开始前改变授权或模拟任务取消。

        已经读取的原始正文不能用来跳过最新检查。
        """
        assert access is fx.access
        if ref == base:
            return doc
        assert ref == target
        if cause == "base_revoked":
            fx.remove(base.ref)
        elif cause == "cancelled":
            cancelled.add(replacement.run_id)
        return view.result

    checked = []

    def check(conn, access, current, action):
        """在写入时读取受信任务端口的最新状态。

        不允许已取消的任务再提交章节。
        """
        if current.revision == 2 and action == Action.WRITE:
            checked.append(current.revision)
        if cause == "write_revoked" and checked and current.revision == 1:
            # 底稿复核时降为只读，先前已检查的候选写权限不能继续使用。
            conn.execute(
                text("""
                UPDATE resource_acl SET actions=CAST(:actions AS json)
                WHERE tenant_id=:t AND subject_id=:a AND resource_id=:m
                """),
                dict(actions='["read"]', t=fx.tenant, a=fx.actor, m=current.material_id),
            )
            checked.clear()
        return action != Action.WRITE or all(c.run_id not in cancelled for c in current.chapters)

    editor = MaterialEditor(fx.engine, fx.access, check, read)
    editor.create(base, uuid4())
    with pytest.raises(DomainError) as exc:
        editor.apply(base, target, patch, view.bind(base, target).digest(), uuid4())
    expected = ErrorCode.EVIDENCE_REVOKED if cause == "cancelled" else ErrorCode.ACL_DENIED
    assert exc.value.code == expected
    if cause == "base_revoked":
        fx.grant(base.ref)
    assert editor.current(doc.material_id) == doc
