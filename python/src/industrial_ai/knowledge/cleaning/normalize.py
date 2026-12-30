"""对单一字段实施有界、可复现的文字清洗。

日期和单位只提供检索提示，原有数字、符号、大小写及量纲保持不变。
规则只读取当前输入，不查网络、系统时间、地区设置或外部词典。
"""

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

type Hint = tuple[Literal["DATE", "UNIT"], str]

_EDGES = " \t\u00a0\u3000"
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
_SENSITIVE = re.compile(
    r"(?<!\w)(?:绝密|机密)|(?:商业|企业|公司|技术)机密|仅限内部|严禁外传|不得外传|内部资料|"
    r"(?:身份证号(?:码)?|手机号码?|银行卡号)[ \t]{0,8}[:：][ \t]{0,8}[0-9*]{4}"
)
_MAX_HINTS = 16

# 只允许无倍率变化的同义写法。区分 MW 与 mW，禁止猜测大小写、货币或时区。
# 复合单位须整体命中，不能把未知的分母省略后输出另一种量纲。
_UNITS = {
    "kg": ("公斤", "千克"),
    "g": ("克",),
    "mg": ("毫克",),
    "t": ("吨",),
    "km": ("千米", "公里"),
    "m": ("米",),
    "mm": ("毫米",),
    "cm": ("厘米",),
    "m²": ("平方米", "平米", "㎡", "m2"),
    "m³": ("立方米", "m3"),
    "m³/h": ("立方米/小时", "m3/h"),
    "L": ("升",),
    "kW": ("千瓦",),
    "kWh": ("千瓦时", "千瓦小时"),
    "MW": ("兆瓦",),
    "mW": ("毫瓦",),
    "W": ("瓦",),
    "MPa": ("兆帕",),
    "kPa": ("千帕",),
    "Pa": ("帕",),
    "°C": ("摄氏度", "℃"),
    "%": ("％",),
}
_ALIAS = {alias: name for name, synonyms in _UNITS.items() for alias in (name, *synonyms)}
_NAMES = "|".join(map(re.escape, sorted(_ALIAS, key=lambda key: -len(key))))

# 匹配完整年月日或明确的量值。限制位数、间隔和左右邻接，避免将编号、
# 固件版本和未知复合单位截作日期或计量提示。所有重复项都有显式长度界。
_TOKEN = re.compile(
    r"(?<![A-Za-z0-9０-９_./+−-])(?:"
    r"(?P<year>[0-9]{4})(?:"
    r"年(?P<cn_month>[0-9]{1,2})月(?P<cn_day>[0-9]{1,2})日"
    r"|(?P<sep>[-/])(?P<month>[0-9]{1,2})(?P=sep)(?P<day>[0-9]{1,2})"
    r")(?![A-Za-z0-9０-９_./-])"
    r"|[+−-]?[0-9０-９]{1,24}(?:[.．][0-9０-９]{1,24})?"
    rf"[{_EDGES}]{{0,8}}(?P<unit>{_NAMES})"
    r"(?=$|[\s，。、,;：；:!?？！)）\]】》>]|\.(?=\s|$))"
    rf"(?![{_EDGES}]{{9}}|[{_EDGES}]{{0,8}}[/／·*×^每])"
    r")"
)


@dataclass(frozen=True, slots=True)
class Normalized:
    """保存字段的处理结果与可审计的规则编号。

    文字与提示可能含敏感信息，禁止由调试表示直接输出。
    """

    text: str = field(repr=False)
    rules: tuple[str, ...]
    hints: tuple[Hint, ...] = field(repr=False)
    warnings: tuple[str, ...]


def _hints(text: str, warnings: list[str]) -> tuple[Hint, ...]:
    """只返回有原文字面依据的日期和单位。

    保留首见顺序。超过提示上限后仍须检查后续日期，不允许截断掩盖异常。
    """
    if text in _ALIAS:
        return (("UNIT", _ALIAS[text]),)

    seen: dict[Hint, None] = {}
    hint: Hint
    for match in _TOKEN.finditer(text):
        if match["unit"] is not None:
            hint = ("UNIT", _ALIAS[match["unit"]])
        else:
            try:
                day = date(
                    int(match["year"]),
                    int(match["month"] or match["cn_month"]),
                    int(match["day"] or match["cn_day"]),
                )
            except ValueError:
                if "INVALID_DATE" not in warnings:
                    warnings.append("INVALID_DATE")
                continue
            hint = ("DATE", day.isoformat())
        if len(seen) < _MAX_HINTS:
            seen[hint] = None
        elif hint not in seen and "HINT_LIMIT" not in warnings:
            warnings.append("HINT_LIMIT")
    return tuple(seen)


def original_offsets(value: str, cleaned: str) -> tuple[int, ...]:
    """将已清洗字段的字符边界映射到解析原文，右边界不包含在内。

    和 m13.1 规则一致，替换控制符不会改变长度，CRLF 合并跨两个原字符。
    只为实际改变的文本建立映射，拒绝靠搜索重复字串猜测位置。
    """
    if value == cleaned:
        return ()
    layout = _CONTROL.sub(" ", value.replace("\r\n", "\n").replace("\r", "\n"))
    left = layout.lstrip(_EDGES + "\ufeff")
    if left.rstrip(_EDGES) != cleaned:
        raise ValueError("无法按原版规则定位清洗字段")
    # 可去除的前导字符不含换行，因此起点在两种坐标系中相同。
    index = len(layout) - len(left)
    offsets = [index]
    for _ in cleaned:
        index += 2 if value.startswith("\r\n", index) else 1
        offsets.append(index)
    return tuple(offsets)


def normalize(value: str, *, literal: bool = False) -> Normalized:
    """按固定顺序处理排版字符，返回清洗结果及复核提示。

    字面量模式用于代码和公式，禁止任何改写或提取。敏感标记只提示复核，
    不推断安全分级，也不改变目录的访问控制或扫描结论。
    """
    text = value
    rules: list[str] = []
    warnings: list[str] = []
    control = _CONTROL.search(text)
    if not literal:
        if "\r" in text:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            rules.append("NORMALIZE_NEWLINES")
        # 不直接删除夹在两个数字之间的控制符，否则会凭空拼出一个新数值。
        # 保留字段内部的空白宽度与行界，禁止全角折叠或兼容字符归一化。
        if control:
            text = _CONTROL.sub(" ", text)
            rules.append("REPLACE_CONTROL")
        left = text.lstrip(_EDGES + "\ufeff")
        prefix = text[: len(text) - len(left)]
        text = left.rstrip(_EDGES)
        if "\ufeff" in prefix:
            rules.append("STRIP_BOM")
        if len(text) < len(left) or prefix.strip("\ufeff"):
            rules.append("TRIM_EDGES")
    if control or _INVISIBLE.search(text):
        warnings.append("SUSPICIOUS_CONTROL")
    if "\ufffd" in text:
        warnings.append("ENCODING_LOSS")
    if _SENSITIVE.search(text):
        warnings.append("SENSITIVE_MARKER")
    hints = () if literal else _hints(text, warnings)
    return Normalized(text, tuple(rules), hints, tuple(warnings))
