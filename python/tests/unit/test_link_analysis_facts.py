"""分析引用到事实候选的离线协议转换。

使用真实上下文预算和引文核验，所有输入均为测试数据。
"""

from dataclasses import replace
from uuid import uuid4

import pytest
from tests.unit.test_wp046_commit import _claim, _evidence, _source
from tests.unit.test_wp055_facts import sample

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.fact.contracts import Claim, FactCandidate
from industrial_ai.knowledge.context.answers import check_answer
from industrial_ai.knowledge.parser.analysis import Source
from industrial_ai.knowledge.parser.facts import Extraction


def checked_extraction():
    """从本轮确已入选的一个片段取得两条独立引文。

    第二处偏移不为零，检查适配器是否意外改写了原始片段范围。
    """
    item = sample()
    first = Claim.model_validate(item.model_dump(exclude={"evidence"}))
    second = first.model_copy(update={"value": "13.50"})
    slot = _source("前期 12.50kg，后期 13.50kg。")
    evidence = _evidence(slot)
    payload = {"outcome": "ANSWER", "claims": [_claim(slot, q, q) for q in ("12.50kg", "13.50kg")]}
    draft = check_answer(evidence, payload)
    ref = slot.citations[0]
    source = Source(
        document_id=ref.document_id,
        version_id=ref.version_id,
        parse_id=uuid4(),
        run_id=uuid4(),
        source_digest="1" * 64,
        output_digest="2" * 64,
        dictionary_id=first.dictionary_id,
        dictionary_revision=first.dictionary_revision,
        evidence_ids=(ref.evidence_id,),
    )
    return source, Extraction((first, second), evidence, draft)


@pytest.mark.parametrize("index,value", [(0, "12.50"), (1, "13.50")])
def test_selected_claim_preserves_quote_and_units(index, value):
    """一条断言只取得自己的字面和单位。

    即便多个断言来自同一片段，也不会合并不同位置。
    """
    source, extraction = checked_extraction()
    selected = extraction.select(source, index)
    result = FactCandidate.extract(selected.claim, selected.references, selected.registered)
    assert result.value == value and result.unit == "kg"
    assert result.evidence[0].quote(extraction.evidence.slots[0].text) == value + "kg"


@pytest.mark.parametrize("change", ["version", "duplicate", "slot", "absent"])
def test_analysis_rejects_unregistered_or_ambiguous_evidence(change):
    """版本、批次、断言和连续片段必须全部能唯一回查。

    错位引文不能作为资料分析的事实来源。
    """
    source, extraction = checked_extraction()
    if change == "version":
        source = source.model_copy(update={"version_id": uuid4()})
    elif change == "slot":
        extraction = replace(
            extraction, evidence=_evidence(_source(extraction.evidence.slots[0].text))
        )
    else:
        checked = extraction.checked
        extraction = replace(
            extraction,
            checked=replace(
                checked, quotes=checked.quotes * 2 if change == "duplicate" else checked.quotes[1:]
            ),
        )
    with pytest.raises(DomainError) as exc:
        extraction.select(source, 0)
    assert exc.value.code == ErrorCode.CITATION_INVALID
