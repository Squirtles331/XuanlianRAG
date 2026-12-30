"""M14 表格父子切片的来源、原子性和上限合同。

仅使用本机合成的表格和解析样本。父子两层都按原格定位逐一核对。
"""

from collections.abc import Iterator

import pytest
from tests.contract.test_wp038_office import sample_docx, sample_xlsx
from tests.contract.test_wp038_pdf import sample_pdf

from industrial_ai.bootstrap.parse_worker import extract
from industrial_ai.contracts.document import Block, TableCell
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.scanning import _TYPES
from industrial_ai.knowledge.chunking.planning import Group, Strategy, Window, count, render
from industrial_ai.knowledge.chunking.tables import table_groups

pytestmark = pytest.mark.contract
_SMALL = Strategy(parent_tokens=800, child_tokens=250)


def _cell(
    row: int, text: str, column: int = 1, *, header: bool = False, span: int = 1
) -> TableCell:
    """构造具有真实行列坐标的合成格。

    不向缺失或合并区域填入占位格。
    """
    return TableCell(
        row=row,
        column=column,
        text=text,
        header=header,
        row_span=span,
        locator=f"r{row}c{column}",
    )


def _block(*cells: TableCell, order: int = 1, title: str = "") -> Block:
    """用可跳号的块模拟被其他段落隔开的续表。

    单元格次序与输入一致，便于验证排序后依然能回查原件。
    """
    return Block(
        order=order, kind="table", table_id="t", locator=f"b{order}", text=title, cells=cells
    )


def _groups(*blocks: Block) -> tuple[Group, ...]:
    """按合法候选范围下限切分。

    使用小窗口增加跨边界样例数量。
    """
    return tuple(table_groups(blocks, _SMALL, lambda: None))


def _indexes(window: Window) -> list[tuple[int, int | None]]:
    """读取原件引用并滤去重叠内容。

    标题引用以空格号区别于表内字段。
    """
    return [(p.order, p.cell) for p in window.parts if not p.repeated]


def _rows(start: int, stop: int) -> Iterator[TableCell]:
    """生成带前导零及负百分比的固定宽度行。

    各行作为两个字段同时进入或退出窗口。
    """
    for i in range(start, stop):
        yield _cell(i, f"AX-{i:04d}")
        yield _cell(i, "-010.50%", 2)


def test_overlap_preserves_every_field_in_both_layers() -> None:
    """核对重复表头、单位与完整行重叠后的原始覆盖。

    父、子都只能新增一次原字段，每个子窗口仅引用对应父窗口中的字段。
    """
    block = _block(
        _cell(1, "编号", header=True),
        _cell(1, "变化", 2, header=True),
        _cell(2, "单位：%"),
        _cell(2, "", 2),
        *_rows(3, 163),
        title="标定表",
    )
    groups = _groups(block)
    assert len(groups) > 1 and groups == _groups(block)
    for group in groups:
        allowed = {(p.order, p.cell) for p in group.parent.parts}
        assert group.children
        for child in group.children:
            assert {(p.order, p.cell) for p in child.parts} <= allowed
    for windows, target in (
        ([g.parent for g in groups], _SMALL.parent_tokens),
        ([w for g in groups for w in g.children], _SMALL.child_tokens),
    ):
        assert [key for w in windows for key in _indexes(w)] == [(1, None)] + [
            (1, i) for i in range(1, len(block.cells) + 1)
        ]
        assert any(p.repeated and (p.cell or 0) > 4 for w in windows for p in w.parts)
        for window in windows:
            text = render(window, {1: block})
            assert count(text) <= target
            assert text.startswith("标定表\n编号\t变化\n单位：%\t\n")
            assert not window.parts[0].separator
            assert all(line.endswith("\t-010.50%") for line in text.splitlines()[3:])


def test_page_local_headers_and_inherited_units() -> None:
    """续表使用实际存在的页内表头，缺失时才复用原表头。

    若列名改变，前一表头的独立单位行不再适用。
    """
    first = _block(_cell(1, "产量", header=True), _cell(2, "单位：件"), _cell(3, "+1"))
    second = _block(_cell(4, "0"), order=5)
    third = _block(_cell(5, "产量", header=True), _cell(6, "-2"), order=7)
    last = _block(_cell(7, "批号", header=True), _cell(8, "0001"), order=8)
    blocks = (first, second, third, last)
    by_order = {b.order: b for b in blocks}
    groups = _groups(*blocks)
    assert [render(g.parent, by_order) for g in groups] == [
        "产量\n单位：件\n+1",
        "产量\n单位：件\n0",
        "产量\n单位：件\n-2",
        "批号\n0001",
    ]
    assert [_indexes(g.parent) for g in groups] == [
        [(1, 1), (1, 2), (1, 3)],
        [(5, 1)],
        [(7, 1), (7, 2)],
        [(8, 1), (8, 2)],
    ]
    assert all(g.children == (g.parent,) for g in groups)


def test_unit_after_blank_row_supersedes_inherited_unit() -> None:
    """续表的新单位比上一页单位优先，原有空白行仍可回查。

    表头和单位即使不相邻也不得同时显示两种量纲。
    """
    first = _block(_cell(1, "产量", header=True), _cell(2, "单位：吨"), _cell(3, "1"))
    next_page = _block(
        _cell(4, "产量", header=True), _cell(5, ""), _cell(6, "单位：千克"), _cell(7, "2"), order=5
    )
    groups = _groups(first, next_page)
    assert len(groups) == 2
    value = render(groups[1].parent, {1: first, 5: next_page})
    assert "单位：千克" in value and "单位：吨" not in value
    assert (5, 2) in _indexes(groups[1].parent)


def test_merged_rows_crossing_soft_limit_are_atomic() -> None:
    """纵向合并传递相交时不能只保留部分行。

    最后一格横跨稀疏行号，只能按实际锚点计量。
    """
    block = _block(
        _cell(1, "列", header=True),
        _cell(2, "甲" * 100, span=2),
        _cell(3, "乙" * 110, 2, span=2**31 - 1),
        _cell(2**31 - 1, "丙" * 90, 2**31 - 1),
    )
    (group,) = _groups(block)
    assert group.children == (group.parent,)
    assert count(render(group.parent, {1: block})) > _SMALL.parent_tokens
    assert _indexes(group.parent) == [(1, i) for i in range(1, 5)]


def test_repeated_header_and_updated_unit_within_one_page() -> None:
    """表内重现列名或单位变化时切换行组。

    即使继承的单位行与新表头属于同一物理块，也只能有一次非重复引用。
    """
    block = _block(
        _cell(1, "长度", header=True),
        _cell(2, "单位：米"),
        _cell(3, "1"),
        _cell(4, "长度", header=True),
        _cell(5, "2"),
        _cell(6, "单位：毫米"),
        _cell(7, "3"),
        _cell(8, "单位：厘米"),
        _cell(9, "4"),
    )
    groups = _groups(block)
    assert [render(g.parent, {1: block}) for g in groups] == [
        "长度\n单位：米\n1",
        "长度\n单位：米\n2",
        "长度\n单位：毫米\n3",
        "长度\n单位：厘米\n4",
    ]
    assert [k for g in groups for k in _indexes(g.parent)] == [(1, i) for i in range(1, 10)]


@pytest.mark.parametrize("columns,width,rows", [(999, 1, 110), (1, 4096, 2100)])
def test_repeated_header_amplification_is_bounded(columns: int, width: int, rows: int) -> None:
    """单窗合法但两层重复表头超过片段或字节总量时必须停止。

    按组消费，验证达到上限前仍会返回合法的父子组。
    """
    block = _block(
        *(_cell(1, "x" * width, i, header=True) for i in range(1, columns + 1)),
        *(_cell(i, "0") for i in range(2, rows + 2)),
    )
    count_groups = 0
    with pytest.raises(DomainError) as exc:
        for _ in table_groups((block,), _SMALL, lambda: None):
            count_groups += 1
    assert 0 < count_groups < rows
    assert exc.value.code == ErrorCode.DOC_LIMIT


def test_unsorted_fields_and_blank_rows_are_locatable() -> None:
    """空行附着于有效行，不产出空窗口。

    行列重排后的序号仍然指向原块，包含空值、嵌入换行和制表符。
    """
    block = _block(
        _cell(2, "a\nb", 3), _cell(1, " "), _cell(2, "", 2), _cell(2, "甲", 1), _cell(4, "")
    )
    (group,) = _groups(block)
    assert group.parent.warnings == ("TABLE_NO_HEADER",)
    assert render(group.parent, {1: block}) == " \n甲\t\ta\nb\n"
    assert _indexes(group.parent) == [(1, 2), (1, 4), (1, 3), (1, 1), (1, 5)]


def test_header_only_and_header_switch_keep_title_once() -> None:
    """一块内切换真实表头后继续带出原题。

    仅有标题行或空行的尾段也要保留其可回查位置并记录警告。
    """
    block = _block(
        _cell(1, "甲", header=True),
        _cell(2, "0"),
        _cell(3, "乙", header=True),
        _cell(4, ""),
        title="统计",
    )
    first, second = _groups(block)
    assert render(first.parent, {1: block}) == "统计\n甲\n0"
    assert render(second.parent, {1: block}) == "统计\n乙\n"
    assert _indexes(second.parent) == [(1, 3), (1, 4)]
    assert second.parent.warnings == ("TABLE_HEADER_ONLY",)
    (only,) = _groups(_block(_cell(1, "设备", header=True)))
    assert only.parent == only.children[0]
    assert only.parent.warnings == ("TABLE_HEADER_ONLY",)


def test_pdf_word_and_excel_keep_original_references() -> None:
    """真实解析合成文件后核对页号、合并锚点、缓存和无缓存公式。

    只检查解析样本中实际存在的值，切片不执行表达式。
    """
    for kind, fixture, expected in (
        ("docx", sample_docx, "车间\t产量（件）\n甲\t周一\t120\n周二\t131"),
        ("xlsx", sample_xlsx, "车间\t产量（件）\n甲\t120\t-0.50\n119.50\tB3*2"),
        ("pdf", sample_pdf, "项目\t金额\n设备\t-12.50"),
    ):
        parsed = extract("test." + kind, _TYPES[kind], fixture())
        tables = [b for b in parsed.blocks if b.kind == "table"]
        blocks = tuple(b for b in tables if b.table_id == tables[0].table_id)
        by_order = {b.order: b for b in blocks}
        groups = _groups(*blocks)
        assert render(groups[0].parent, by_order) == expected
        for block, group in zip(blocks, groups, strict=True):
            assert _indexes(group.parent) == [
                (block.order, i) for i in range(1, len(block.cells) + 1)
            ]
            assert group.children == (group.parent,)
        if kind == "pdf":
            assert render(groups[1].parent, by_order) == "项目\t金额\n材料\t0.00"
            assert blocks[1].cells[-1].header_ref == blocks[0].cells[1].locator


def test_atomic_limits_include_header_and_separators() -> None:
    """硬上限按精确字节及片段数检查。

    单行或表头过大时抛出统一错误，不能返回截断的成功结果。
    """
    header = _cell(1, "表", header=True)
    exact = _block(header, _cell(2, "a" * 8188))
    (group,) = _groups(exact)
    assert count(render(group.parent, {1: exact})) == _SMALL.hard_tokens
    for block in (
        _block(header, _cell(2, "a" * 8189)),
        _block(_cell(1, "表" * 3000, header=True)),
        _block(*(_cell(1, "x" if i == 1 else "", i) for i in range(1, 4098))),
    ):
        with pytest.raises(DomainError) as exc:
            _groups(block)
        assert exc.value.code == ErrorCode.DOC_LIMIT


def test_invalid_table_scope_or_empty_content_is_rejected() -> None:
    """损坏结构或范围混用不得静默产出空片。

    新表头穿过上一行的合并区域会破坏完整性，应拒绝结果。
    """
    first = _block(_cell(1, "值"))
    for blocks in (
        (),
        (_block(_cell(1, " \t")),),
        (first, first),
        (first, _block(_cell(1, "值"), order=2).model_copy(update={"sheet": "其他"})),
        (_block(_cell(1, "甲", span=2), _cell(2, "乙", 2, header=True)),),
    ):
        with pytest.raises(DomainError) as exc:
            _groups(*blocks)
        assert exc.value.code == ErrorCode.DOC_CORRUPT


def test_cancellation_interrupts_a_single_wide_row() -> None:
    """即使只有一行也应在处理字段时响应取消。

    上层需要原错误码决定后续恢复方式。
    """
    checks = 0

    def cancel() -> None:
        """模拟所有权在处理期间被撤销。

        取消后不应再次请求检查或生成父子结果。
        """
        nonlocal checks
        checks += 1
        if checks == 4:
            raise DomainError(ErrorCode.STALE_FENCE, "切片已取消")

    wide = _block(*(_cell(1, "x", i) for i in range(1, 1025)))
    with pytest.raises(DomainError) as exc:
        next(table_groups((wide,), _SMALL, cancel))
    assert exc.value.code == ErrorCode.STALE_FENCE
    assert checks == 4
