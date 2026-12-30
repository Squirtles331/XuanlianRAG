"""从已批准模板和合成快照生成草稿。

不调用外部模型或存储，不包含真实客户材料。
"""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError
from industrial_ai.engines.writing.jobs import generation_jobs
from industrial_ai.engines.writing.material import (
    Fact,
    MaterialIR,
    Outline,
    Reference,
    Section,
    outline_draft,
)

pytestmark = pytest.mark.unit


def example(actor):
    """保留一个缺失量值和一个已核实量值。

    两个章节复用已知事实，不共享人工修订。
    """
    ref = Reference(ref=uuid4(), digest_hex="a" * 64)
    plan = Outline(
        template=ref,
        snapshot=Reference(ref=uuid4(), digest_hex="b" * 64),
        sections=(
            Section(key="summary", title="概况", required=("power", "volume")),
            Section(key="detail", title="明细", required=("power",)),
        ),
    )
    fact = Fact(key="power", value="功率为 2 kW", evidence=(ref,))
    return outline_draft(uuid4(), actor, plan, {"power": fact}.get)


def test_outline_unknowns():
    """同一事实按固定快照引用，不能在别章补入新值。

    缺失量不得填零。
    """
    doc = example(uuid4())
    assert len(doc.facts) == 2
    assert doc.chapters[0].paragraphs[1].kind == "pending"
    assert doc.chapters[1].paragraphs[0] == doc.chapters[0].paragraphs[0]
    assert doc.digest() == MaterialIR.model_validate_json(doc.model_dump_json()).digest()
    source = Reference(ref=uuid4(), digest_hex=doc.digest())
    first, second = generation_jobs(doc, source)
    assert first.pending == ("volume",) and not second.pending
    assert first.evidence == second.evidence and first.digest() != second.digest()
    with pytest.raises(DomainError):
        generation_jobs(doc, source.model_copy(update={"digest_hex": "f" * 64}))


@pytest.mark.parametrize("edit", ["unit", "invent", "remove", "foreign"])
def test_unsupported_revision(edit):
    """独立核对字面、章节绑定和待补字段。

    删去未知、引入片外值或改变单位均不可保存。
    """
    data = example(uuid4()).model_dump(mode="json")
    parts = data["chapters"][0]["paragraphs"]
    if edit == "unit":
        parts[0]["text"] = "功率为 2 MW"
    if edit == "invent":
        parts[1].update(kind="fact", text="产量为0")
    if edit == "remove":
        parts.pop()
    if edit == "foreign":
        parts[0]["facts"] = ["unknown"]
    with pytest.raises((ValidationError, DomainError)):
        MaterialIR.model_validate(data)
