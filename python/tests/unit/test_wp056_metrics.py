"""M22 十进制公式及业务不可计算的离线覆盖。

虚构的乘积示例仅用于数值精度检查，不代表企业 OEE 标准。
"""

from datetime import UTC, datetime
from decimal import localcontext
from uuid import uuid4

import pytest
from pydantic import ValidationError
from tests.unit.test_wp055_facts import sample

from industrial_ai.engines.fact.contracts import FactRevision
from industrial_ai.engines.fact.metrics import (
    FactSnapshot,
    Formula,
    MetricInput,
    calculate,
    snapshot_digest,
)


def _metric(
    values,
    operation,
    *,
    missing=False,
    unknown=False,
    wrong=False,
    rule=None,
    duplicate=False,
    estimate=False,
    changed_period=False,
):
    """为相同主体、期间构造独立属性。

    保留快照摘要并按需要模拟单位错配或未知值。
    """
    base = sample("1", "ratio")
    facts = []
    inputs = []
    for i, value in enumerate(values):
        key = base.key.model_copy(update={"attribute_key": f"factor{i}"})
        if i == 1 and changed_period:
            key = key.model_copy(update={"period_start": key.period_end})
        item = base.model_copy(update={"key": key, "value": value})
        if i == 0 and estimate:
            item = item.model_copy(update={"nature": "estimate"})
        if i == 0 and unknown:
            item = item.model_copy(update={"nature": "unknown", "value": None})
        inputs.append(
            MetricInput(
                attribute_key=key.attribute_key,
                dictionary_id=item.dictionary_id,
                dictionary_revision=1,
                unit="kg" if i == 0 and wrong else item.unit,
            )
        )
        if i == 0 and missing:
            continue
        facts.append(
            FactRevision(
                fact_id=uuid4(),
                revision=1,
                candidate_id=uuid4(),
                data=item,
                confirmed_by=uuid4(),
                confirmed_at=datetime.now(UTC),
                decision_id=uuid4(),
            )
        )
    if duplicate:
        facts[1] = facts[1].model_copy(update={"fact_id": facts[0].fact_id})
    snapshot = FactSnapshot(
        snapshot_id=uuid4(), digest=snapshot_digest(tuple(facts)), facts=tuple(facts)
    )
    formula = Formula(
        formula_id=uuid4(),
        revision=1,
        operation=operation,
        inputs=tuple(inputs),
        unit="%",
        precision=4,
        percentage=True,
        **({"denominator_rule": rule} if rule is not None else {}),
    )
    return calculate(snapshot, formula)


def test_decimal_product_precision():
    """改变线程 Decimal 精度不影响指定精度的乘积。

    以虚构比率验证十进制百分数及零值。
    """
    with localcontext() as context:
        context.prec = 2
        assert _metric(("0.95", "0.90", "0.98"), "product").value == "83.7900"
        assert _metric(("0", "3"), "ratio").value == "0.0000"
        assert _metric(("1", "3"), "ratio").value == "33.3333"


def test_unknown_and_zero_denominator_are_not_zero():
    """缺项、未知、单位不符与分母零必须分开。

    所有不可计算情况都没有可展示数值。
    """
    result = _metric(("5", "0"), "ratio")
    assert result.value is None and result.unavailable == "zero_denominator"
    assert _metric(("1", "2"), "ratio", unknown=True).unavailable == "unknown"
    assert _metric(("1", "2"), "ratio", wrong=True).unavailable == "unit"
    assert _metric(("1", "2"), "ratio", missing=True).unavailable == "missing"


def test_approved_denominator_policy() -> None:
    """分母为负的处理须来自受审公式，而非调用方自行猜测。

    正数与非零规则分开，无分母操作不能声明分母限制。
    """
    blocked = _metric(("1", "-2"), "ratio", rule="positive")
    assert blocked.value is None and blocked.unavailable == "nonpositive_denominator"
    assert _metric(("1", "-2"), "ratio", rule="nonzero").value == "-50.0000"
    assert _metric(("1", "0"), "ratio", rule="positive").unavailable == "zero_denominator"
    with pytest.raises(ValidationError):
        _metric(("1", "2"), "ratio", rule="none")
    with pytest.raises(ValidationError):
        _metric(("1", "2"), "product", rule="positive")


def test_snapshot_cannot_alias_one_fact_as_two_operands() -> None:
    """重算摘要不能让同一事实编号代表两个操作数。

    快照读回也要执行固定快照时的唯一性约束。
    """
    with pytest.raises(ValidationError):
        _metric(("1", "2"), "ratio", duplicate=True)


def test_estimate_and_inconsistent_period() -> None:
    """未授权的估算及不同统计期间不能产生指标值。

    缺口原因应分别可诊断。
    """
    assert _metric(("1", "2"), "ratio", estimate=True).unavailable == "estimate"
    assert _metric(("1", "2"), "ratio", changed_period=True).unavailable == "basis"


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("NaN", None),
        ("Infinity", None),
        ("1e3", None),
        ("0", "unknown"),
        (None, None),
        ("0.1234567890123456789", None),
    ],
)
def test_metric_requires_exact_value_or_reason(value, reason) -> None:
    """不可计算时不得带数字，成功时只接受有界普通十进制字面。

    模拟从其他端口读回声明为成功的非法指标。
    """
    result = _metric(("1", "3"), "ratio")
    with pytest.raises(ValidationError):
        type(result).model_validate({**result.model_dump(), "value": value, "unavailable": reason})


def test_ratio_ties_round_half_even_once() -> None:
    """最终百分比恰好位于相邻量化值中间时使用偶数舍入。

    计算时不受调用线程的低精度影响。
    """
    with localcontext() as context:
        context.prec = 2
        assert _metric(("1", "2000000"), "ratio").value == "0.0000"
        assert _metric(("3", "2000000"), "ratio").value == "0.0002"
