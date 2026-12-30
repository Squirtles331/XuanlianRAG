"""WP-038 纯文本、Markdown 与 CSV 的定位和结构合同。

样本全部由用例内的虚构内容生成。解析结果需保留编号、符号及空字段，
不会运行公式、代码或访问外部链接。
"""

from codecs import BOM_UTF8

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.scanning import validate_upload
from industrial_ai.knowledge.parser.contracts import Builder, Format, ParsedContent
from industrial_ai.knowledge.parser.text import parse_csv, parse_md, parse_txt

pytestmark = pytest.mark.contract
_PARSERS = {"txt": parse_txt, "md": parse_md, "csv": parse_csv}
_MEDIA = {"txt": "text/plain", "md": "text/markdown", "csv": "text/csv"}


def _parse(kind: Format, raw: bytes) -> ParsedContent:
    """先执行和受控入口相同的格式校验，再验证产出合同。

    本测试只针对格式、定位和数据约束，不代表企业扫描或业务审核。
    """
    validate_upload("示例." + kind, _MEDIA[kind], raw)
    out = Builder()
    _PARSERS[kind](raw, out)
    return out.finish(kind)


def test_txt_heading_path_physical_lines_and_raw_numbers() -> None:
    """章节、条款和子编号在同级变动时关闭旧范围。

    物理行从一开始，空行仍占原位置，各种行尾均计一次。
    """
    raw = (
        "第一章 项目资料\r\n\r\n第一节 明细\r一、 产能\n（一）历史数据\n"
        "1. 设备清单\n1.2 子清单\n  0019号 -0.0700 吨  \n"
        "二、指标\n第二节 汇总\n第二章 其他\n第3条 附注\n"
    )
    result = _parse("txt", BOM_UTF8 + raw.encode())
    assert result.encoding == "utf-8-sig"
    assert result.pages == ()
    rows = result.blocks
    assert [b.line for b in rows] == [1, *range(3, 13)]
    assert [b.order for b in rows] == list(range(1, 12))
    assert rows[6].line == rows[6].end_line == 8
    assert rows[6].text == "  0019号 -0.0700 吨  "
    assert rows[6].headings == (
        "第一章 项目资料",
        "第一节 明细",
        "一、 产能",
        "（一）历史数据",
        "1. 设备清单",
        "1.2 子清单",
    )
    assert rows[6].kind == "paragraph"
    assert rows[7].headings == ("第一章 项目资料", "第一节 明细", "二、指标")
    assert rows[8].headings == ("第一章 项目资料", "第二节 汇总")
    assert rows[-1].headings == ("第二章 其他", "第3条 附注")
    assert rows[-1].kind == "heading"
    assert all(b.locator == f"line:{b.line}" for b in rows)


def test_plain_quantities_do_not_replace_heading() -> None:
    """年份、设备号和明确带单位的小数不改变标题路径。

    未带空格的中文顿号编号仍可用作标题。
    """
    raw = "1、质量变化\n2026 年\n001 编号\n12 台\n1.25 kg\n-3.00 t\n1.20 万元"
    blocks = _parse("txt", raw.encode()).blocks
    assert blocks[0].kind == "heading"
    assert all(b.kind == "paragraph" and b.headings == ("1、质量变化",) for b in blocks[1:])
    assert [b.text for b in blocks] == raw.splitlines()


def test_md_headings_tables_and_code_are_ordered() -> None:
    """两个表不能共享表头锚点，围栏代码中的表格与标题不能成为正文证据。

    链接以字符串保留而不访问，同行的 C# 等名称不误删尾部字符。
    """
    raw = (
        "# 主标题 ##\n\n## 甲 C#\n"
        "| 项目 | 数量 |\n| :--- | ---: |\n| 甲\\|乙 | 0001 |\n"
        "~~~python\n# 代码标题\nx|y\n-|-\nraise AssertionError\n~~~\n"
        "## 乙\n项目 | 吨数\n--- | ---\n样本 | -0.0200\n"
        "\n- [说明](https://example.invalid)\n"
    )
    parsed = _parse("md", raw.encode())
    assert parsed == _parse("md", raw.encode())
    assert parsed.encoding == "utf-8" and not parsed.warnings
    assert [b.kind for b in parsed.blocks] == [
        "heading",
        "heading",
        "table",
        "code",
        "heading",
        "table",
        "list",
    ]
    first, code, second = parsed.blocks[2], parsed.blocks[3], parsed.blocks[5]
    assert (first.line, first.end_line) == (4, 6)
    assert first.headings == ("主标题", "甲 C#")
    assert [cell.text for cell in first.cells] == ["项目", "数量", "甲|乙", "0001"]
    assert first.cells[-1].header_ref == first.cells[1].locator and first.cells[1].header
    assert first.cells[2].line == 6
    assert first.table_id != second.table_id
    assert (code.line, code.end_line) == (7, 12)
    assert code.text == "\n".join(raw.splitlines()[6:12])
    assert code.headings == first.headings
    assert second.headings == ("主标题", "乙")
    assert second.cells[-1].text == "-0.0200"
    assert second.cells[-1].header_ref == second.cells[1].locator != first.cells[1].locator
    assert parsed.blocks[-1].text == "- [说明](https://example.invalid)"
    assert parsed.sample() == (1, 3, 4, 7)


def test_md_table_at_end_and_empty_heading_markers() -> None:
    """空标题标记不改变上级路径，末行无换行也可定位表格。

    一条记录保留反斜线转义符处理后的实际字段值。
    """
    raw = "# 甲\n##    \n|A|B|\n|-|-|\n|A\\|B|001|"
    heading, marker, table = _parse("md", raw.encode()).blocks
    assert heading.headings == marker.headings == table.headings == ("甲",)
    assert marker.kind == "paragraph"
    assert table.end_line == 5
    assert [c.text for c in table.cells] == ["A", "B", "A|B", "001"]


def test_md_setext_and_unclosed_fences() -> None:
    """下划线标题覆盖两行，围栏长度不足不会提前关闭代码块。

    未闭合时保留剩余内容和受控定位警告，不泄漏正文。
    """
    marker = chr(96)
    text = "标题\n===\n小节\n---\n" + marker * 4 + "\n" + marker * 3 + "\n# 样例\n"
    parsed = _parse("md", text.encode())
    parent, child, code = parsed.blocks
    assert (parent.line, parent.end_line) == (1, 2)
    assert (child.line, child.end_line) == (3, 4)
    assert code.headings == ("标题", "小节")
    assert (code.line, code.end_line) == (5, 7)
    assert [(w.code, w.locator) for w in parsed.warnings] == [("MD_UNCLOSED_FENCE", "line:5")]


def test_md_escaped_pipe_text_does_not_create_a_table() -> None:
    """表头只有被转义竖线时，应按正文保留原标记。

    即使下一行具备分隔格式，也缺少表格列坐标。
    """
    raw = "甲\\|乙\n-|-\n"
    left, right = _parse("md", raw.encode()).blocks
    assert left.kind == right.kind == "paragraph"
    assert left.text == "甲\\|乙"


def test_md_unstructured_bars_and_jagged_rows() -> None:
    """普通竖线不制造表格，不齐的记录不补零，额外列无伪造的表头。

    表格结束后立即出现的标题与正文保持独立行定位。
    """
    raw = "甲 | 乙\n丙 | 丁\n\n|甲|乙|\n|-|-|\n|A||C|\n# 下一节 | 简介\n正文"
    parsed = _parse("md", raw.encode())
    assert [b.kind for b in parsed.blocks] == [
        "paragraph",
        "paragraph",
        "table",
        "heading",
        "paragraph",
    ]
    table = parsed.blocks[2]
    assert [cell.text for cell in table.cells[-3:]] == ["A", "", "C"]
    assert table.cells[-1].header_ref is None
    assert [(w.code, w.locator) for w in parsed.warnings] == [("TABLE_WIDTH_MISMATCH", "line:6")]
    assert parsed.blocks[-1].headings == ("下一节 | 简介",)


@pytest.mark.parametrize("delimiter", [",", ";", "\t", "|"])
@pytest.mark.parametrize("bom", [False, True])
def test_csv_physical_field_positions_quoting_and_exact_values(delimiter: str, bom: bool) -> None:
    """四种方言的表头、列号、带引号换行和转义双引号保持可追溯。

    字符串公式只作为单元格文本保留，原始字符串不参与任何求值。
    """
    header = delimiter.join(["编号", "描述", "产量", "备注"])
    note = '说明"\r\n重复\n第3行' + delimiter + "结束"
    fields = delimiter.join(["0010", '"' + note.replace('"', '""') + '"', "-1.2500", "=1+1"])
    data = ("\n" + header + "\r\n" + fields + "\r\n").encode()
    parsed = _parse("csv", (BOM_UTF8 if bom else b"") + data)
    assert parsed.encoding == ("utf-8-sig" if bom else "utf-8")
    assert parsed.delimiter == delimiter
    assert [w.code for w in parsed.warnings] == ["CSV_HEADER_ASSUMED"]
    (table,) = parsed.blocks
    assert (table.line, table.end_line) == (2, 5)
    assert all(c.row == 1 and c.header for c in table.cells[:4])
    cells = table.cells[4:]
    assert [(c.row, c.column) for c in cells] == [(2, 1), (2, 2), (2, 3), (2, 4)]
    assert [c.text for c in cells] == ["0010", note, "-1.2500", "=1+1"]
    assert [(c.line, c.end_line) for c in cells] == [(3, 3), (3, 5), (5, 5), (5, 5)]
    assert [c.header_ref for c in cells] == [h.locator for h in table.cells[:4]]
    assert all(not c.header and c.formula is None and c.cached is None for c in cells)


def test_csv_directive_and_sparse_records() -> None:
    """显式方言优先于其他标点，记录缺失和额外列均按原样保留。

    分隔符声明和空白行也会影响后续记录的物理行号。
    """
    raw = "sep=;\r\n项目;金额\n\nA;0,10\nB\nC;;\n"
    parsed = _parse("csv", raw.encode())
    assert parsed.delimiter == ";"
    cells = parsed.blocks[0].cells
    assert [c.text for c in cells] == ["项目", "金额", "A", "0,10", "B", "C", "", ""]
    assert [c.line for c in cells] == [2, 2, 4, 4, 5, 6, 6, 6]
    assert cells[-1].header_ref is None
    assert cells[4].header_ref == cells[0].locator
    assert [(w.code, w.locator) for w in parsed.warnings] == [
        ("CSV_HEADER_ASSUMED", "line:2"),
        ("TABLE_WIDTH_MISMATCH", "line:5"),
    ]


def test_csv_single_column_and_ambiguous_dialect_are_flagged() -> None:
    """单列与多种等宽方言都需明确警告，避免把推断当作来源事实。

    有多个解释时使用确定性的优先级，重复读取结果一致。
    """
    single = _parse("csv", b'key\n"A,B"\n')
    assert single.warnings[0].code == "CSV_DIALECT_DEFAULTED"
    assert single.blocks[0].cells[-1].text == "A,B"
    ambiguous = _parse("csv", b"a,b;c\n1,2;3")
    assert ambiguous.delimiter == ","
    assert ambiguous.warnings[0].code == "CSV_DIALECT_AMBIGUOUS"
    assert [c.text for c in ambiguous.blocks[0].cells] == ["a", "b;c", "1", "2;3"]


@pytest.mark.parametrize(
    "raw", [b"\xff", b"\0bad", b"\x7f", b" \r\n\t", BOM_UTF8, "a\ufffd".encode()]
)
@pytest.mark.parametrize("kind", ["csv", "md", "txt"])
def test_garbled_or_empty_text_rejected(kind: str, raw: bytes) -> None:
    """拒绝无效字节、控制符、替换字符和无内容原件。

    解析器自身的编码约束和入口的预检相互独立。
    """
    with pytest.raises(DomainError) as err:
        _PARSERS[kind](raw, Builder())
    assert err.value.code == ErrorCode.DOC_CORRUPT


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        (b"sep=:\na:b", ErrorCode.DOC_UNSUPPORTED),
        (b"sep=,\n", ErrorCode.DOC_CORRUPT),
        (b",,\n,,", ErrorCode.DOC_CORRUPT),
        (b'a,b\n1,"unclosed', ErrorCode.DOC_CORRUPT),
        (b'a;b\n1;"unclosed', ErrorCode.DOC_CORRUPT),
        (b'a;b\n1;"suffix"invalid', ErrorCode.DOC_CORRUPT),
        (b"x," + b"z" * 65537, ErrorCode.DOC_LIMIT),
        (b"x," + b"z" * 140000, ErrorCode.DOC_LIMIT),
        (b"x" + b"," * 50000, ErrorCode.DOC_LIMIT),
    ],
)
def test_invalid_csv_has_no_partial_output(raw: bytes, code: ErrorCode) -> None:
    """损坏的表格和超量字段不得以成功状态交付部分结果。

    错误信息不得包含原始字段内容。
    """
    out = Builder()
    with pytest.raises(DomainError) as err:
        parse_csv(raw, out)
    assert err.value.code == code
    assert not out.blocks
    assert "unclosed" not in err.value.message


@pytest.mark.parametrize(
    ("kind", "raw"),
    [
        ("txt", b"\n" * 100000 + b"x"),
        ("txt", b"z" * 1000001),
        ("md", b"# " + b"x" * 1025),
        ("md", b"x\n" * 10001),
        ("md", b"|" * 50002 + b"\n|-|"),
    ],
)
def test_text_resource_limits(kind: str, raw: bytes) -> None:
    """限制物理行、正文、标题及块数，禁止静默截断。

    各条输入均小于原件上传的字节上限。
    """
    with pytest.raises(DomainError) as err:
        _PARSERS[kind](raw, Builder())
    assert err.value.code == ErrorCode.DOC_LIMIT
