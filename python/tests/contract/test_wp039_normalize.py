"""WP-039 文字清洗合同验证。

仅使用合成字段。逐项对照字符、位置、提示及人工复核码，检查原始数字、
型号、条款、大小写和计量单位的证据未被覆盖。
"""

from dataclasses import FrozenInstanceError, fields

import pytest

from industrial_ai.knowledge.cleaning.normalize import normalize

pytestmark = pytest.mark.contract


@pytest.mark.parametrize(
    "raw",
    [
        "（二）第〇一二条  第 03.2 版  2024 年",
        "编号 A-001.04B  型号 AX  009-04 / V2.0.1",
        "−0.00400  -00.7%  负零点三  ＋５．６０％",
        "测点①\t-1.0e-06\t±0.30‰，单位 μm",
        "序号 001\n  物料 A  \n  负载 0 千瓦\n",
        "数值未知，缺失值待人工确认",
        "0",
        "",
    ],
)
def test_normalization_preserves_evidence(raw: str) -> None:
    """TC-039-POS 同一输入的结果确定，字面内容无需改动时无转换记录。

    保留中文编号、全角字符、前导零、不同负号、百分号及内部空白。
    """
    result = normalize(raw)
    assert result.text == raw
    assert result.rules == result.warnings == ()
    assert normalize(raw) == result


def test_layout_changes_are_explicit_and_idempotent() -> None:
    """M13-FUNC 显式清理排版字符，清洗后的文字可重复处理。

    遇到控制符不得把相邻数字连接，跨行字段和空白列的位次不能改变。
    """
    raw = "\ufeff \t\ufeff 001\x00-03\r\n\t12\x1f500\r尾行　"
    result = normalize(raw)
    assert result.text == "001 -03\n\t12 500\n尾行"
    assert result.rules == (
        "NORMALIZE_NEWLINES",
        "REPLACE_CONTROL",
        "STRIP_BOM",
        "TRIM_EDGES",
    )
    assert result.warnings == ("SUSPICIOUS_CONTROL",)
    repeated = normalize(result.text)
    assert repeated.text == result.text and not repeated.rules


@pytest.mark.parametrize(
    ("value", "rule", "expected"),
    [
        (" 0", "TRIM_EDGES", "0"),
        ("0\xa0", "TRIM_EDGES", "0"),
        (" \t　", "TRIM_EDGES", ""),
        ("\ufeff值", "STRIP_BOM", "值"),
        ("一\r\n二", "NORMALIZE_NEWLINES", "一\n二"),
        ("-1\x072", "REPLACE_CONTROL", "-1 2"),
    ],
)
def test_only_actual_rules_are_logged(value: str, rule: str, expected: str) -> None:
    """M13-FUNC 仅发生实际变动的规则才能写入转换记录。

    空值仍为空值，不能用默认数字填补。
    """
    result = normalize(value)
    assert result.text == expected and result.rules == (rule,)


@pytest.mark.parametrize(
    "raw",
    [
        "  =IF(A1<0,-3.5%,0)  ",
        "  +SUM(AA:BB)  ",
        "\ufeff  2024年1月1日\r\n    -9.80 公斤\n",
        "\tprint('2024-02-30')\r  ",
    ],
)
def test_code_and_formula_are_literal(raw: str) -> None:
    """M13-EDGE 不重写或分析公式、代码内的日期和单位。

    特殊空白、原始换行与缩进是字面证据的一部分。
    """
    result = normalize(raw, literal=True)
    assert result.text == raw and not result.hints and not result.rules


def test_hints_do_not_replace_original_values() -> None:
    """M13-FUNC 日期与单位只提供有依据的独立提示。

    按首见顺序去重，同一单位的多个写法均保留在原字段中。
    """
    raw = "2024年2月29日 负荷 -00.500 公斤，2024/02/29：0.050 千克，+1.70％，−2℃，2025-3-9"
    result = normalize(raw)
    assert result.hints == (
        ("DATE", "2024-02-29"),
        ("UNIT", "kg"),
        ("UNIT", "%"),
        ("UNIT", "°C"),
        ("DATE", "2025-03-09"),
    )
    assert result.text == raw and result.rules == result.warnings == ()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("20mW", "mW"),
        ("20MW", "MW"),
        ("30千瓦时", "kWh"),
        ("千克", "kg"),
        ("㎡", "m²"),
        ("100 平方米", "m²"),
        ("-12.8 兆帕", "MPa"),
        ("5立方米/小时", "m³/h"),
        ("０．７０％", "%"),
    ],
)
def test_quantity_aliases_are_case_sensitive(raw: str, expected: str) -> None:
    """M13-EDGE 计量符号的大小写和倍率均不能猜测。

    独立单位列与带量值字段保留相同的字面证据。
    """
    result = normalize(raw)
    assert result.text == raw and result.hints == (("UNIT", expected),)


@pytest.mark.parametrize(
    "raw",
    [
        "AX-2024-01-01",
        "设备 B-009KG",
        "设备 B-009kg",
        "V2023-12-01.3",
        "2024/02-03",
        "03/04/05",
        "2023年2月",
        "版本 2024.01.03",
        "900kg/m²",
        "900kg·m",
        "900kg / m³",
        "2 千瓦 ／小时",
        "12 千瓦          /小时",
        "2 米每秒",
        "3吨公里",
        "20千瓦小时/吨",
        "发动机密封件",
    ],
)
def test_ambiguous_tokens_remain_uninterpreted(raw: str) -> None:
    """TC-039-NEG 不从型号、未知复合单位、不完整年月中截取提示。

    设备专业名词内的相邻字符也不能当作明确的敏感标签。
    """
    result = normalize(raw)
    assert result.text == raw and not result.hints and not result.warnings


@pytest.mark.parametrize(
    ("raw", "warning"),
    [
        ("2023-02-29 与 2024/13/20", "INVALID_DATE"),
        ("1900年02月29日", "INVALID_DATE"),
        ("待核对\ufffd", "ENCODING_LOSS"),
        ("编码 10\u200b20", "SUSPICIOUS_CONTROL"),
        ("编码 1\ufeff2", "SUSPICIOUS_CONTROL"),
        ("型号 \u202eABC", "SUSPICIOUS_CONTROL"),
        ("内部资料，仅限内部", "SENSITIVE_MARKER"),
        ("手机号：****", "SENSITIVE_MARKER"),
    ],
)
def test_review_warnings_do_not_supply_facts(raw: str, warning: str) -> None:
    """M13-EDGE 低质量与敏感标记只提示复核，不能擅自定级或猜测缺失字符。

    记录固定码并去重，展示调试对象时也不得包含原字段。
    """
    result = normalize(raw)
    assert result.warnings == (warning,)
    assert not result.hints and not result.rules and result.text == raw
    assert raw not in repr(result)


def test_large_values_and_hint_limits() -> None:
    """TC-039-NEG 长字段的提示数受控，超出上限仍保留日期错误。

    大量数字和空格均不得改写为数值，重复提示不会触发超限。
    """
    raw = "9" * 450_000 + " " * 450_000 + "千瓦"
    result = normalize(raw)
    assert result.text == raw and not result.hints
    dates = " ".join(f"2024/01/{day}" for day in range(1, 17))
    complete = normalize(dates + " 2024/01/01")
    assert len(complete.hints) == 16 and not complete.warnings
    overflow = normalize(dates + " 2024/01/17 2024/01/18 2024/02/31")
    assert overflow.hints == complete.hints
    assert overflow.warnings == ("HINT_LIMIT", "INVALID_DATE")


def test_normalized_result_does_not_expose_or_mutate_data() -> None:
    """TC-039-POS 验证字段摘要的不可变性与调试边界。

    规范化后的提示也可能包含业务日期，不能写到调试输出。
    """
    result = normalize("机密 2024年3月1日")
    assert "2024" not in repr(result)
    for attr in fields(result):
        with pytest.raises(FrozenInstanceError):
            setattr(result, attr.name, "更改")
