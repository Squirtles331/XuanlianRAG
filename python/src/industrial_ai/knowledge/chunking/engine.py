"""将分段计划组装为可核验的父子切片。

仅消费上游交付的不可变正文和位置映射。工作中止、超限或校验失败时
不返回部分集合，也不触发任何存储、索引或模型调用。
"""

from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import groupby
from time import monotonic
from typing import Any, Literal
from uuid import UUID

from industrial_ai.contracts.document import Block
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.chunking.contracts import (
    MAX_CHUNKS,
    MAX_RECORD_BYTES,
    MAX_SPANS,
    MAX_TEXT_BYTES,
    MAX_WINDOW_PARTS,
    ChildChunk,
    ChunkOrigin,
    ChunkSet,
    ChunkView,
    ParentChunk,
    Span,
    chunk_identifier,
    digest,
)
from industrial_ai.knowledge.chunking.planning import Group, Part, Window, cell_text, count, render
from industrial_ai.knowledge.chunking.tables import table_groups
from industrial_ai.knowledge.chunking.text import text_groups

type _Key = tuple[int, int | None]
type Checkpoint = Callable[[], None]


@dataclass(frozen=True, slots=True, repr=False)
class ChunkInput:
    """上游服务已按原版、租户和分级核验的输入快照。

    映射键由原始块序号和可选单元格序号构成，不能使用去页边后的数组下标。
    """

    origin: ChunkOrigin
    blocks: tuple[Block, ...]
    offsets: dict[_Key, tuple[int, ...]]


def _groups(source: ChunkInput, check: Checkpoint) -> Iterator[Group]:
    """文字不越过表格，表格按照同一逻辑表继承跨页表头。

    续页可能夹有其他正文或另一张表。组装前按当前页的首个非重复块恢复顺序。
    """
    strategy = source.origin.strategy
    tables: dict[tuple[str | None, str | None], list[Block]] = {}
    for tabular, blocks in groupby(source.blocks, key=lambda b: b.kind == "table"):
        if tabular:
            for block in blocks:
                tables.setdefault((block.sheet, block.table_id), []).append(block)
        else:
            yield from text_groups(tuple(blocks), strategy, check)
    for table in tables.values():
        yield from table_groups(tuple(table), strategy, check)


def _anchor(window: Window) -> int:
    """优先按未重复的主体确定页序和标题。

    纯表头没有新数据行时仍保留实际表头出处。
    """
    return next((p.order for p in window.parts if not p.repeated), window.parts[0].order)


def _span(source: ChunkInput, block: Block, part: Part, start: int) -> Span:
    """将一个切片间隔精确映射回原始块或原始单元格。

    缓存、公式和文字是独立字段，不能将清洗文字的偏移套在公式表达式上。
    """
    cell = None if part.cell is None else block.cells[part.cell - 1]
    point = cell or block
    field: Literal["text", "cached", "formula"] = "text"
    if cell is not None and cell.cached and (not cell.text or cell.text == cell.cached):
        field = "cached"
    elif cell is not None and cell.formula and not cell.text:
        field = "formula"
    value = block.text if cell is None else cell_text(cell)
    end = len(value) if part.end is None else part.end
    if not 0 <= part.start <= end <= len(value) or (cell and (part.start or end != len(value))):
        raise ValueError("切片字段范围无效")
    offsets = source.offsets.get((part.order, part.cell)) if field == "text" else None
    return Span(
        order=part.order,
        locator=point.locator,
        page=point.page,
        bbox=point.bbox,
        line=point.line,
        end_line=point.end_line,
        sheet=block.sheet if cell else None,
        table_id=block.table_id if cell else None,
        cell=part.cell,
        row=cell.row if cell else None,
        column=cell.column if cell else None,
        row_span=cell.row_span if cell else None,
        col_span=cell.col_span if cell else None,
        header=cell.header if cell else False,
        header_ref=cell.header_ref if cell else None,
        field=field,
        raw_start=offsets[part.start] if offsets else part.start,
        raw_end=offsets[end] if offsets else end,
        clean_start=part.start,
        clean_end=end,
        start=start,
        end=start + end - part.start,
        repeated=part.repeated,
    )


def _assemble(
    source: ChunkInput,
    blocks: dict[int, Block],
    window: Window,
    set_id: UUID,
    ordinal: int,
    parent: UUID | None,
) -> dict[str, Any]:
    """一次生成正文、标题、警告和身份所需的全部字段。

    分隔符参与实际计量。不可拆行组和完整量值超出软目标时显式标记，
    达到硬上限之后拒绝整份输入，绝不截断原文伪造完整切片。
    """
    text = render(window, blocks)
    tokens = count(text)
    strategy = source.origin.strategy
    if tokens > strategy.hard_tokens:
        raise DomainError(ErrorCode.DOC_LIMIT, "不可拆片段超过切片上限")
    limit = strategy.parent_tokens if parent is None else strategy.child_tokens
    warnings = window.warnings + (("OVERSIZE",) if tokens > limit else ())
    spans: list[Span] = []
    cursor = 0
    for part in window.parts:
        span = _span(source, blocks[part.order], part, cursor + len(part.separator))
        cursor = span.end
        spans.append(span)
    headings = blocks[_anchor(window)].headings
    content_hash = digest(text)
    identifier = chunk_identifier(
        set_id,
        "parent" if parent is None else "child",
        ordinal,
        parent,
        content_hash,
        tuple(spans),
        headings,
        warnings,
    )
    return dict(
        chunk_id=identifier,
        chunk_set_id=set_id,
        ordinal=ordinal,
        parent_id=parent,
        text=text,
        headings=headings,
        token_count=tokens,
        spans=tuple(spans),
        warnings=warnings,
        content_hash=content_hash,
    )


def account_record(used: int, item: ChunkView) -> int:
    """累计正文、标题和全部定位的实际序列化字节数。

    建立及读取集合时逐条记账，避免先把所有记录拼接为一份大对象。
    """
    total = used + len(item.model_dump_json().encode())
    if total > MAX_RECORD_BYTES:
        raise DomainError(ErrorCode.DOC_LIMIT, "切片及定位记录总量超限")
    return total


def verify_source(result: ChunkSet, source: ChunkInput) -> None:
    """逐片还原来源并检查父片覆盖所有正文和单元格。

    父子之间的包含关系由集合合同保证。这里还需对照上游真实页框与
    字符边界，防止父子同时丢失一段原文，或同一文字被移到错误的单元格。
    """
    if source.origin.identity() != result.chunk_set_id:
        raise ValueError("切片来源不匹配")
    blocks = {b.order: b for b in source.blocks}
    coverage: dict[_Key, int] = {}
    # 稀疏表只统计解析器实际保存的锚点，不按最大列号展开空格或合并区域。
    row_sizes = Counter((b.order, cell.row) for b in source.blocks for cell in b.cells)
    # 两层各自保留一次真实单元格。后续跨页继承和行组重叠只允许重复
    # 对应原位置，不得把继承值登记成新证据或把新值误标为旧证据。
    table_fields: dict[str, set[_Key]] = {"parent": set(), "child": set()}
    for chunk in (*result.parents, *result.children):
        seen = table_fields[chunk.kind]
        anchor = next((s for s in chunk.spans if not s.repeated), chunk.spans[0])
        if chunk.headings != blocks[anchor.order].headings:
            raise ValueError("切片标题路径与原件不符")
        row_counts: Counter[tuple[int, int]] = Counter()
        for span in chunk.spans:
            block = blocks[span.order]
            key = (span.order, span.cell)
            if block.kind == "table":
                if span.repeated != (key in seen):
                    raise ValueError("表格重复标记与原位置不符")
                seen.add(key)
                if span.row is not None:
                    row_counts[span.order, span.row] += 1
            value = block.text if span.cell is None else cell_text(block.cells[span.cell - 1])
            part = Part(
                span.order, span.clean_start, span.clean_end, span.cell, repeated=span.repeated
            )
            if (
                span != _span(source, block, part, span.start)
                or chunk.text[span.start : span.end] != value[span.clean_start : span.clean_end]
            ):
                raise ValueError("来源与切片不符")
            if chunk.kind == "parent":
                cursor = coverage.get(key, 0)
                if span.clean_start > cursor:
                    raise ValueError("父块之间存在空洞")
                coverage[key] = max(cursor, span.clean_end)
        if any(row_sizes[key] != n for key, n in row_counts.items()):
            raise ValueError("切片丢失同一表格行中的单元格")
    for block in source.blocks:
        if block.text and coverage.get((block.order, None)) != len(block.text):
            raise ValueError("正文或表格标题不完整")
        for i, cell in enumerate(block.cells, 1):
            if coverage.get((block.order, i)) != len(cell_text(cell)):
                raise ValueError("单元格未完整保留")


def build_chunks(source: ChunkInput, *, checkpoint: Checkpoint | None = None) -> ChunkSet:
    """在有限预算内生成完整切片，支持租约取消和确定性重试。

    先计算轻量窗口，再统一确定顺序和身份。在分配大量定位对象之前
    限制输出规模，避免重复表头或重叠窗口使小输入产生过大的结果。
    """
    deadline = monotonic() + 15

    def check() -> None:
        """检查任务取消及本次计算的时间预算。

        传播调用方的失效原因，不将过期工作重试成有效结果。
        """
        if checkpoint is not None:
            checkpoint()
        if monotonic() >= deadline:
            raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "切片计算超时")

    check()
    if source.origin.strategy.boundary_revision != 2:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "旧版切片仅允许按原集合读取")
    blocks = {b.order: b for b in source.blocks}
    if not blocks or tuple(blocks) != tuple(sorted(b.order for b in source.blocks)):
        raise DomainError(ErrorCode.DOC_CORRUPT, "切片来源为空或块序错误")
    groups = []
    chunks = parts = size = 0
    try:
        for group in _groups(source, check):
            for window in (group.parent, *group.children):
                chunks += 1
                parts += len(window.parts)
                size += count(render(window, blocks))
                if (
                    chunks > MAX_CHUNKS
                    or parts > MAX_SPANS
                    or size > MAX_TEXT_BYTES
                    or len(window.parts) > MAX_WINDOW_PARTS
                ):
                    raise DomainError(ErrorCode.DOC_LIMIT, "切片数量或总量超限")
            groups.append(group)
        groups.sort(key=lambda g: _anchor(g.parent))
        set_id = source.origin.identity()
        parents: list[ParentChunk] = []
        children: list[ChildChunk] = []
        record_bytes = 0
        for group in groups:
            check()
            parent = ParentChunk(
                **_assemble(source, blocks, group.parent, set_id, len(parents) + 1, None)
            )
            parents.append(parent)
            record_bytes = account_record(record_bytes, parent)
            for child in group.children:
                check()
                item = ChildChunk(
                    **_assemble(source, blocks, child, set_id, len(children) + 1, parent.chunk_id)
                )
                record_bytes = account_record(record_bytes, item)
                children.append(item)
        result = ChunkSet(
            **source.origin.model_dump(),
            chunk_set_id=set_id,
            parents=tuple(parents),
            children=tuple(children),
        )
        verify_source(result, source)
        check()
        return result
    except (ValueError, IndexError, KeyError):
        raise DomainError(ErrorCode.DOC_CORRUPT, "切片正文或位置不完整") from None
