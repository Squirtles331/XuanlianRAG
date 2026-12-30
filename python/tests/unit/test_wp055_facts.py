"""事实语义键、原文字面和冲突处理的纯合同断言。

仅使用合成引用，不表示专业字典或真实业务审核已批准。
"""

from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.fact.contracts import (
    Claim,
    Evidence,
    FactCandidate,
    FactDecision,
    SemanticKey,
)
from industrial_ai.engines.fact.service import require_literal


def sample(value="12.50", unit="kg") -> FactCandidate:
    """固定虚构主体和期间，保留数值精度。

    每个用例使用全新的范围及证据编号。
    """
    now = datetime.now(UTC)
    claim = Claim(
        key=SemanticKey(
            subject_id=uuid4(),
            subject_type="machine",
            attribute_key="load",
            scope_id=uuid4(),
            period_start=date(2025, 1, 1),
            period_end=date(2025, 1, 31),
        ),
        dictionary_id=uuid4(),
        dictionary_revision=1,
        nature="observed",
        value_type="decimal",
        value=value,
        unit=unit,
        source_time=now - timedelta(days=1),
        valid_to=now + timedelta(days=1),
    )
    body = value + unit
    evidence = Evidence(
        evidence_id=uuid4(),
        document_id=uuid4(),
        version_id=uuid4(),
        chunk_id=uuid4(),
        start=0,
        end=len(body),
        content_hash=sha256(body.encode()).hexdigest(),
    )
    return FactCandidate.extract(claim, (evidence.evidence_id,), {evidence.evidence_id: evidence})


def test_values_and_key_distinctions():
    """未知值不得隐式解释成零，精度不同的相等数值不视作冲突。

    不同口径即便值相等也需要复核。
    """
    item = sample()
    assert not item.conflicts(item.model_copy(update={"value": "12.5"}))
    assert item.conflicts(item.model_copy(update={"nature": "estimate"}))
    assert item.conflicts(item.model_copy(update={"unit": "g"}))
    unknown = FactCandidate.model_validate(
        {**item.model_dump(), "nature": "unknown", "value": None}
    )
    assert unknown.conflicts(item) and unknown.value is None
    for extra in (
        {"nature": "unknown", "value": "0"},
        {"value": "NaN"},
        {"value": False},
        {"confirmed_by": uuid4()},
        {"value": "2026-02-29", "value_type": "date", "unit": None},
    ):
        with pytest.raises(ValidationError):
            FactCandidate.model_validate({**item.model_dump(), **extra})


def test_location_digest_precision_and_source():
    """重复定位、伪造编号和被切断的数字单位均被拒绝。

    不把不同引文的数字和单位拼成一个事实。
    """
    item = sample()
    ev = item.evidence[0]
    require_literal(item, (ev.quote("12.50kg"),))
    for quotes in (("112.50kg",), ("12.50", "kg"), ("12.50g",), ("-12.50kg",)):
        with pytest.raises(DomainError):
            require_literal(item, quotes)
    with pytest.raises(DomainError):
        ev.quote("12.51kg")
    with pytest.raises(DomainError):
        FactCandidate.extract(item, (uuid4(),), {})
    assert (
        item.fingerprint
        == item.model_copy(
            update={"evidence": (ev.model_copy(update={"evidence_id": uuid4()}),)}
        ).fingerprint
    )


def test_decision_must_cover_entire_conflict():
    """决策必须覆盖全部竞争编号。

    无冲突时不得借用其他事实的编号。
    """
    a, b = uuid4(), uuid4()
    decision = FactDecision(
        action="confirm", decision_id=uuid4(), expected_generation=1, resolve=(a,)
    )
    decision.require_resolution({a})
    with pytest.raises(DomainError):
        decision.require_resolution({a, b})
    with pytest.raises(DomainError):
        decision.require_resolution(set())


@pytest.mark.parametrize("quote", ["12.50kg/h", "12.50kg·m", "12.50kg²", "12.50kg／时"])
def test_complete_measurement_only(quote: str) -> None:
    """千位分组数字及复合单位不能截取局部。

    完整数值允许常见的中文标点与数字单位间的空格。
    """
    require_literal(sample(), ("负荷为12.50 kg，已记录。",))
    with pytest.raises(DomainError) as exc:
        require_literal(sample(), (quote,))
    assert exc.value.code == ErrorCode.CITATION_INVALID


@pytest.mark.parametrize(("value", "quote"), [("112.5", "1,112.5kg"), ("2", "1e2kg")])
def test_reject_partial_number(value: str, quote: str) -> None:
    """千位分组尾数和科学计数法指数均不是独立测量值。

    普通中文叙述的前置字段仍可匹配。
    """
    require_literal(sample(value), (f"设备负荷为{value}kg。",))
    with pytest.raises(DomainError) as exc:
        require_literal(sample(value), (quote,))
    assert exc.value.code == ErrorCode.CITATION_INVALID


@pytest.mark.parametrize("quote", ["12025-01-01", "2025-01-011"])
def test_complete_calendar_day(quote: str) -> None:
    """日期不可从更长编号中切取。

    可保留中文自然语言的日期前后文。
    """
    candidate = FactCandidate.model_validate(
        {**sample().model_dump(), "value_type": "date", "value": "2025-01-01", "unit": None}
    )
    require_literal(candidate, ("于2025-01-01投产",))
    with pytest.raises(DomainError) as exc:
        require_literal(candidate, (quote,))
    assert exc.value.code == ErrorCode.CITATION_INVALID


@pytest.mark.parametrize(("left", "right"), [("1", ""), ("-", ""), ("", "/h"), ("", "²")])
def test_registered_slice_must_cover_the_measurement(left: str, right: str) -> None:
    """原始片段摘要正确也不能移除前导位、符号或复合单位。

    明确区分正常叙述中的完整定位和切掉部分量纲的定位。
    """
    evidence = sample().evidence[0]
    value = "12.50kg"
    body = f"测得{left}{value}{right}。"
    start = body.index(value)
    clipped = evidence.model_copy(
        update={
            "content_hash": sha256(body.encode()).hexdigest(),
            "start": start,
            "end": start + len(value),
        }
    )
    complete = clipped.model_copy(update={"start": 2, "end": len(body) - 1})
    assert complete.quote(body) == left + value + right
    with pytest.raises(DomainError) as exc:
        clipped.quote(body)
    assert exc.value.code == ErrorCode.CITATION_INVALID
