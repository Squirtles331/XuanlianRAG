"""WP-039 结构清洗合同及反例。

仅构造带明确物理位置的虚构解析修订，验证出处、跨页保护、
候选告警、合并单元格和工作量边界，不使用客户资料。
"""

from dataclasses import FrozenInstanceError
from uuid import UUID

import pytest

from industrial_ai.contracts.document import Block, DocumentIR, TableCell
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.cleaning.structure import analyze

pytestmark = pytest.mark.contract


def _doc(*blocks: Block, pages: int = 0, kind: str = "docx") -> DocumentIR:
    """为虚构原文附上完整的解析修订信息。

    所有块和单元格均经过解析合同复验，测试不绕过合并与位置约束。
    """
    return DocumentIR.model_validate(
        {
            "format": "pdf" if pages else kind,
            "pages": [dict(page=i, width=600, height=800) for i in range(1, pages + 1)],
            "blocks": [b.model_dump() for b in blocks],
            "warnings": [],
            "classification": "D2_internal",
            "source_digest": "b" * 64,
            **{
                key: UUID(int=i)
                for i, key in enumerate(
                    (
                        "tenant_id",
                        "project_id",
                        "space_id",
                        "document_id",
                        "version_id",
                        "source_ref",
                        "parse_id",
                    ),
                    1,
                )
            },
        }
    )


def _pdf(*pages):
    """根据单行位置构造固定页面，左上角为坐标原点。

    不设置页码文本或隐式分页，排版位置是唯一页边判断依据。
    """
    blocks = []
    for n, lines in enumerate(pages, 1):
        for x, y, text in lines:
            i = len(blocks) + 1
            blocks.append(
                Block(
                    order=i,
                    kind="paragraph",
                    page=n,
                    text=text,
                    bbox=(x, y, x + 100, y + 12),
                    locator=f"p{n}/b{i}",
                )
            )
    return _doc(*blocks, pages=len(pages))


def _cell(label, row, column, value, **fields):
    """对每张表分配独立定位。

    值按原文保存，空字符串、空缓存和字面零互相独立。
    """
    return TableCell(
        row=row, column=column, text=value, locator=f"{label}/{row}/{column}", **fields
    )


def _table(n, label, *cells, **fields):
    """组装表格块或同表续页。

    表号与块号独立，允许不同块引用同一逻辑表头。
    """
    return Block(order=n, kind="table", locator=f"table/{n}", table_id=label, cells=cells, **fields)


def test_tc039_repeated_margins_keep_first_and_original_locations():
    """TC-039-POS 识别跨页重复页边，所有副本直接回指第一个块。

    页眉微小偏移仍可识别，正文即使相同也只登记映射。
    """
    lines = [(20, 12, "企业报告"), (30, 150, "设备组"), (40, 775, "审阅稿")]
    doc = _pdf(lines, [(21, 13, "企业报告"), *lines[1:]], lines)
    raw = doc.model_dump_json()
    structure = analyze(doc, lambda: None)
    assert structure.margins == {4: 1, 6: 3, 7: 1, 9: 3}
    assert structure.duplicates == {4: 1, 5: 2, 6: 3, 7: 1, 8: 2, 9: 3}
    assert structure.warnings == ()
    assert doc.model_dump_json() == raw
    assert analyze(DocumentIR.model_validate_json(raw), lambda: None) == structure
    with pytest.raises(FrozenInstanceError):
        structure.margins = {}


@pytest.mark.parametrize(
    "text",
    [
        "第十二条",
        "设备 GB-220",
        "0.005 千瓦",
        "批次Ａ０１８",
        "浓度%",
        "m³/h",
        "质量 kg",
        "压强 MPa",
        "帕",
        "㎡",
        "公里",
        "克",
        "日期 2026/12/29",
        "跨行\n标题",
        "长" * 81,
    ],
)
def test_tc039_no_margin_suppression_of_quantities_and_terms(text):
    """TC-039-NEG 受保护内容的重复只能登记来源。

    包括半角和全角数字、中文编号、单位、跨行与长段落。
    """
    lines = [(20, 12, text), (30, 150, "正文")]
    result = analyze(_pdf(lines, lines), lambda: None)
    assert result.duplicates[3] == 1 and result.margins == {}


@pytest.mark.parametrize(
    "lines",
    [
        ([(20, 10, "页边")], [(20, 10, "页边")]),
        ([(20, 10, "页边"), (20, 10, "页边"), (20, 130, "正文")],),
        ([(20, 10, "页边"), (20, 130, "正文")], [(20, 770, "页边"), (20, 130, "正文")]),
        ([(20, 10, "页边"), (20, 130, "正文")], [(90, 10, "页边"), (20, 130, "正文")]),
        ([(20, 10, "页边"), (20, 130, "正文")], [(20, 10, "页边")]),
        ([(20, 56, "页边"), (20, 130, "正文")], [(20, 56, "页边"), (20, 130, "正文")]),
        ([(-1, 10, "页边"), (20, 130, "正文")], [(-1, 10, "页边"), (20, 130, "正文")]),
    ],
)
def test_m13_edge_only_suppress_confirmed_margins(lines):
    """M13-EDGE 全文只有页边、单页、错边、错位和无效坐标保留。

    两页必须各自存在明确的正文范围。
    """
    assert analyze(_pdf(*lines), lambda: None).margins == {}


def test_same_text_with_another_kind_or_heading_is_independent():
    """同名但不同上下文的段落不建立重复链接。

    原始空格差异也不能被当作同一个证据位置。
    """

    def paragraph(i, kind="paragraph", heading="总量", value="-0.50%"):
        """按给定标题建立相同数值段落。

        每个物理段落仍有独立编号。
        """
        return Block(order=i, locator=f"p{i}", kind=kind, text=value, headings=(heading,))

    doc = _doc(
        paragraph(1),
        paragraph(2, "list"),
        paragraph(3, heading="净增"),
        paragraph(4, value="-0.50 %"),
        paragraph(5),
    )
    assert analyze(doc, lambda: None).duplicates == {5: 1}


def test_m13_func_table_shape_links_and_values():
    """M13-FUNC 只有表形、表头链接、缓存、公式及上下文均一致才能建立映射。

    复制到不同位置可以通过相对位置比对，来源表头和前导零必须原样保存。
    """

    def block(
        n, *, offset=0, ref=True, span=1, expression="1-1", cache="0", headings=(), sheet="台账"
    ):
        """生成可独立更换公式或表头的表格。

        表号由块号派生，避免不同独立表共用同一物理地址。
        """
        label = f"t{n}"
        header = _cell(label, offset + 1, 1, "设备台账", header=True, col_span=span)
        field = _cell(
            label,
            offset + 2,
            1,
            cache,
            formula=expression,
            cached=cache,
            header_ref=header.locator if ref else None,
        )
        return _table(n, label, header, field, sheet=sheet, headings=headings)

    doc = _doc(
        block(1),
        block(2, offset=8),
        block(3, ref=False),
        block(4, span=2),
        block(5, expression="2-2"),
        block(6, cache="00"),
        block(7, headings=("其他",)),
        block(8, sheet="其他"),
        block(9),
        kind="xlsx",
    )
    assert analyze(doc, lambda: None).duplicates == {2: 1, 9: 1}


def test_m13_edge_continuation_is_not_a_duplicate_block():
    """续表不得按重复独立表处理，跨页仍可凭同一表头发现冲突。

    同一标识的不同字段分开核对，两个冲突来源都要保留。
    """

    def page(n, value):
        """保留真实物理页和跨页单元格锚点。

        表内行号在不同页面继续增加。
        """
        source = dict(page=n, bbox=(10, 10, 200, 130))
        row = n * 2
        return _table(
            n,
            "t",
            _cell("t", row - 1, 1, "编号", header=True, **source),
            _cell("t", row - 1, 2, "金额", header=True, **source),
            _cell("t", row, 1, "设备-01", header_ref="t/1/1", **source),
            _cell("t", row, 2, value, header_ref="t/1/2", **source),
            **source,
        )

    doc = _doc(page(1, "0"), page(2, "0"), page(3, "-0.01"), pages=3)
    structure = analyze(doc, lambda: None)
    assert structure.duplicates == structure.margins == {}
    assert structure.warnings == tuple(
        ("VALUE_CONFLICT_CANDIDATE", i, f"t/{2 * i}/2") for i in range(1, 4)
    )


def test_reject_cross_sheet_header_reference():
    """同名逻辑表的表头引用不能跨工作表。

    异常数据可能保留有效的原始表头位置，但在当前工作表中没有该字段。
    必须报告受控错误，避免泄漏底层查找异常及输入值。
    """
    doc = _doc(
        _table(1, "t", _cell("t", 1, 1, "编号", header=True), sheet="甲"),
        _table(2, "t", _cell("t", 2, 1, "设备一", header_ref="t/1/1"), sheet="乙"),
        kind="xlsx",
    )
    with pytest.raises(DomainError) as rejected:
        analyze(doc, lambda: None)
    assert rejected.value.code == ErrorCode.DOC_CORRUPT


def test_long_pdf_checks_cancellation_and_keeps_origin():
    """多个页面和大量正文都应周期性检查取消。

    数量较大时仍直接映射到第一处，避免形成回查链。
    """
    page = [(20, 150, "同一段落")] * 128
    calls = []
    result = analyze(_pdf(page, page), lambda: calls.append(None))
    assert len(calls) >= 6
    assert result.duplicates == dict.fromkeys(range(2, 257), 1)


def test_table_missing_and_low_quality_do_not_invent_zero():
    """空白、公式缓存和错误值分别告警，明确的零保持可用。

    行宽缺失只能指回已有单元格，不能补写不存在的列。
    """
    doc = _doc(
        _table(
            1,
            "q",
            _cell("q", 1, 1, "编号", header=True),
            _cell("q", 1, 2, "  ", header=True),
            _cell("q", 2, 1, "甲"),
            _cell("q", 2, 2, ""),
            _cell("q", 3, 1, "甲"),
            _cell("q", 3, 2, "", formula="A3"),
            _cell("q", 4, 1, "甲"),
            _cell("q", 4, 2, "#DIV/0!"),
            _cell("q", 5, 1, "甲"),
            _cell("q", 5, 2, "0", formula="0", cached="0"),
            _cell("q", 6, 1, "乙"),
            _cell("q", 7, 1, "甲"),
            _cell("q", 7, 2, "0"),
        )
    )
    result = analyze(doc, lambda: None)
    assert result.warnings == (
        ("MISSING_HEADER", 1, "q/1/2"),
        ("MISSING_VALUE", 1, "q/2/2"),
        ("FORMULA_CACHE_MISSING", 1, "q/3/2"),
        ("LOW_QUALITY_VALUE", 1, "q/4/2"),
        ("ROW_GAP_CANDIDATE", 1, "q/6/1"),
    )


def test_merged_ranges_are_not_expanded_or_flagged_as_missing():
    """超大合并跨度只记录边界，避免按行列乘积展开。

    纵向共享标识不下填，也不把合并覆盖的稀疏行当作空字段。
    """
    big = 2**31 - 2
    doc = _doc(
        _table(
            1,
            "t",
            _cell("t", 1, 1, "标题", header=True, col_span=big + 1),
            _cell("t", 2, 1, "合并编号", row_span=big),
            _cell("t", 2, 2, "跨行\n数值", col_span=big),
            _cell("t", big, 2, "0.00", col_span=big),
        )
    )
    assert analyze(doc, lambda: None).warnings == ()


def test_sparse_shifted_row_preserves_existing_locator():
    """列数相同但中间有缺列也必须告警。

    禁止只看字段数量而默许数值落在错误表头下，定位指向已有单元格。
    """
    doc = _doc(
        _table(
            1,
            "z",
            _cell("z", 1, 1, "编号", header=True),
            _cell("z", 1, 2, "金额", header=True),
            _cell("z", 2, 1, "001"),
            _cell("z", 2, 3, "-0.50"),
        )
    )
    assert analyze(doc, lambda: None).warnings == (("ROW_GAP_CANDIDATE", 1, "z/2/1"),)


def test_repeated_margin_uses_first_edge_not_equal_body():
    """同一文本在前页正文出现过，页边仍以首次物理边缘为准。

    多页逐渐偏移不得累积为误删，常见的年度字样不作为单位。
    """
    title = "企业年度报告"
    doc = _pdf(
        [(20, 140, title)],
        [(20, 20, title), (24, 140, "正文")],
        [(22, 20, title), (24, 140, "正文")],
        [(24, 20, title), (24, 140, "正文")],
    )
    result = analyze(doc, lambda: None)
    assert result.duplicates[4] == 1
    assert result.margins == {4: 2}


def test_conflict_scope_requires_same_table_field_and_key():
    """主键、列或表号不同，禁止将各自的证据认定为矛盾。

    数值不能依靠近似匹配或单位换算建立关联。
    """
    doc = _doc(
        _table(
            1,
            "t",
            _cell("t", 1, 1, "001"),
            _cell("t", 1, 2, "-1.00 kg"),
            _cell("t", 1, 3, "-0.1%"),
            _cell("t", 2, 1, "1"),
            _cell("t", 2, 2, "1"),
        ),
        _table(2, "z", _cell("z", 1, 1, "001"), _cell("z", 1, 2, "-2.00 kg")),
    )
    assert analyze(doc, lambda: None).warnings == ()


def test_cooperative_cancel_and_warning_budget():
    """中途取消或异常数超过上限时不得交付部分结果。

    单表大量字段也要执行取消检查点，告警预算独立于原始单元格配额。
    """
    cells = tuple(
        _cell("z", i, 1, "" if i > 1 else "标题", header=i == 1, col_span=2 if i == 1 else 1)
        for i in range(1, 25003)
    )
    doc = _doc(_table(1, "z", *cells))
    calls = 0

    def check():
        """在计算中途令授权租约失效。

        返回前的取消不得被吞掉或变为文件损坏。
        """
        nonlocal calls
        calls += 1
        if calls == 4:
            raise DomainError(ErrorCode.STALE_FENCE, "测试租约过期")

    with pytest.raises(DomainError) as stopped:
        analyze(doc, check)
    assert stopped.value.code == ErrorCode.STALE_FENCE and calls == 4
    with pytest.raises(DomainError) as limit:
        analyze(doc, lambda: None)
    assert limit.value.code == ErrorCode.DOC_LIMIT
