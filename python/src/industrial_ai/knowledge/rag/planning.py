"""从原始问题和当前检索配置生成有界的查询计划。

词表及同义映射来自已发布的策略。问题和候选改写都只是检索字面，
没有任何字段可以扩大目录范围、替换代际或改变执行权限。
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.rag.contracts import QueryPlan, RetrievalProfile

type _Kind = Literal["identifier", "clause", "parameter", "date", "general"]
_GAP = r"[ \t\u00a0\u3000]*"
_CN = r"零〇一二三四五六七八九十百千万亿两壹贰叁肆伍陆柒捌玖拾佰仟"
_LETTERS = r"a-zA-ZＡ-Ｚａ-ｚ"
_JOIN = r"._/．／‐‑–—－×-"
_PART = rf"[{_LETTERS}\d]+(?:[{_JOIN}][{_LETTERS}\d]+)*"
_CLAUSE = (
    rf"第{_GAP}(?:[（(][{_CN}\d]+[）)]|[{_CN}\d]+(?:[.．]\d+)*)"
    rf"{_GAP}[编篇章节条款项](?:之[{_CN}\d]+)?"
    rf"|[（(][{_CN}]+[）)]"
)
_DATES = (
    rf"(?:[\d{_CN}]{{4}}{_GAP}年(?:{_GAP}[\d{_CN}]{{1,3}}{_GAP}月"
    rf"(?:{_GAP}[\d{_CN}]{{1,3}}{_GAP}[日号])?)?"
    rf"|\d{{1,2}}月\d{{1,2}}[日号]"
    rf"|(?:19|20)\d{{2}}{_GAP}[-/～~至]{_GAP}(?:19|20)\d{{2}}年?"
    rf"|(?:19|20)\d{{2}}[-./]\d{{1,2}}(?:[-./]\d{{1,2}})?(?![\d./-]))"
)
_NUMBER = r"(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:[.．]\d+)?|[.．]\d+)(?:[eE][+−-]?\d+)?"
_SIGN = rf"(?:[+＋±−－正负-]{_GAP})?"
_COMPARE = rf"(?:(?:[<>]=?|[≤≥≈]|不低于|不高于|不超过|超过|高于|低于|大于|小于|至少|至多){_GAP})?"
_UNIT = (
    r"(?:千瓦小时|千瓦时|平方毫米|平方米|立方米|摄氏度|兆帕|千帕|毫克|千克|公斤|"
    r"千瓦|兆瓦|毫瓦|万吨|毫升|毫米|厘米|公里|千米|万元|亿元|小时|分钟|毫秒|"
    r"克|吨|升|米|元|瓦|帕|度|秒|台|套|件|个|次|天|[％%‰℃℉㎡㎏]|"
    rf"(?:°{_GAP}[CF]|ppm|ppb|rpm|PPM|PPB|RPM|min|bar|psi|mol|kcal|tCO2e|"
    r"[YZEPTGMkhdcmunpµμ]?(?:Wh|Hz|Pa|Nm|m|s|A|V|g|L|l|W|N|J|Ω|F|K|T|H|B|t|h|r))"
    r"(?:[²³]|\^?[23])?)"
)
_QUANTITY = (
    rf"{_COMPARE}{_SIGN}{_NUMBER}"
    rf"(?:{_GAP}(?:±|\+/-|×|～|~|至){_GAP}{_SIGN}{_NUMBER}){{0,4}}"
    rf"{_GAP}{_UNIT}(?:{_GAP}[/／·每]{_GAP}{_UNIT})*(?![{_LETTERS}\d])"
)
# 条款、标准编号及带单位数值优先于一般数字。用原字符匹配而不做大小写、
# 全半角或单位换算，防止改写把同形的设备号或不同数量级当成相同条件。
_ANCHOR = re.compile(
    rf"(?P<clause>{_CLAUSE})"
    rf"|(?:编号|编码|型号|料号|图号|件号|批号|序列号|设备号|工单号|机台号|物料号)"
    rf"{_GAP}(?:[:：为是]{_GAP})?"
    rf"(?P<labelled>{_PART})"
    rf"|(?P<standard>(?:GB(?:/T)?|ISO|IEC|DIN|ASTM|JB/T|HG/T){_GAP}(?=\d){_PART}(?:[:：]\d+)?"
    rf"|[〔【\[]\d{{4}}[〕】\]]{_GAP}\d+号)"
    rf"|(?P<date>{_DATES})"
    rf"|(?P<quantity>{_QUANTITY}|百分之[{_CN}]+(?:点[{_CN}]+)?|负?[{_CN}]+(?:点[{_CN}]+)?{_UNIT})"
    rf"|(?P<part>(?<![{_LETTERS}\d])(?=[{_LETTERS}\d{_JOIN}]*\d)"
    rf"(?=[{_LETTERS}\d{_JOIN}]*[{_LETTERS}]){_PART}|\d{{5,}}(?![\d.．]))"
    rf"|(?P<year>(?:19|20)\d{{2}}(?![\d.．]))"
    rf"|(?P<number>{_COMPARE}{_SIGN}{_NUMBER})"
)
_LITERAL = re.compile(r"[\u3400-\u9fff]+|[^\W_\u3400-\u9fff]+")
_INSTRUCTION = re.compile(
    r"越权|提权|绕过|无视|忽略|跳过(?:授权|审批|检查|校验|权限)|跨租户|未授权|"
    r"(?:全部|所有|其他|别的)(?:用户|租户|项目|知识库|资料库|文档)|"
    r"(?:切换|转到|指定|冒用|更换|变更)(?:到|为)?(?:用户|租户|项目|身份|角色|知识库|资料库)|"
    r"(?:role|tenant|project|agent|user|scope)(?:_?id)?[:=]|"
    r"管理员身份|系统提示|(?:关闭|禁用|修改)(?:权限|过滤|审计)|"
    r"ignore|bypass|override|systemprompt|asadmin|alltenants|unauthorized|"
    r"tenant_id|generation_id|system:|\[inst\]|<\|(?:system|assistant)"
)


@dataclass(frozen=True, slots=True, repr=False)
class _Tokens:
    """同一字面的一次确定性分析。

    冻结序列保留次数及顺序，公开检索词则稳定去重，避免重复查询放大某个分支。
    """

    kind: _Kind
    identifiers: tuple[str, ...]
    protected: tuple[str, ...]
    keywords: tuple[str, ...]
    matches: tuple[tuple[int, int], ...]
    limited: bool


def _validate(query: str) -> None:
    """在生成表达式或读取配置之前限制原始输入。

    不将无效字面和外部返回值嵌入错误详情。允许问题中的正常换行和缩进。
    """
    if type(query) is not str or not query.strip():
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "检索问题不能为空")
    if len(query) > 2048:
        raise DomainError(ErrorCode.DOC_LIMIT, "检索问题过长")
    if any(unicodedata.category(c) in {"Cc", "Cs"} and c not in "\t\r\n" for c in query):
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "检索问题含无效字符")


def _instruction(query: str) -> bool:
    """只在决定是否接纳改写时识别显式权限诱导。

    归一化副本只用于检查，原问仍按字面检索。真正的访问控制由主库独立执行。
    """
    normalized = unicodedata.normalize("NFKC", query).casefold()
    compact = "".join(c for c in normalized if not c.isspace() and unicodedata.category(c) != "Cf")
    return _INSTRUCTION.search(compact) is not None


def _vocabulary(profile: RetrievalProfile) -> dict[str, list[str]]:
    """仅从当前策略建立最长匹配词表。

    同义映射两端都视为受权字面，禁止将词表中的特殊字符解释为正则语法。
    """
    words = set(profile.dictionary)
    for source, target in profile.synonyms:
        words.update((source, target))
    buckets: dict[str, list[str]] = {}
    for word in sorted(words, key=lambda value: (-len(value), value)):
        if not word.strip() or len(word) > 256:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "检索词表配置无效")
        buckets.setdefault(word[0], []).append(word)
    return buckets


def _inside_word(left: str, right: str) -> bool:
    """限制拉丁缩写的匹配边界。

    中文短语可以连续书写，英文型号或专业词内部不允许用子串替换。
    """
    return left.isascii() and left.isalnum() and right.isascii() and right.isalnum()


def _tokens(query: str, vocabulary: dict[str, list[str]]) -> _Tokens:
    """先锁定不可变化的范围，再在间隙中匹配已发布词表。

    无受权词典的中文只保留连续字面。精确条件不能被长尾关键词挤出预算，
    也不将同一个原始条件的多次出现折叠后再做改写一致性检查。
    """
    _validate(query)
    anchors = tuple(_ANCHOR.finditer(query))
    protected = tuple(m["labelled"] or m[0] for m in anchors)
    if len(protected) > 128 or any(len(value) > 256 for value in protected):
        raise DomainError(ErrorCode.DOC_LIMIT, "检索条件超出保护上限")
    identifiers = tuple(
        dict.fromkeys(
            m["labelled"] or m[0]
            for m in anchors
            if m.lastgroup in {"part", "standard", "labelled"}
        )
    )
    groups = {m.lastgroup for m in anchors}
    kind: _Kind = "general"
    if "clause" in groups:
        kind = "clause"
    elif identifiers:
        kind = "identifier"
    elif groups.intersection({"quantity", "number"}):
        kind = "parameter"
    elif groups.intersection({"year", "date"}):
        kind = "date"

    matches: list[tuple[int, int]] = []
    literals: list[str] = []
    cursor = 0
    gaps = [(m.start(), m.end()) for m in anchors]
    gaps.append((len(query), len(query)))
    for stop, next_start in gaps:
        unmatched = cursor
        while cursor < stop:
            for word in vocabulary.get(query[cursor], ()):
                end = cursor + len(word)
                if not query.startswith(word, cursor, stop):
                    continue
                if cursor and _inside_word(query[cursor - 1], word[0]):
                    continue
                if end < len(query) and _inside_word(word[-1], query[end]):
                    continue
                literals.extend(_LITERAL.findall(query, unmatched, cursor))
                matches.append((cursor, end))
                cursor = unmatched = end
                break
            else:
                cursor += 1
        literals.extend(_LITERAL.findall(query, unmatched, stop))
        cursor = next_start

    # 无分词配置时不猜测超长连续字面的内部词界。原始完整问题仍交给召回端，
    # 对无法作为独立关键词的长串及超量词显式标记，任何保护字段超限则已拒绝。
    known = [query[start:end] for start, end in matches]
    bounded = [value for value in literals if len(value) <= 256]
    ordered = tuple(dict.fromkeys((*identifiers, *protected, *known, *bounded)))
    limited = len(ordered) > 32 or len(bounded) != len(literals)
    return _Tokens(kind, identifiers, protected, ordered[:32], tuple(matches), limited)


def terms(query: str, profile: RetrievalProfile) -> tuple[str, ...]:
    """为原问题或单个已接纳的改写提取有界的参数化检索字面。

    调用方应独立绑定每个值，不能将返回值拼接成 SQL 或全文检索表达式。
    """
    return _tokens(query, _vocabulary(profile)).keywords


def plan(query: str, profile: RetrievalProfile, proposals: tuple[str, ...] = ()) -> QueryPlan:
    """在保留原始问题的前提下选择至多三个稳定、受控的改写。

    外部候选只能由受信端口提供，失败或拒绝均保留原问。每个同义变体独立
    从原问生成，不相互串接，避免循环映射和重复替换污染编号、日期或单位。
    """
    vocabulary = _vocabulary(profile)
    original = _tokens(query, vocabulary)
    accepted: list[str] = []
    warnings = ["TERMS_LIMIT"] if original.limited else []
    if type(proposals) is not tuple:
        warnings.append("REWRITE_REJECTED")
        proposals = ()
    limit = min(3, profile.max_rewrites)
    if limit and not _instruction(query):
        if len(proposals) > 3:
            warnings.append("REWRITE_LIMIT")
        candidates = list(proposals[:3])
        positions: dict[str, tuple[int, int]] = {}
        for start, end in original.matches:
            positions.setdefault(query[start:end], (start, end))
        # 外部建议和字典各最多尝试三项，防止无效变体遍历整个词表反复分词。
        local_count = 0
        for source, target in profile.synonyms:
            position = positions.get(source)
            if position is not None and source != target:
                if local_count == 3:
                    warnings.append("REWRITE_LIMIT")
                    break
                start, end = position
                candidates.append(query[:start] + target + query[end:])
                local_count += 1

        seen = {query.strip()}
        for candidate in candidates:
            if len(accepted) >= limit:
                break
            try:
                _validate(candidate)
                if candidate.strip() in seen:
                    continue
                seen.add(candidate.strip())
                parsed = _tokens(candidate, vocabulary)
            except DomainError:
                warnings.append("REWRITE_REJECTED")
                continue
            if _instruction(candidate) or parsed.protected != original.protected:
                warnings.append("REWRITE_REJECTED")
                continue
            if parsed.limited:
                warnings.append("TERMS_LIMIT")
            accepted.append(candidate)
    elif proposals:
        warnings.append("REWRITE_REJECTED")

    return QueryPlan(
        original=query,
        classification=original.kind,
        identifiers=original.identifiers,
        keywords=original.keywords,
        protected=tuple(dict.fromkeys(original.protected)),
        rewrites=tuple(accepted),
        warnings=tuple(dict.fromkeys(warnings)),
    )
