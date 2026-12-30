"""M12 的 Word 与 Excel 解析契约和真实压缩包边界用例。

所有文件在内存中由虚构文本生成，不使用客户样本或外部服务。
"""

import io
import zipfile

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.scanning import validate_upload
from industrial_ai.knowledge.parser.contracts import Builder
from industrial_ai.knowledge.parser.office import parse_docx, parse_xlsx

pytestmark = pytest.mark.contract
_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006/"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_BOOK = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _zip(parts: dict[str, str]) -> bytes:
    """以固定部件次序和时间戳生成可重复的 ZIP。

    部件和正文仅来自当前测试代码，压缩包不写入磁盘。
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in parts.items():
            archive.writestr(
                zipfile.ZipInfo(name), data.encode(), compress_type=zipfile.ZIP_DEFLATED
            )
    return buffer.getvalue()


def _manifest(main: str, mime: str, declarations: str = "") -> dict[str, str]:
    """生成主部件清单和包级关系。

    按 M11 预检约束声明真实内容类型和目标位置。
    """
    return {
        "[Content_Types].xml": (
            f'<Types xmlns="{_PACKAGE}content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/{main}" ContentType="{mime}.main+xml"/>'
            f"{declarations}</Types>"
        ),
        "_rels/.rels": (
            f'<Relationships xmlns="{_PACKAGE}relationships">'
            f'<Relationship Type="{_REL}/officeDocument" Target="{main}" Id="rId1"/>'
            "</Relationships>"
        ),
    }


def _document(body: str) -> bytes:
    """创建含正文的 Word 包。

    使用标题样式、编号和表格的真实标签，不借助 Word 执行字段。
    """
    parts = _manifest("word/document.xml", _DOCX)
    parts["word/document.xml"] = (
        f'<w:document xmlns:w="{_WORD}"><w:body>{body}<w:sectPr/></w:body></w:document>'
    )
    return _zip(parts)


def _paragraph(content: str, props: str = "") -> str:
    """生成指定段落属性和文本。

    保留文本前后空格，避免 XML 生成器默改原文。
    """
    return f'<w:p><w:pPr>{props}</w:pPr><w:r><w:t xml:space="preserve">{content}</w:t></w:r></w:p>'


def _cell(value: str, props: str = "") -> str:
    """生成一个真实表格单元格。

    单元格包含段落和独立的跨行、跨列合并属性。
    """
    return f"<w:tc><w:tcPr>{props}</w:tcPr>{_paragraph(value)}</w:tc>"


def sample_docx() -> bytes:
    """返回可上传的中文 Word 虚构原件。

    两级标题、列表、普通段落、两张表格及横纵合并用于回归来源定位。
    """
    first = (
        "<w:tbl><w:tblGrid><w:gridCol/><w:gridCol/><w:gridCol/></w:tblGrid>"
        "<w:tr><w:trPr><w:tblHeader/></w:trPr>"
        + _cell("车间")
        + _cell("产量（件）", '<w:gridSpan w:val="2"/>')
        + "</w:tr>"
        "<w:tr>"
        + _cell("甲", '<w:vMerge w:val="restart"/>')
        + _cell("周一")
        + _cell("120")
        + "</w:tr>"
        "<w:tr>" + _cell("", "<w:vMerge/>") + _cell("周二") + _cell("131") + "</w:tr></w:tbl>"
    )
    second = (
        "<w:tbl><w:tblGrid><w:gridCol/><w:gridCol/></w:tblGrid><w:tr>"
        + _cell("设备")
        + _cell("编号")
        + "</w:tr><w:tr>"
        + _cell("机床")
        + _cell("0003")
        + "</w:tr></w:tbl>"
    )
    return _document(
        _paragraph("生产统计", '<w:pStyle w:val="Heading1"/>')
        + _paragraph("一车间", '<w:outlineLvl w:val="1"/>')
        + _paragraph("复核数量", '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="3"/></w:numPr>')
        + first
        + _paragraph("原编号保留前导零")
        + second
    )


def _workbook(
    sheet: str,
    second: str = "",
    shared: str = "",
    target: str = "worksheets/sheet1.xml",
) -> bytes:
    """生成按工作簿关系排序的工作表和可选共享字符串。

    工作表编号故意不连续，名称和关系编号也不相同，用于检测按文件名猜表的实现。
    """
    sheets = [("产量", 1, sheet, target)]
    if second:
        sheets.append(("备注", 7, second, "/xl/worksheets/sheet7.xml"))
    namespace = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    overrides = ""
    names = ""
    rels = ""
    xml = {}
    for name, index, body, path in sheets:
        filename = f"xl/worksheets/sheet{index}.xml"
        names += f'<sheet name="{name}" sheetId="{index}" r:id="id{index}"/>'
        rels += f'<Relationship Id="id{index}" Type="{_REL}/worksheet" Target="{path}"/>'
        overrides += f'<Override PartName="/{filename}" ContentType="{namespace}worksheet+xml"/>'
        xml[filename] = f'<worksheet xmlns="{_BOOK}">{body}</worksheet>'
    if shared:
        overrides += (
            '<Override PartName="/xl/sharedStrings.xml" '
            f'ContentType="{namespace}sharedStrings+xml"/>'
        )
        rels += f'<Relationship Id="s" Type="{_REL}/sharedStrings" Target="sharedStrings.xml"/>'
        xml["xl/sharedStrings.xml"] = f'<sst xmlns="{_BOOK}">{shared}</sst>'
    return _zip(
        {
            **_manifest("xl/workbook.xml", _XLSX, overrides),
            "xl/workbook.xml": (
                f'<workbook xmlns="{_BOOK}" xmlns:r="{_REL}"><sheets>{names}</sheets></workbook>'
            ),
            "xl/_rels/workbook.xml.rels": (
                f'<Relationships xmlns="{_PACKAGE}relationships">{rels}</Relationships>'
            ),
            **xml,
        }
    )


def sample_xlsx() -> bytes:
    """返回可上传的中文工作簿虚构原件。

    包含稀疏行、共享富文本、合并、负值、已缓存公式及缓存缺失的公式。
    """
    return _workbook(
        '<sheetData><row r="1"><c r="A1" t="s"><v>0</v></c>'
        '<c r="B1" t="inlineStr"><is><t>产量（件）</t></is></c></row>'
        '<row r="3"><c r="A3" t="s"><v>1</v></c><c r="B3"><v>120</v></c>'
        '<c r="C3"><v>-0.50</v></c></row>'
        '<row r="4"><c r="B4"><f>SUM(B3:C3)</f><v>119.50</v></c>'
        '<c r="C4"><f>B3*2</f></c></row></sheetData>'
        '<mergeCells count="1"><mergeCell ref="B1:C1"/></mergeCells>',
        '<sheetData><row r="2"><c r="D2" t="inlineStr"><is><t>已复核</t></is></c>'
        "</row></sheetData>",
        "<si><r><t>车</t></r><r><t>间</t></r></si><si><t>甲</t></si>",
    )


def test_office_samples_meet_upload_contract() -> None:
    """确认两个真实压缩包能通过上游本地格式验证。

    格式预检只验证结构与限额，不能替代可信扫描、分级和访问授权。
    """
    validate_upload("样本.docx", _DOCX, sample_docx())
    validate_upload("样本.xlsx", _XLSX, sample_xlsx())


def test_docx_headings_lists_and_table_locations() -> None:
    """M12-FUNC 验证中文标题路径与段落、列表、多表格的原始顺序。

    不将纵向合并的从属格重复输出，也不让横向合并打乱后续表头的列映射。
    """
    out = Builder()
    parse_docx(sample_docx(), out)
    result = out.finish("docx")
    assert not result.pages
    assert [x.kind for x in result.blocks] == [
        "heading",
        "heading",
        "list",
        "table",
        "paragraph",
        "table",
    ]
    assert result.blocks[0].headings == ("生产统计",)
    assert all(x.headings == ("生产统计", "一车间") for x in result.blocks[1:])
    assert result.blocks[2].text == "复核数量" and result.blocks[2].locator.endswith("p[3]")
    first = result.blocks[3]
    assert first.table_id == "word/document.xml#body/tbl[1]"
    cells = {(c.row, c.column): c for c in first.cells}
    assert len(cells) == 7 and (3, 1) not in cells
    assert cells[1, 2].col_span == 2 and cells[1, 2].header
    assert cells[2, 1].row_span == 2 and cells[2, 1].text == "甲"
    assert cells[3, 3].header_ref == cells[1, 2].locator and cells[3, 3].text == "131"
    # 第三行的第一格是合并延续格。它未进入逻辑结果，但仍占据第一个 XML 位置。
    assert cells[3, 3].locator.endswith("/tr[3]/tc[3]")
    assert cells[3, 2].locator.endswith("/tr[3]/tc[2]")
    assert result.blocks[4].locator.endswith("p[4]")
    assert result.blocks[5].cells[-1].text == "0003"
    assert result.blocks[5].table_id == "word/document.xml#body/tbl[2]"
    assert [(w.code, w.locator) for w in result.warnings] == [
        ("HEADER_INFERRED", result.blocks[5].locator)
    ]


def test_xlsx_tables_formulas_labels_and_caches() -> None:
    """M12-FUNC 验证工作表名称、稀疏坐标、共享文本、合并以及公式原值。

    有缓存时保留缓存的原始词法表示，缺缓存时只保留表达式且不执行计算。
    """
    out = Builder()
    parse_xlsx(sample_xlsx(), out)
    result = out.finish("xlsx")
    first, second = result.blocks
    assert first.sheet == "产量" and second.sheet == "备注"
    assert first.table_id == "xl/worksheets/sheet1.xml"
    assert second.cells[0].locator == "xl/worksheets/sheet7.xml#D2"
    assert second.cells[0].text == "已复核"
    cells = {(c.row, c.column): c for c in first.cells}
    assert len(cells) == 7 and not any(row == 2 for row, _ in cells)
    assert cells[1, 1].text == "车间" and cells[3, 1].text == "甲"
    assert cells[1, 2].col_span == 2 and cells[3, 3].header_ref == cells[1, 2].locator
    assert cells[3, 3].text == "-0.50"
    cached = cells[4, 2]
    assert cached.formula == "SUM(B3:C3)" and cached.cached == cached.text == "119.50"
    assert cached.locator == "xl/worksheets/sheet1.xml#B4"
    unresolved = cells[4, 3]
    assert unresolved.formula == "B3*2" and unresolved.cached is None and unresolved.text == ""
    assert any(
        w.code == "FORMULA_CACHE_MISSING" and w.locator == unresolved.locator
        for w in result.warnings
    )


def test_word_styles_spacing_and_original_positions() -> None:
    """验证自定义中文标题样式、空白行、制表符与前置网格偏移。

    空白段落仍占用位置，未解析的正文容器必须有警告。
    """
    parts = _manifest("word/document.xml", _DOCX)
    parts["word/styles.xml"] = (
        f'<w:styles xmlns:w="{_WORD}">'
        '<w:style w:type="paragraph" w:styleId="1"><w:name w:val="标题 1"/></w:style>'
        "</w:styles>"
    )
    parts["word/document.xml"] = (
        f'<w:document xmlns:w="{_WORD}"><w:body><w:p/>'
        + _paragraph("标题甲", '<w:pStyle w:val="1"/>')
        + "<w:p><w:r><w:t>甲</w:t><w:tab/><w:t>乙</w:t><w:br/><w:noBreakHyphen/></w:r></w:p>"
        '<w:tbl><w:tr><w:trPr><w:gridBefore w:val="3"/></w:trPr>'
        + _cell("首格")
        + "</w:tr></w:tbl>"
        "<w:sdt><w:sdtContent>"
        + _paragraph("未解析容器")
        + "</w:sdtContent></w:sdt>"
        + _paragraph("标题乙", '<w:pStyle w:val="1"/>')
        + "</w:body></w:document>"
    )
    out = Builder()
    parse_docx(_zip(parts), out)
    first, para, table, second = out.finish("docx").blocks
    assert first.kind == "heading" and first.locator.endswith("p[2]")
    assert para.headings == ("标题甲",) and para.text == "甲\t乙\n\u2011"
    assert table.cells[0].column == 4 and second.headings == ("标题乙",)
    assert "UNSUPPORTED_WORD_BLOCK" in {w.code for w in out.warnings}


def test_sheet_zero_cache_error_and_shared_formula() -> None:
    """保留零缓存、公式错误和共享公式从属格的缺失信息。

    标签内的注音不是正文，禁止将它附加到共享字符串。
    """
    data = _workbook(
        '<sheetData><row><c t="s"><v>0</v></c>'
        '<c><f t="shared" si="0" ref="B1:C1">A1-A1</f><v>0</v></c>'
        '<c t="e"><f t="shared" si="0"/><v>#REF!</v></c><c t="b"><v>1</v></c>'
        "</row></sheetData>",
        shared="<si><t>原值</t><rPh><t>yuan</t></rPh></si>",
    )
    out = Builder()
    parse_xlsx(data, out)
    cells = out.finish("xlsx").blocks[0].cells
    assert [c.text for c in cells] == ["原值", "0", "#REF!", "1"]
    assert cells[1].cached == "0" and cells[2].cached == "#REF!"
    assert cells[2].formula is None and cells[2].locator.endswith("#C1")
    assert {"EXCEL_ERROR_VALUE", "SHARED_FORMULA_REFERENCE"} <= {w.code for w in out.warnings}


def test_sparse_and_blank_worksheet() -> None:
    """稀疏坐标和大范围声明不能强制创建无内容的单元格。

    空工作表产生警告，其他有效工作表按真实物理位置保留。
    """
    out = Builder()
    parse_xlsx(
        _workbook(
            "<sheetData/>",
            '<dimension ref="A1:XFD1048576"/><sheetData><row r="1048576">'
            '<c r="XFD1048576"><v>001</v></c></row></sheetData>',
        ),
        out,
    )
    result = out.finish("xlsx")
    assert len(result.blocks) == 1 and len(result.blocks[0].cells) == 1
    cell = result.blocks[0].cells[0]
    assert (cell.row, cell.column, cell.text) == (1048576, 16384, "001")
    assert result.warnings[0].code == "EMPTY_SHEET"


@pytest.mark.parametrize(
    ("sheet", "code"),
    [
        ('<sheetData><row r="0"/></sheetData>', ErrorCode.DOC_CORRUPT),
        ('<sheetData><row r="2"/><row r="1"/></sheetData>', ErrorCode.DOC_CORRUPT),
        ('<sheetData><row><c r="XFE1"/></row></sheetData>', ErrorCode.DOC_LIMIT),
        ('<sheetData><row><c r="A1"/><c r="A1"/></row></sheetData>', ErrorCode.DOC_CORRUPT),
        ('<sheetData><row><c r="B2"/></row></sheetData>', ErrorCode.DOC_CORRUPT),
        ('<sheetData><row><c r="AA-1"/></row></sheetData>', ErrorCode.DOC_CORRUPT),
        ('<sheetData><row><c t="s"><v>2</v></c></row></sheetData>', ErrorCode.DOC_CORRUPT),
        ('<sheetData><row><c t="b"><v>2</v></c></row></sheetData>', ErrorCode.DOC_CORRUPT),
        ("<sheetData><row><c><v>NaN</v></c></row></sheetData>", ErrorCode.DOC_CORRUPT),
        ('<sheetData><row><c t="unknown"/></row></sheetData>', ErrorCode.DOC_UNSUPPORTED),
        ("<sheetData><row><c><f/></c></row></sheetData>", ErrorCode.DOC_CORRUPT),
        ('<sheetData/><mergeCells><mergeCell ref="B1:A1"/></mergeCells>', ErrorCode.DOC_CORRUPT),
        (
            '<sheetData/><mergeCells><mergeCell ref="A1:XFD1048576"/></mergeCells>',
            ErrorCode.DOC_LIMIT,
        ),
        (
            '<sheetData/><mergeCells><mergeCell ref="A1:B1"/><mergeCell ref="B1:C1"/></mergeCells>',
            ErrorCode.DOC_CORRUPT,
        ),
        (
            '<sheetData><row><c r="B1"><v>1</v></c></row></sheetData>'
            '<mergeCells><mergeCell ref="A1:B1"/></mergeCells>',
            ErrorCode.DOC_CORRUPT,
        ),
        ('<dimension ref="A1"/>', ErrorCode.DOC_CORRUPT),
    ],
)
def test_invalid_spreadsheets(sheet: str, code: ErrorCode) -> None:
    """M12-EDGE 对非法坐标、重叠合并、超限和损坏的公式显式失败。

    单元格内部文本不会进入异常消息或错误详情。
    """
    with pytest.raises(DomainError) as error:
        parse_xlsx(_workbook(sheet), Builder())
    assert error.value.code == code and not error.value.details
    assert sheet not in str(error.value)


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (_cell("无首格", "<w:vMerge/>"), ErrorCode.DOC_CORRUPT),
        (_cell("无效", '<w:vMerge w:val="invalid"/>'), ErrorCode.DOC_CORRUPT),
        (_cell("错列", '<w:gridSpan w:val="-1"/>'), ErrorCode.DOC_CORRUPT),
        (_cell("超限", '<w:gridSpan w:val="88888"/>'), ErrorCode.DOC_LIMIT),
        (
            _cell("错列", '<w:gridSpan w:val="2"/><w:vMerge w:val="restart"/>')
            + "</w:tr><w:tr>"
            + _cell("", "<w:vMerge/>"),
            ErrorCode.DOC_CORRUPT,
        ),
        ("<w:tc><w:tbl/></w:tc>", ErrorCode.DOC_UNSUPPORTED),
    ],
)
def test_invalid_word_tables(body: str, code: ErrorCode) -> None:
    """表格合并需要明确锚点和正确的网格跨度。

    拒绝无法可靠定位的嵌套表格，错误不包含原文。
    """
    with pytest.raises(DomainError) as error:
        parse_docx(_document(f"<w:tbl><w:tr>{body}</w:tr></w:tbl>"), Builder())
    assert error.value.code == code and body not in str(error.value)


@pytest.mark.parametrize(
    ("prefix", "suffix"),
    [
        ("<w:sdt><w:sdtContent>", "</w:sdtContent></w:sdt>"),
        ("<w:customXml>", "</w:customXml>"),
    ],
    ids=["control", "custom"],
)
@pytest.mark.parametrize("level", ["table", "row", "cell"])
def test_word_wrapped_table_content(level: str, prefix: str, suffix: str) -> None:
    """拒绝被容器包裹而无法可靠定位的表行、单元格和段落。

    表头和相邻数值保证旧实现仍能输出非空表格。隐藏的空格也占列，
    忽略整格会让后续数值指向错误表头。
    """
    header = "<w:tr><w:trPr><w:tblHeader/></w:trPr>" + _cell("产量") + _cell("库存") + "</w:tr>"
    if level == "table":
        wrapped = prefix + "<w:tr>" + _cell("237") + _cell("1") + "</w:tr>" + suffix
    else:
        if level == "row":
            first = prefix + _cell("") + suffix
        else:
            first = "<w:tc>" + prefix + _paragraph("237") + suffix + "<w:p/></w:tc>"
        wrapped = "<w:tr>" + first + _cell("58") + "</w:tr>"
    data = _document("<w:tbl>" + header + wrapped + "</w:tbl>")
    validate_upload("样本.docx", _DOCX, data)
    with pytest.raises(DomainError) as failure:
        parse_docx(data, Builder())
    assert failure.value.code == ErrorCode.DOC_UNSUPPORTED


def test_word_nested_paragraph_in_textbox() -> None:
    """文本框内的段落不可并入同一个正文定位。

    文本框及兼容副本可能同时存在，直接拼接会制造重复数字。
    """
    body = (
        "<w:p><w:r><w:t>正文</w:t><w:pict><w:txbxContent>"
        + _paragraph("237")
        + "</w:txbxContent></w:pict></w:r></w:p>"
    )
    with pytest.raises(DomainError) as failure:
        parse_docx(_document(body), Builder())
    assert failure.value.code == ErrorCode.DOC_UNSUPPORTED


def test_word_inline_controls_and_tab_positions() -> None:
    """保留行内控件和真实制表符，忽略制表位格式声明。

    仅含行内内容的控件不影响段落定位，不能与表格包装混淆。
    """
    body = (
        '<w:p><w:pPr><w:tabs><w:tab w:val="left" w:pos="720"/></w:tabs></w:pPr>'
        "<w:sdt><w:sdtContent><w:r><w:t>数量</w:t><w:tab/><w:t>237</w:t></w:r>"
        "</w:sdtContent></w:sdt></w:p>"
    )
    out = Builder()
    parse_docx(_document(body), out)
    assert out.finish("docx").blocks[0].text == "数量\t237"


@pytest.mark.parametrize("name", ["docx", "xlsx"])
def test_no_empty_success(name: str) -> None:
    """只有空表格或空白段落时不可成功。

    终结解析的公共约束对两种格式一致生效。
    """
    out = Builder()
    if name == "docx":
        parse_docx(_document("<w:p/><w:tbl><w:tr>" + _cell("") + "</w:tr></w:tbl>"), out)
    else:
        parse_xlsx(_workbook("<sheetData/>"), out)
    with pytest.raises(DomainError) as error:
        out.finish("xlsx" if name == "xlsx" else "docx")
    assert error.value.code == ErrorCode.DOC_CORRUPT


def test_office_corruption_and_unsafe_links() -> None:
    """破损 ZIP 或 XML、文档类型、宏、外链和超限公式都拒绝。

    分别断言入口处的 ZIP 安全预检和解析部件的局部校验。
    """
    for data in (b"PK", _document("<w:p"), _zip({"word/document.xml": "<broken/>"})):
        with pytest.raises(DomainError) as error:
            parse_docx(data, Builder())
        assert error.value.code == ErrorCode.DOC_CORRUPT
    dtd = _zip({"word/document.xml": "<!DOCTYPE doc><doc/>"})
    with pytest.raises(DomainError) as error:
        parse_docx(dtd, Builder())
    assert error.value.code == ErrorCode.DOC_UNSUPPORTED
    macro = _manifest("word/document.xml", _DOCX)
    macro.update(
        {"word/document.xml": f'<w:document xmlns:w="{_WORD}"/>', "word/vbaProject.bin": "X"}
    )
    with pytest.raises(DomainError) as error:
        validate_upload("a.docx", _DOCX, _zip(macro))
    assert error.value.code == ErrorCode.DOC_UNSUPPORTED
    for link in ("https://invalid.example/a.xml", "../a.xml", "worksheets/a.txt"):
        with pytest.raises(DomainError) as error:
            parse_xlsx(_workbook("<sheetData/>", target=link), Builder())
        assert error.value.code == ErrorCode.DOC_UNSUPPORTED
    for expr in ("HYPERLINK(&quot;https://invalid.example&quot;)", "[book]Sheet1!A1", "A" * 8200):
        data = _workbook(f"<sheetData><row><c><f>{expr}</f></c></row></sheetData>")
        with pytest.raises(DomainError) as error:
            validate_upload("a.xlsx", _XLSX, data)
        assert error.value.code in (ErrorCode.DOC_UNSUPPORTED, ErrorCode.DOC_LIMIT)


@pytest.mark.parametrize("contents", ["<v>1</v><v>2</v>", "<f> </f>", "<v>&#65533;</v>"])
def test_ambiguous_or_unusable_values_rejected(contents: str) -> None:
    """重复值、空公式、替代字符都不得产生可供引用的有效内容。

    损坏数据使用稳定错误码，也不能产生部分结果。
    """
    data = _workbook(f"<sheetData><row><c>{contents}</c></row></sheetData>")
    with pytest.raises(DomainError) as failure:
        parse_xlsx(data, Builder())
    assert failure.value.code == ErrorCode.DOC_CORRUPT


def test_missing_or_invalid_office_parts() -> None:
    """空正文、重复样式及悬空工作表关系必须失败。

    忽略与当前工作簿无关的普通样式关系，不读取其目标。
    """
    style = '<w:style w:styleId="same" w:type="paragraph"/>'
    for parts in (
        {"word/document.xml": f'<w:document xmlns:w="{_WORD}"/>'},
        {
            "word/document.xml": f'<w:document xmlns:w="{_WORD}"><w:body/></w:document>',
            "word/styles.xml": f'<w:styles xmlns:w="{_WORD}">{style}{style}</w:styles>',
        },
    ):
        with pytest.raises(DomainError) as failure:
            parse_docx(_zip(parts), Builder())
        assert failure.value.code == ErrorCode.DOC_CORRUPT
    book = f'<workbook xmlns="{_BOOK}" xmlns:r="{_REL}"><sheets>'
    sheet = '<sheet name="表" r:id="tab"/>'
    rel = f'<Relationship Id="tab" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/>'
    for sheets, links in (("", rel), (sheet, ""), (sheet, rel + rel), (sheet * 2, rel)):
        data = _zip(
            {
                "xl/workbook.xml": book + sheets + "</sheets></workbook>",
                "xl/_rels/workbook.xml.rels": (
                    f'<Relationships xmlns="{_PACKAGE}relationships">{links}</Relationships>'
                ),
                "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{_BOOK}"><sheetData/></worksheet>',
            }
        )
        with pytest.raises(DomainError) as failure:
            parse_xlsx(data, Builder())
        assert failure.value.code == ErrorCode.DOC_CORRUPT


def test_hidden_sheet_and_merge_placeholders() -> None:
    """保留隐藏标记的警告及真实合并锚点，忽略延续格的格式占位。

    没有写入任何锚点的空合并范围标记异常，不创建虚构的单元格。
    """
    original = _workbook(
        '<sheetData><row><c r="A1"><v>1</v></c><c r="B1"/></row></sheetData>'
        '<mergeCells><mergeCell ref="A1:B1"/><mergeCell ref="D2:E3"/></mergeCells>'
    )
    with zipfile.ZipFile(io.BytesIO(original)) as zip_file:
        parts = {p: zip_file.read(p).decode() for p in zip_file.namelist()}
    parts["xl/workbook.xml"] = parts["xl/workbook.xml"].replace("<sheet ", "<sheet state='hidden' ")
    out = Builder()
    parse_xlsx(_zip(parts), out)
    sheet = out.finish("xlsx").blocks[0]
    assert len(sheet.cells) == 1 and sheet.cells[0].col_span == 2
    assert {"HIDDEN_SHEET", "EMPTY_MERGE_ANCHOR"} <= {x.code for x in out.warnings}


def test_extreme_cell_or_repeated_header_fails_closed() -> None:
    """限制单元格文本长度、网格偏移和重复表头的累计跨度。

    即使 ZIP 体积较小，也不能无限展开表格坐标。
    """
    long_text = "长" * 65537
    huge_header = (
        "<w:tr><w:trPr><w:tblHeader/></w:trPr>"
        + _cell("列", '<w:gridSpan w:val="16384"/>')
        + "</w:tr>"
    )
    cases = [
        _cell(long_text),
        '<w:trPr><w:gridBefore w:val="16384"/></w:trPr>' + _cell("列"),
        huge_header * 7,
    ]
    for case in cases:
        body = case if case.startswith("<w:tr>") else "<w:tr>" + case + "</w:tr>"
        with pytest.raises(DomainError) as failure:
            parse_docx(_document("<w:tbl>" + body + "</w:tbl>"), Builder())
        assert failure.value.code == ErrorCode.DOC_LIMIT
    data = _workbook(f'<sheetData><row><c t="str"><v>{long_text}</v></c></row></sheetData>')
    with pytest.raises(DomainError) as failure:
        parse_xlsx(data, Builder())
    assert failure.value.code == ErrorCode.DOC_LIMIT
