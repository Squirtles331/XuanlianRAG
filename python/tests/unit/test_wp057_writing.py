"""从已批准模板和合成快照生成草稿。

不调用外部模型或存储，不包含真实客户材料。
"""

from unittest.mock import sentinel
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.jobs import generation_jobs
from industrial_ai.engines.writing.material import (
    Fact,
    MaterialIR,
    Outline,
    Reference,
    Section,
    outline_draft,
)
from industrial_ai.engines.writing.snapshots import SnapshotBinding

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("when", ["before", "during", "permitted"])
def test_review_checks_sources_before_and_after_read(when: str) -> None:
    """来源失效时不向审核依赖端转交正文。

    回读期间撤权也不能返回语义结果。
    """
    doc = example(uuid4())
    allowed = when != "before"
    reads = []
    values = {f.key: (f.value, tuple((e.ref, e.digest_hex) for e in f.evidence)) for f in doc.facts}
    binding = SnapshotBinding(lambda *args: values, lambda *args: allowed)

    def assessment(conn, access, material):
        """记录受信依赖读端实际收到的材料。

        仅在指定时点模拟来源失效。
        """
        nonlocal allowed
        reads.append(material.material_id)
        if when == "during":
            allowed = False
        return sentinel.assessment

    review = binding.review(assessment)
    if when == "permitted":
        assert review(sentinel.conn, sentinel.access, doc) is sentinel.assessment
    else:
        with pytest.raises(DomainError) as exc:
            review(sentinel.conn, sentinel.access, doc)
        assert exc.value.code == ErrorCode.EVIDENCE_REVOKED
    assert reads == ([] if when == "before" else [doc.material_id])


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


def test_one_evidence_version_per_document() -> None:
    """允许不同事实共享同一原版，禁止同编号夹带另一份摘要。

    同一事实也不能用重复的来源增加依据数量。
    """
    item = example(uuid4())
    ref = item.facts[0].evidence[0]
    shared = Fact(key="volume", value="合成记录", evidence=(ref,))
    facts = {"power": item.facts[0], "volume": shared}
    doc = outline_draft(uuid4(), uuid4(), item.outline, facts.get)
    assert (
        len(generation_jobs(doc, Reference(ref=uuid4(), digest_hex=doc.digest()))[0].evidence) == 1
    )
    other = ref.model_copy(update={"digest_hex": "c" * 64})
    facts["volume"] = shared.model_copy(update={"evidence": (other,)})
    with pytest.raises(ValidationError):
        outline_draft(uuid4(), uuid4(), item.outline, facts.get)
    with pytest.raises(ValidationError):
        Fact(key="volume", value="合成记录", evidence=(ref, ref))


def test_jobs_revalidate_bound_material() -> None:
    """字段缺失的草稿即使重新计算摘要也不分派。

    合法的全锁章节仍应保持人工正文，不创建新任务。
    """
    doc = example(uuid4())
    first, second = doc.chapters
    protected = second.model_copy(
        update={
            "paragraphs": tuple(p.model_copy(update={"locked": True}) for p in second.paragraphs)
        }
    )
    frozen = doc.model_copy(update={"chapters": (first, protected)})
    jobs = generation_jobs(frozen, Reference(ref=uuid4(), digest_hex=frozen.digest()))
    assert [job.chapter_key for job in jobs] == ["summary"]
    incomplete = first.model_copy(update={"paragraphs": first.paragraphs[:1]})
    broken = doc.model_copy(update={"chapters": (incomplete, second)})
    with pytest.raises((DomainError, ValidationError)):
        generation_jobs(broken, Reference(ref=uuid4(), digest_hex=broken.digest()))
