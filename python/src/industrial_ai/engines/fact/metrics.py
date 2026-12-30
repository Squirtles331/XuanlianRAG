"""固定事实快照上的确定性指标计算。

只接受批准的有限操作符和明确量纲。缺数、类型不符或分母为零均返回不可计算原因。
"""

from decimal import ROUND_HALF_EVEN, Context, Decimal, DecimalException, localcontext
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from industrial_ai.engines.fact.contracts import (
    Data,
    Digest,
    FactRevision,
    Positive,
    Tag,
    Unit,
    digest,
)


class MetricInput(Data):
    """按已审批的属性、字典版本和单位确定操作数。

    比率的分子与分母在公式中按固定顺序排列。
    """

    attribute_key: Tag
    dictionary_id: UUID
    dictionary_revision: Positive
    unit: Unit | None


class Formula(Data):
    """有限的 I03 公式，不接收可执行表达式。

    单位组合、输入顺序和统计口径均由获批的版本决定。倍率仅用于显式百分比。
    """

    formula_id: UUID
    revision: Positive
    operation: Literal["sum", "difference", "ratio", "product"]
    inputs: tuple[MetricInput, ...] = Field(min_length=2, max_length=16)
    unit: Unit | None
    precision: int = Field(strict=True, ge=0, le=18)
    percentage: bool = Field(default=False, strict=True)
    allow_estimates: bool = Field(default=False, strict=True)
    denominator_rule: Literal["positive", "nonzero", "none"] | None = None

    @model_validator(mode="after")
    def dimensions(self) -> Self:
        """拒绝重复属性、不明确的分母和隐式单位转换。

        对加减法要求输入输出单位完全一致。
        """
        if len({f.attribute_key for f in self.inputs}) != len(self.inputs):
            raise ValueError("指标输入重复")
        if self.operation in ("difference", "ratio") and len(self.inputs) != 2:
            raise ValueError("操作数数量不符")
        # 既有比率未显式指定时仍要求非零，禁止通过 none 关闭分母检查。
        if (self.operation == "ratio" and self.denominator_rule == "none") or (
            self.operation != "ratio" and self.denominator_rule in ("positive", "nonzero")
        ):
            raise ValueError("公式分母规则与操作不一致")
        if self.operation in ("difference", "sum") and any(
            x.unit != self.unit for x in self.inputs
        ):
            raise ValueError("加减单位不一致")
        if self.percentage and (self.unit != "%" or self.operation not in ("product", "ratio")):
            raise ValueError("百分比规则不适用")
        return self


class FactSnapshot(Data):
    """按固定事实号顺序组成的受权快照。

    只在同一事务中读取原版和活动状态，不缓存跨调用的授权结论。
    """

    snapshot_id: UUID
    digest: Digest
    facts: tuple[FactRevision, ...] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def distinct(self) -> Self:
        """固定和读取快照都不得重复计入同一事实。

        重算摘要无法证明操作数对应不同的事实身份。
        """
        if len({item.fact_id for item in self.facts}) != len(self.facts):
            raise ValueError("快照事实编号重复")
        return self


class Metric(Data):
    """指标返回值以十进制字符串表达，不允许 JSON 浮点截断。

    不可计算时保留具体原因，不能由前端推定为零。
    """

    snapshot_id: UUID
    formula_id: UUID
    formula_revision: Positive
    unit: Unit | None
    # 单个因子最多 32 位整数，最多 16 个因子，百分比再增加两位。
    # 只接受普通十进制字符串，不能从浮点、非有限值或指数形式隐式转换。
    value: str | None = Field(strict=True, pattern=r"^-?(?:0|[1-9][0-9]{0,513})(?:\.[0-9]{1,18})?$")
    unavailable: (
        Literal[
            "missing",
            "unknown",
            "estimate",
            "basis",
            "unit",
            "zero_denominator",
            "nonpositive_denominator",
            "range",
            "ambiguous",
        ]
        | None
    )

    @model_validator(mode="after")
    def result_or_reason(self) -> Self:
        """成功数值与不可计算原因只能具备其一。

        端口回读也不能把未知、缺失或零分母显示为有效数字。
        """
        if (self.value is None) == (self.unavailable is None):
            raise ValueError("指标结果与不可计算原因不一致")
        return self


def snapshot_digest(facts: tuple[FactRevision, ...]) -> str:
    """把事实身份、确定版本、签核和来源一并锁入摘要。

    调用端必须按事实号排序，防止同一集合产生多份签核标识。
    """
    return digest({"facts": [f.model_dump(mode="json") for f in facts]})


def calculate(snapshot: FactSnapshot, formula: Formula) -> Metric:
    """在局部十进制上下文进行计算，只在输出时量化。

    不使用全局 Decimal 舍入设置。先核对主体、范围、期间、字典和单位，
    再计算批准的有限操作，不能隐式选择其他记录补足口径。
    """
    snapshot = FactSnapshot.model_validate(snapshot)
    formula = Formula.model_validate(formula)
    if snapshot_digest(snapshot.facts) != snapshot.digest:
        raise ValueError("快照摘要不匹配")
    base = dict(
        snapshot_id=snapshot.snapshot_id,
        formula_id=formula.formula_id,
        formula_revision=formula.revision,
        unit=formula.unit,
    )

    def missing(reason: str) -> Metric:
        """将业务不可计算与系统错误分开。

        不在结果中返回受限的输入数值。
        """
        return Metric.model_validate({**base, "value": None, "unavailable": reason})

    values = []
    basis = None
    for expected in formula.inputs:
        items = [
            f.data for f in snapshot.facts if f.data.key.attribute_key == expected.attribute_key
        ]
        if not items:
            return missing("missing")
        if len(items) != 1:
            return missing("ambiguous")
        item = items[0]
        key = item.key
        actual = (key.subject_id, key.subject_type, key.scope_id, key.period_start, key.period_end)
        if (basis is not None and actual != basis) or (
            item.dictionary_id != expected.dictionary_id
            or item.dictionary_revision != expected.dictionary_revision
        ):
            return missing("basis")
        basis = actual
        if item.nature == "unknown" or item.value is None:
            return missing("unknown")
        if item.nature == "estimate" and not formula.allow_estimates:
            return missing("estimate")
        if item.value_type != "decimal" or item.unit != expected.unit:
            return missing("unit")
        values.append(Decimal(item.value))
    # 单个输入最多五十位，十六个因子的乘法仍能无损保留。除法在高精度
    # 上下文内执行，最终按正式公式精度进行一次银行家舍入。
    try:
        with localcontext(Context(prec=840, rounding=ROUND_HALF_EVEN)):
            value = values[0]
            for operand in values[1:]:
                match formula.operation:
                    case "product":
                        value *= operand
                    case "sum":
                        value += operand
                    case "difference":
                        value -= operand
                    case "ratio":
                        if operand.is_zero():
                            return missing("zero_denominator")
                        if formula.denominator_rule == "positive" and operand < 0:
                            return missing("nonpositive_denominator")
                        value /= operand
            if formula.percentage:
                value *= 100
            amount = value.quantize(Decimal(1).scaleb(-formula.precision))
    except DecimalException:
        return missing("range")
    return Metric.model_validate({**base, "value": format(amount, "f"), "unavailable": None})
