"""按章节和安全文字边界构建父子窗口。

先为同一标题下的连续段落确定可以分割的位置，再用同一组位置划分父、子窗口。
正文只引用清洗前已登记的块序号和清洗后的字符偏移，保留原字面和全部空白。
"""

import re
from array import array
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator
from itertools import pairwise

from industrial_ai.contracts.document import Block
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.chunking.planning import Group, Part, Strategy, Window, count

type _Check = Callable[[], None]
_CN = r"零〇一二三四五六七八九十百千万两壹贰叁肆伍陆柒捌玖拾佰仟"
_ARTICLE = rf"第[{_CN}\d]+[编篇章节条款项](?:之[{_CN}\d]+)?"
_SECTION = re.compile(_ARTICLE)
_LINE_SECTION = re.compile(rf"[^\S\r\n]*{_ARTICLE}")
# 优先匹配条款、日期及完整规格串。符号和尾随的单位是数值的一部分，
# 不允许在负号、版本点号、百分号、分母或指数之前切断。
_TERM = r"[a-zA-ZＡ-Ｚａ-ｚ\dµμΩ°℃℉²³%％‰㎡㎏ΦφØø]"
_JOIN = r"(?:[/.．／_:+±×·~～−‐‑–—－-]|(?<=\d)[,，](?=\d))"
_RUN = rf"{_TERM}+(?:{_JOIN}{_TERM}+)*"
_GAP = r"[ \t\u00a0\u3000]{0,8}"
_UNIT = (
    r"(?:千瓦小时|千瓦时|平方毫米|平方米|立方米|兆帕|千帕|摄氏度|毫克|千克|公斤|"
    r"千瓦|兆瓦|毫瓦|万吨|毫升|毫米|厘米|公里|千米|万元|亿元|小时|分钟|"
    r"克|吨|升|米|元|瓦|帕|度|秒|[a-zA-ZµμΩ℃℉°%％‰㎡㎏²³]{1,16}(?:\^?[23])?)"
)
_WORD = re.compile(
    rf"(?:{_ARTICLE}|[（(][{_CN}\d]+[）)]|[{_CN}\d]{{1,16}}、"
    rf"|\d{{1,4}}年(?:\d{{1,2}}月(?:\d{{1,2}}[日号])?)?"
    rf"|(?:GB(?:/T)?|ISO|IEC|DIN|ASTM|JB/T|HG/T)[ \t\u00a0]{{1,8}}(?=\d){_RUN}"
    rf"|(?:(?:[<>]=?|[≤≥≈]){_GAP})?(?:[+±−－\-￥¥$]{_GAP})?{_RUN}|[^\s])"
)
_DIMENSIONS = re.compile(rf"(?:{_GAP}(?:±|\+/-|×|～|~){_GAP}(?=\d){_RUN}){{1,4}}")
_QUANTITY = re.compile(rf"{_GAP}{_UNIT}(?:[/／·每]{_UNIT})*")
_CONTINUES = re.compile(rf"{_JOIN}?{_TERM}")
_SPACE = re.compile(r"\s+")
_BREAKS = frozenset("。；！？.!?;，、,：:")


def _units(text: str, limit: int, check: _Check) -> Iterator[tuple[int, int]]:
    """产生不可拆的原子结束位置与分割优先级。

    将空白附在前一个原子上，避免生成没有正文的切片。普通超长英文可按字符回退，
    带数字的编号或量值即便超出候选长度也不得截断。
    """
    first = 0
    next_check = 0
    while first < len(text):
        if first >= next_check:
            check()
            next_check = first + 2048
        word = _WORD.search(text, first)
        if word is None:
            return
        end = word.end()
        raw = word[0]
        numeric = any(c.isdecimal() for c in raw)
        if numeric and raw[-1].isdecimal():
            # 公差或多维尺寸常由排版空格隔开。只连接同一行上明确的运算符和数值，
            # 避免误吞下一条款、另一型号或不相关的正文。
            dimensions = _DIMENSIONS.match(text, end)
            if dimensions:
                end = dimensions.end()
            suffix = _QUANTITY.match(text, end)
            # 数值后紧邻的字母也可能是下一个型号的开头，例如 MV-001 BB-2020。
            # 如候选单位之后仍有连接符和编号，应交给下一个原子整体解析。
            if suffix and not _CONTINUES.match(text, suffix.end()):
                end = suffix.end()
        if not numeric and len(raw) > 1 and count(raw) > limit:
            for i in range(word.start() + 1, end):
                if i % 2048 == 0:
                    check()
                yield i, 0
        space = _SPACE.match(text, end)
        tail = space.end() if space else end
        # 保留整段换行和空行，代码缩进随下一行进入同一个原子。
        # 末尾空白仍归属于最后一个原子，避免多出空白切片。
        priority = 2 if text[end - 1] in _BREAKS else int(space is not None)
        if space:
            newline = max(space[0].rfind("\n"), space[0].rfind("\r"))
            if newline >= 0 and tail < len(text):
                tail = end + newline + 1
                priority = 3
        yield tail, priority
        first = tail


class _Section:
    """同一节的安全切点和累计字节计数。

    两个紧凑数组保存字符位置和累计预算。每个块之间留一个虚拟换行位置，
    既能计算拼接成本，又不会把合成换行当作原件的一部分。
    """

    def __init__(self, blocks: tuple[Block, ...], strategy: Strategy, check: _Check) -> None:
        """建立一次父子窗口共用的索引。

        长块在计算原子位置时检查取消，超出硬限制的单个原子明确失败。
        """
        self.blocks = blocks
        self.starts: list[int] = []
        self.offsets = array("I", [0])
        self.costs = array("I", [0])
        self.boundaries = array("I", [0])
        self.ranks = bytearray([0])
        self.check = check
        self.overlap = strategy.overlap_percent
        for block in blocks:
            if block.kind == "table" or not block.text.strip():
                raise DomainError(ErrorCode.DOC_CORRUPT, "缺少可切分的文字块")
            base = self.offsets[-1] + int(bool(self.starts))
            self.starts.append(base)
            previous = 0
            for end, priority in _units(block.text, strategy.child_tokens, check):
                size = count(block.text[previous:end])
                if size > strategy.hard_tokens:
                    raise DomainError(ErrorCode.DOC_LIMIT, "不可拆分的文字单元超限")
                join = int(previous == 0 and len(self.starts) > 1)
                self.costs.append(self.costs[-1] + join + size)
                self.offsets.append(base + end)
                self.ranks.append(priority)
                # Word 的手动换行仍属于同一个原始段落。只登记段内行首条款的
                # 原子切点，不能拆造新块或用子串搜索回填重复文字的偏移。
                if priority == 3 and block.kind != "code" and _LINE_SECTION.match(block.text, end):
                    self.boundaries.append(len(self.costs) - 1)
                previous = end
            self.ranks[-1] = 4
        self.boundaries.append(len(self.costs) - 1)

    def _base(self, start: int) -> int:
        """计算从某切点开始的新窗口的实际预算基线。

        只有窗口内部跨块才会插入换行，从段落起点开始时应扣除该字节。
        """
        return self.costs[start] + int(self.ranks[start] == 4)

    def _end(self, start: int, previous: int, stop: int, limit: int) -> int:
        """在预算内按段落、句末、空白、其他安全位置依次选点。

        仅在已占用足够预算时优先回退，防止孤立标题或一再只选中上次的重叠区。
        """
        base = self._base(start)
        index = bisect_right(self.costs, base + limit, previous + 1, stop + 1) - 1
        if index <= previous:
            return previous + 1
        if index == stop:
            return index
        best = index
        for i in range(index, previous, -1):
            if self.costs[i] - base < limit * 2 // 3:
                break
            if self.ranks[i] > self.ranks[best]:
                best = i
            if self.ranks[best] == 4:
                break
        return best

    def spans(self, left: int, right: int, limit: int) -> Iterator[tuple[int, int]]:
        """在指定父范围内向前推进，按候选比例选择安全重叠。

        跳过过大的前缀并保证下一个窗口至少含一个新原子。任何重叠都必须
        来自当前父块的真实区间，章节之间不借用对方的文字。
        """
        start = previous = left
        while previous < right:
            self.check()
            end = self._end(start, previous, right, limit)
            yield start, end
            if end == right:
                break
            target = min(limit, self.costs[end] - self._base(start)) * self.overlap // 100
            threshold = max(self.costs[end] - target, self.costs[end + 1] - limit)
            start = bisect_left(self.costs, threshold, start + 1, end + 1)
            # 代码重叠优先取完整原行，避免子块以半句表达式开头。
            if self.blocks[0].kind == "code":
                line = self.ranks.find(3, start, end)
                if line >= 0:
                    start = line
            start = min(start, end)
            previous = end

    def window(self, left: int, right: int) -> Window:
        """将窗口范围投影回原始段落，保持非连续块序号。

        仅在两个真实文字片段之间插入展示换行。块内的换行使用原文字面。
        """
        start, stop = self.offsets[left], self.offsets[right]
        parts: list[Part] = []
        index = bisect_right(self.starts, start + 1) - 1
        while index < len(self.blocks) and self.starts[index] < stop:
            block = self.blocks[index]
            base = self.starts[index]
            parts.append(
                Part(
                    order=block.order,
                    start=max(0, start - base),
                    end=min(len(block.text), stop - base),
                    separator="\n" if parts else "",
                )
            )
            index += 1
        return Window(parts=tuple(parts))


def text_groups(blocks: tuple[Block, ...], strategy: Strategy, check: _Check) -> Iterator[Group]:
    """依次构造章节内的父块和检索子块。

    新标题、标题路径变化、条款起点和代码边界都开启独立分区。父子切片
    共用同一批证据坐标，子窗口绝不超出其父范围。
    """
    check()
    if not blocks:
        raise DomainError(ErrorCode.DOC_CORRUPT, "没有可用文字块")
    left = 0
    for i in range(1, len(blocks) + 1):
        if i % 128 == 0:
            check()
        if i < len(blocks):
            cur = blocks[i]
            prior = blocks[i - 1]
            if (
                cur.kind not in ("heading", "code")
                and prior.kind != "code"
                and cur.headings == prior.headings
                and not _SECTION.match(cur.text.lstrip())
            ):
                continue
        section = _Section(blocks[left:i], strategy, check)
        for first, stop in pairwise(section.boundaries):
            for start, end in section.spans(first, stop, strategy.parent_tokens):
                children = tuple(
                    section.window(a, b)
                    for a, b in section.spans(start, end, strategy.child_tokens)
                )
                yield Group(parent=section.window(start, end), children=children)
        left = i
