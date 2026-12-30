"""对已获授权的工业问答引句做数字、单位和编号的字面核对。

引文边界与断言共用一套分词规则。只保留原字符，不解析浮点数、不换算单位，
通过核对也不表示该数值归属的对象、条件或结论已获语义支持。
"""

import re
from collections.abc import Iterator
from unicodedata import category

from industrial_ai.contracts.errors import DomainError, ErrorCode

# 沿用检索和切片对原始精度、全半角、大小写的区分。空白限于同一行，
# 换行可能跨越表格行或独立条款，不把下一行的单位接到上一行的数值后。
_SPACE = r"[ \t\u00a0\u2009\u202f\u3000]"
_GAP = _SPACE + "*+"
_HAN = "零〇一二三四五六七八九十百千万亿两壹贰叁肆伍陆柒捌玖拾佰仟"
_LETTERS = r"a-zA-ZＡ-Ｚａ-ｚµμΩΦφØøΔδ"
_SYMBOLS = r"°℃℉%％‰‱㎡㎏㎜㎝㎞㎟㎠㎥㎖㎎㎐㎑㎒㎓㎩㎪㎫㎬²³¹⁰⁴-⁹⁺⁻"
_CHARS = rf"[{_LETTERS}{_SYMBOLS}\d]"
_JOIN = (
    r"(?:[._/．／·⋅+＋±×~～−‐‑–—－-]|(?<=\d)[:：∶,，](?=\d)"
    r"|(?<=\d)[ \u00a0\u2009\u202f]++(?=\d{3}(?!\d)))"
)
_WORD = rf"(?:[.．](?=\d))?{_CHARS}++(?:{_JOIN}{_CHARS}++)*+"
_DATE_PART = rf"[\d{_HAN}]{{1,4}}{_GAP}"
_DATE = (
    rf"(?:{_DATE_PART}年(?:{_GAP}{_DATE_PART}月(?:{_GAP}{_DATE_PART}[日号])?)?"
    rf"|{_DATE_PART}月{_GAP}{_DATE_PART}[日号]"
    rf"|{_DATE_PART}时{_GAP}{_DATE_PART}分(?:{_GAP}{_DATE_PART}秒)?)"
)
_COMPARE = (
    r"(?:[<>＜＞!]=?|[≤≥≧≦≈≠]|不小于|不大于|不低于|不高于|不超过|"
    r"大于等于|小于等于|大于|小于|超过|高于|低于|至少|至多)"
)
_PREFIX = (
    rf"(?:{_COMPARE}{_GAP})?(?:(?:\+/-|[+＋±−‐‑–—－正负¥￥$-]){_GAP})?"
    rf"(?:(?:百分之|千分之|万分之|第){_GAP})?"
)
_STANDARD = rf"(?:GB(?:/T)?|ISO|IEC|DIN|ASTM|JB/T|HG/T){_GAP}(?=\d)"
_HEAD = re.compile(
    rf"{_PREFIX}(?:(?P<date>{_DATE})|(?P<han>[{_HAN}]++(?:点[{_HAN}]++)?)"
    rf"|(?:{_STANDARD})?{_WORD})"
)

# 拉丁量纲保留原样，避免把未知符号或设备后缀截作已知单位。中文量纲按长词
# 优先，仅接受显式字面。数字后的型号或日期不能作为前一数量的独立单位。
_CHINESE = (
    r"(?:千瓦小时|千瓦时|瓦时|摄氏度|华氏度|个百分点|百分比|个月|"
    r"(?:平方|立方)?(?:(?:千|分|厘|毫|微|纳)?米|英寸|英尺|公里|公分)|"
    r"平米|英里|毫巴|巴|标准大气压|公斤力|千克力|"
    r"(?:千|毫|微|纳)?克|公斤|斤|万吨|吨|毫升|微升|升|"
    r"(?:吉|兆|千|毫|微)?(?:帕斯卡|帕|焦耳|瓦|安时|安培|安|伏特|伏|赫兹|欧姆|"
    r"牛顿米|牛米|牛顿|牛|焦)|度|小时|分钟|毫秒|微秒|纳秒|年|月|日|天|周|时|分|秒|"
    r"人民币|美元|万元|亿元|元|万|亿|台班|台|班|套|件|个|次|人次|人|"
    r"组|根|批|倍|转|瓶|包|箱|张|桶|"
    r"编|篇|章|节|条|款|项|号|级)"
)
_LATIN = (
    rf"(?![xX]{_GAP}\d)(?:°{_GAP}[CF]|tCO2e|[{_LETTERS}{_SYMBOLS}]++)"
    rf"(?:\^?[23])?(?![{_LETTERS}\d]|[-_]\d)"
)
_FACTOR = rf"(?:(?:万亿|千万|百万|万|亿)?{_CHINESE}(?:[²³]|\^[23])?|{_LATIN})"
_PRODUCT = rf"{_FACTOR}(?:{_GAP}[/／·⋅*×每]{_GAP}{_FACTOR})*+"
_BRACKET = rf"[（(]{_GAP}{_PRODUCT}{_GAP}[）)]"
_UNIT = re.compile(rf"{_GAP}(?:{_BRACKET}|{_PRODUCT})")
_BASIS = re.compile(rf"{_GAP}{_BRACKET}")
_LINK = re.compile(rf"{_GAP}(?P<op>\+/-|[±~～×xX*至到比∶:：/／·⋅每^+＋−‐‑–—－-]){_GAP}")
_DEGREES = re.compile(rf"{_GAP}[CF]")
_SPACES = re.compile(_SPACE + "++")
_HAN_PAIR = re.compile(rf"{_GAP}[至到比∶:：~～×±−–—-]{_GAP}[{_HAN}\d]")
_DIMENSION = re.compile(rf"[xX]{_GAP}\d")
_MULTIPLIER = re.compile(
    rf"(?<=[{_LETTERS}²³]){_SPACE}++(?:[kcmµμn]?m|s|h|K|A|V|N|Pa|mol)"
    rf"(?:[²³]|\^?[23])?(?![{_LETTERS}\d])"
)


def _invalid() -> DomainError:
    """返回固定的脱敏错误。

    调用方只接收稳定分类，不回显未核实的数值、来源或模型断言。
    """
    return DomainError(ErrorCode.CITATION_INVALID, "引文未完整支持断言中的数字、单位或编号")


def _end(text: str, match: re.Match[str], *, linked: bool = False) -> int | None:
    """取得一段数字或规格及其紧邻量纲的结束位置。

    普通英文单词和中文叙述中的单个数词不单独充当数字证据。
    对明确的日期、百分数、序号及中文量值保留原有写法。
    """
    end = match.end()
    if match["date"] is not None:
        return end
    han = match["han"]
    if han is None and not any(c.isdecimal() for c in match[0]):
        return None
    if _DIMENSION.match(text, end - 1):
        # “10x 20”的 x 已被前面的连续规格串读入，交还给尺寸连接符处理。
        return end - 1
    if text[end - 1] == "°" and (scale := _DEGREES.match(text, end)):
        return scale.end()
    if han is not None or text[end - 1].isdecimal():
        unit = _UNIT.match(text, end)
        if unit is not None:
            if text[match.start() : unit.end()] == "零件":
                return None
            return unit.end()
    if not linked and han is not None and len(han) == 1 and match[0] == han:
        # 中文范围的首项常省略量纲，例如“三至五台”。首尾必须共同核对，
        # 同时避免把“一般”“同一”等普通说明中的单字当作独立数值。
        leading = text[match.start() - 1] if match.start() else ""
        if (
            len(text) > 1
            and not (leading and leading in "为共达有是约至到比∶:：~～×±−–—-")
            and not _HAN_PAIR.match(text, end)
        ):
            return None
    return end


def _spans(text: str) -> Iterator[tuple[int, int]]:
    """按原始字符偏移扫描不可拆的量值、规格、型号和日期。

    连接符两侧可以带排版空格。范围、比例、公差、尺寸和复合量纲始终作为
    一个整体，防止不同来源各给出半个条件也能通过核验。
    """
    cursor = 0
    while head := _HEAD.search(text, cursor):
        end = _end(text, head)
        if end is None:
            cursor = head.end()
            continue
        while True:
            # 表压 MPa(g)、绝压 MPa(a) 和百分数的质量或体积基准不能省掉。
            if basis := _BASIS.match(text, end):
                end = basis.end()
                continue
            # N m、Pa s 等写法用空格表示单位乘积，不能只核对首个量纲。
            if factor := _MULTIPLIER.match(text, end):
                end = factor.end()
                continue
            link = _LINK.match(text, end)
            if link is None:
                break
            following = _HEAD.match(text, link.end())
            stop = _end(text, following, linked=True) if following else None
            if stop is None and link["op"] in "/／·⋅*×每":
                denominator = _UNIT.match(text, link.end())
                if denominator is not None:
                    stop = denominator.end()
            if stop is None:
                break
            end = stop
        yield head.start(), end
        cursor = end


def _spacing(match: re.Match[str]) -> str:
    """保留具有数量或量纲意义的间隔。

    千位分隔和独立量纲之间的空格不能消掉，否则 m s 会被误认为 ms。
    """
    left, right = match.string[match.start() - 1], match.string[match.end()]
    if (left.isdecimal() and right.isdecimal()) or (left.isalpha() and right.isalpha()):
        return match[0]
    return ""


def _literals(text: str) -> Iterator[str]:
    """只消除已识别量值内部的横向排版空格。

    数字之间保留千位分隔空格，不先压缩全文，避免凭空合并两列独立数字。
    """
    for start, end in _spans(text):
        yield _SPACES.sub(_spacing, text[start:end])


def _require_text(value: str) -> None:
    """拒绝空白或可隐藏数字边界的无效字符。

    控制符、零宽字符、方向控制及代理码不能作为拆开数字的分隔符。
    """
    if (
        type(value) is not str
        or not value.strip()
        or any(category(c) in {"Cc", "Cf", "Cs"} and c not in "\t\r\n" for c in value)
    ):
        raise _invalid()


def require_quote_boundaries(text: str, start: int, end: int) -> None:
    """确认左闭右开引文没有截断原文量值或型号。

    调用方必须另行验证原文版本、权限、摘要和所引字面。偏移按字符计数，
    不得先裁掉符号、单位或小数再将裁剪结果交给数字核验。
    """
    if (
        type(text) is not str
        or type(start) is not int
        or type(end) is not int
        or not 0 <= start < end <= len(text)
    ):
        raise _invalid()
    _require_text(text)
    if not text[start:end].strip():
        raise _invalid()
    for left, right in _spans(text):
        if left >= end:
            break
        if left < start < right or left < end < right:
            raise _invalid()


def require_quantities(claim: str, quotes: tuple[str, ...]) -> None:
    """要求断言中的每个完整量值都在至少一条已核验引句内原样出现。

    每条引句独立分词，绝不拼接不同引句中的值、量纲或范围端点。
    这里只核对字面，数值归属、冲突和语义支持仍由后续核验决定。
    """
    _require_text(claim)
    if type(quotes) is not tuple or not quotes:
        raise _invalid()
    missing = set(_literals(claim))
    for quote in quotes:
        _require_text(quote)
        missing.difference_update(_literals(quote))
    if missing:
        raise _invalid()
