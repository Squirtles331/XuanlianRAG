"""逻辑表按物理页、表头和完整行组生成父子窗口。

只复用原始块和单元格序号，不填补稀疏区域、不改写缓存或推算合并格。
表头、显式单位行及重叠行均有来源，且计入窗口上限。
"""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from itertools import groupby

from industrial_ai.contracts.document import Block
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.chunking.contracts import MAX_SPANS, MAX_TEXT_BYTES, MAX_WINDOW_PARTS
from industrial_ai.knowledge.chunking.planning import (
    Group,
    Part,
    Strategy,
    Window,
    cell_text,
    count,
)

type _Check = Callable[[], None]

# “单位”也可能指企业或部门。分列书写时只认可明确的计量符号和名称，
# 不识别的标签保留在原数据行，避免把企业名复制到每个窗口。
_MEASURE = re.compile(
    r"(?:[µμnumcdkMGT]?(?:m(?:\^?[23]|[²³])?|g|W(?:·?h)?|Pa|Hz|V|A|N|J|L|s|Ω)|"
    r"h|min|rpm|°C|°F|[℃℉%％‰㎡㎏]|千瓦小时|千瓦时|[千兆毫]?瓦|[千兆]?帕|"
    r"平方毫米|平方米|立方米|摄氏度|[毫千]?克|公斤|万吨|吨|毫?升|毫米|厘米|"
    r"公里|千米|米|万元|亿元|元|小时|分钟|秒|件|台|套|个|人|度)"
)


def _is_unit_row(values: list[str]) -> bool:
    """识别显式说明和分列单位行，不根据数值或相邻列推算量纲。

    空格仍由实际切片计划保存。这里使用非空值判断行的用途。
    """
    if not values:
        return False
    label, separator, inline = values[0].replace("：", ":", 1).partition(":")
    if label.strip() not in {"单位", "计量单位"}:
        return False
    if separator and inline.strip():
        return True
    units = values[1:]
    if label.strip() == "计量单位":
        return bool(units)
    return bool(units) and all(
        _MEASURE.fullmatch(part.strip()) for unit in units for part in re.split(r"[/／每]", unit)
    )


@dataclass(frozen=True, slots=True)
class _Band:
    """一组不能在窗口中拆开的字段。

    每格预留一个字节的制表符或换行符，窗口首格实际不输出前缀。
    """

    parts: tuple[Part, ...]
    cost: int


@dataclass(frozen=True, slots=True)
class _Row(_Band):
    """实际存在的表格行及其合并边界。

    stop 是本行中所有纵向合并的最大行号上界，不展开覆盖区域。
    """

    number: int
    stop: int
    header: bool
    unit: bool
    visible: bool
    labels: tuple[tuple[int, int, int, str], ...]


def _rows(block: Block, check: _Check) -> list[_Row]:
    """按行列排序展示，同时保存解析器分配的真实单元格下标。

    显式单位说明只作为表头的附属行，不能依据空格、列数或数值猜测单位。
    """
    cells = sorted(enumerate(block.cells, 1), key=lambda pair: (pair[1].row, pair[1].column))
    rows = []
    processed = 0
    for number, items in groupby(cells, key=lambda pair: pair[1].row):
        parts: list[Part] = []
        cost = 0
        stop = number + 1
        header = False
        values = []
        fields = []
        for index, cell in items:
            if processed % 256 == 0:
                check()
            processed += 1
            value = cell_text(cell)
            if stripped := value.strip():
                values.append(stripped)
            stop = max(stop, number + cell.row_span)
            header = header or cell.header
            cost += count(value) + 1
            parts.append(Part(order=block.order, cell=index, separator="\t" if parts else "\n"))
            fields.append((cell.column, cell.col_span, cell.row_span, value))
        rows.append(
            _Row(
                tuple(parts),
                cost,
                number,
                stop,
                header and bool(values),
                not header and _is_unit_row(values),
                bool(values),
                tuple(fields) if header else (),
            )
        )
    if not any(row.visible for row in rows) and not block.text.strip():
        raise DomainError(ErrorCode.DOC_CORRUPT, "物理表没有可用字段")
    return rows


def _join(rows: list[_Row]) -> _Band:
    """合并已选中的整行，不改变任何字段位置。

    分隔符已在行内预留，空格仍有独立引用。
    """
    return _Band(tuple(part for row in rows for part in row.parts), sum(r.cost for r in rows))


def _bands(rows: list[_Row], stop: int, check: _Check) -> list[_Band]:
    """传递合并相交的纵向跨度，并把全空行附在相邻有效组。

    一个纵向合并可能经下方新锚点延伸到更多行，只扫描已存在的行。
    遇到空行不生成单独的检索窗口，仍保留所有实际空格的引用。
    """
    result = []
    start = 0
    visible = False
    for i, row in enumerate(rows):
        if i % 256 == 0:
            check()
        stop = max(stop, row.stop)
        visible = visible or row.visible
        if i + 1 < len(rows) and rows[i + 1].number < stop:
            continue
        if visible:
            result.append(_join(rows[start : i + 1]))
            start = i + 1
            visible = False
    if start < len(rows):
        blanks = _join(rows[start:])
        if result:
            last = result.pop()
            blanks = _Band(last.parts + blanks.parts, last.cost + blanks.cost)
        result.append(blanks)
    return result


def _repeat(row: _Row) -> _Row:
    """保留继承表头或单位时使用的原始格号。

    同一页也可能改用新单位或重列标题，不能仅通过页号判断是否为新增字段。
    """
    if row.parts[0].repeated:
        return row
    return replace(row, parts=tuple(replace(p, repeated=True) for p in row.parts))


def _headers(previous: list[_Row], current: list[_Row]) -> list[_Row]:
    """更新分页表头，复用时同时核对列坐标、跨度和原始名称。

    续页单列说明变化后不得带入旧单位。仅有单位行时仍要保留原表头。
    """
    old = [r for r in previous if r.header]
    new = [r for r in current if r.header]
    if not new:
        return [_repeat(r) for r in old] + current
    if not any(r.unit for r in current) and [r.labels for r in new] == [r.labels for r in old]:
        return current + [_repeat(r) for r in previous if r.unit]
    return current


@dataclass(frozen=True, slots=True)
class _Section:
    """同一物理块中使用相同表头的行组。

    header 包括原件中实际给出的标题和单位说明，它们同样计入片段及字节预算。
    """

    header: _Band
    bands: list[_Band]
    order: int
    warnings: tuple[str, ...]


def _sections(blocks: tuple[Block, ...], check: _Check) -> Iterator[_Section]:
    """逐物理块切换实际表头，仅在缺少本地表头时继承上页表头。

    相同文字在新页真实存在时使用新页坐标。明确标注的单位行与表头一同携带。
    """
    headers: list[_Row] = []
    title = _Band((), 0)
    prev = 0
    for block in blocks:
        check()
        if (
            block.kind != "table"
            or block.table_id != blocks[0].table_id
            or block.sheet != blocks[0].sheet
            or block.order <= prev
        ):
            raise DomainError(ErrorCode.DOC_CORRUPT, "逻辑表范围或块顺序无效")
        prev = block.order
        rows = _rows(block, check)
        if block.text:
            title = _Band((Part(order=block.order, separator="\n"),), count(block.text) + 1)
        i = 0
        while i < len(rows):
            start = i
            # 先读到本节最后一个表头或单位行，再一次性决定是否沿用上页单位。
            # 表头和单位之间的空行按真实位置随表头保留，尾部空行随数据行处理。
            cursor = i
            while cursor < len(rows):
                row = rows[cursor]
                if row.header or row.unit:
                    i = cursor + 1
                elif row.visible:
                    break
                cursor += 1
            if i > start:
                headers = _headers(headers, rows[start:i])
            body = i
            while i < len(rows) and not (rows[i].header or rows[i].unit):
                i += 1
            stop = max(
                (
                    r.stop
                    for r in headers
                    if r.parts[0].order == block.order and not r.parts[0].repeated
                ),
                default=0,
            )
            if i < len(rows) and (
                stop > rows[i].number or any(r.stop > rows[i].number for r in rows[body:i])
            ):
                raise DomainError(ErrorCode.DOC_CORRUPT, "表头与数据行合并范围冲突")
            warnings = []
            if not any(r.header for r in headers):
                warnings.append("TABLE_NO_HEADER")
            if not any(row.visible for row in rows[body:i]):
                warnings.append("TABLE_HEADER_ONLY")
            prefix = _join(headers)
            prefix = _Band(title.parts + prefix.parts, title.cost + prefix.cost)
            yield _Section(prefix, _bands(rows[body:i], stop, check), block.order, tuple(warnings))
            # 同一物理块切换表头时，标题只能在第一节作为新内容出现。
            if title.parts:
                title = _Band((replace(title.parts[0], repeated=True),), title.cost)


@dataclass(frozen=True, slots=True)
class _Range:
    """一个窗口在不可拆行组序列中的半开区间。

    fresh 之前的行由前一窗口完整带入，后续区间必须至少推进一个新行组。
    """

    start: int
    fresh: int
    end: int


def _ranges(
    header: _Band, bands: list[_Band], scope: _Range, target: int, strategy: Strategy
) -> Iterator[_Range]:
    """先扣除表头预算，再按完整行组贪心装箱。

    重叠取上一个窗口后缀中的完整行组，不能挤掉新数据或导致首个子片只有重复项。
    单个合并组过大时保留整组，硬上限之外显式失败，不裁切事实。
    """
    if scope.start == scope.end:
        yield scope
        return
    start, fresh = scope.start, scope.fresh
    base = header.cost - 1
    while True:
        used = base
        end = start
        while end < scope.end:
            cost = bands[end].cost
            if used + cost > target and end > start:
                break
            used += cost
            end += 1
        yield _Range(start, fresh, end)
        if end == scope.end:
            break
        fresh = end
        budget = min(
            (used - base) * strategy.overlap_percent // 100,
            strategy.child_tokens - base - bands[end].cost,
        )
        # 只能从本次已输出的后缀回退，表头始终另计。每组至少占用一个字节，
        # 即使原文全为空格也不会因零成本后缀而形成不前进的循环。
        overlap = end
        while overlap > start and bands[overlap - 1].cost <= budget:
            overlap -= 1
            budget -= bands[overlap].cost
        start = overlap


@dataclass(slots=True)
class _Budget:
    """限制逻辑表重复表头和行组造成的输出放大。

    先累加两层实际成本并校验，通过后才分配重复片段。
    """

    strategy: Strategy
    check: _Check
    tokens: int = 0
    parts: int = 0

    def window(self, section: _Section, span: _Range) -> Window:
        """装配完整单元格，区分物理原件和重复的来源片段。

        重复内容只改变展示标记，原有块号和单元格序号不变。
        """
        self.check()
        selected = section.bands[span.start : span.end]
        cost = section.header.cost - 1 + sum(b.cost for b in selected)
        size = len(section.header.parts) + sum(len(b.parts) for b in selected)
        self.tokens += cost
        self.parts += size
        if (
            cost > self.strategy.hard_tokens
            or size > MAX_WINDOW_PARTS
            or self.tokens > MAX_TEXT_BYTES
            or self.parts > MAX_SPANS
        ):
            raise DomainError(ErrorCode.DOC_LIMIT, "表头与完整行组超过切片上限")
        parts = [
            replace(p, repeated=True) if span.fresh or p.order != section.order else p
            for p in section.header.parts
        ]
        for i, band in enumerate(selected, span.start):
            parts.extend(replace(p, repeated=True) if i < span.fresh else p for p in band.parts)
        parts[0] = replace(parts[0], separator="")
        return Window(tuple(parts), section.warnings)


def table_groups(blocks: tuple[Block, ...], strategy: Strategy, check: _Check) -> Iterator[Group]:
    """生成单一逻辑表的父子计划，跨页表可以包含不连续的原版块号。

    在构造每个窗口前检查总输出和单窗上限，防止宽表头反复复制耗尽内存。
    发生取消、损坏或超限时让上层丢弃尚未提交的计划。
    """
    check()
    if not blocks:
        raise DomainError(ErrorCode.DOC_CORRUPT, "缺少表格块")
    budget = _Budget(strategy, check)
    for section in _sections(blocks, check):
        header, bands = section.header, section.bands
        whole = _Range(0, 0, len(bands))
        for parent in _ranges(header, bands, whole, strategy.parent_tokens, strategy):
            outer = budget.window(section, parent)
            children = tuple(
                budget.window(section, child)
                for child in _ranges(header, bands, parent, strategy.child_tokens, strategy)
            )
            yield Group(outer, children)
    check()
