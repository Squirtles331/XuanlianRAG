"""M12 PDF 文本层、真实页坐标和跨页表格合同。

测试动态生成交叉引用表、中文字体映射和页面图元，完全不依赖外部文件、网络或模型。
"""

import base64
import zlib

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.scanning import validate_upload
from industrial_ai.knowledge.parser.contracts import Builder
from industrial_ai.knowledge.parser.pdf import parse_pdf

pytestmark = pytest.mark.contract


def _text(x: int, y: int, value: str) -> bytes:
    """把可预测坐标和虚构汉字编码为真实页面内容指令。

    测试用的字形号与双字节编码一致，实际提取仍由嵌入的字符映射完成。
    """
    encoded = value.encode("utf-16-be").hex()
    return f"BT /F 12 Tf {x} {y} Td <{encoded}> Tj ET\n".encode()


def _stream(content: bytes) -> bytes:
    """生成有精确长度的 PDF 流对象。

    流尾换行不计入实际字节长度。
    """
    return f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream"


def _document(*pages: bytes, filters: bytes = b"", attrs: bytes = b"") -> bytes:
    """建立独立的两字节字符映射、页面树和有效交叉引用表。

    内容坐标为 PDF 原始的左下角坐标，页面宽 600、高 800。嵌入一张灰度图
    以真实验证无文本层的扫描件路径，页面仅在调用相应绘图指令时才包含该图。
    """
    kids = b" ".join(f"{7 + 2 * i} 0 R".encode() for i in range(len(pages)))
    entries = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [" + kids + f"] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type0 /BaseFont /Sample /Encoding /Identity-H "
        b"/DescendantFonts [4 0 R] /ToUnicode 5 0 R >>",
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Sample /DW 1000 "
        b"/FontDescriptor << /FontName /Sample /FontBBox [0 0 1000 1000] /Descent 0 >> "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> >>",
        _stream(
            b"begincmap\n1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
            b"3 beginbfrange\n<0020> <007E> <0020>\n<4E00> <9FFF> <4E00>\n"
            b"<FFFD> <FFFD> <FFFD>\nendbfrange\nendcmap"
        ),
        b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray "
        b"/BitsPerComponent 8 /Length 1 >>\nstream\n\x00\nendstream",
    ]
    for content in pages:
        entries.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] "
            b"/Resources << /Font << /F 3 0 R >> /XObject << /Pic 6 0 R >> >> "
            + attrs
            + f" /Contents {len(entries) + 2} 0 R >>".encode()
        )
        entries.append(_stream(content).replace(b"<< /Length", b"<< " + filters + b" /Length", 1))

    raw = bytearray(b"%PDF-1.7\n")
    offsets = []
    for index, entry in enumerate(entries, 1):
        offsets.append(len(raw))
        raw.extend(f"{index} 0 obj\n".encode() + entry + b"\nendobj\n")
    start = len(raw)
    raw.extend(f"xref\n0 {len(entries) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        raw.extend(f"{offset:010} 00000 n \n".encode())
    raw.extend(f"trailer\n<< /Root 1 0 R /Size {len(entries) + 1} >>\n".encode())
    raw.extend(f"startxref\n{start}\n%%EOF\n".encode())
    return bytes(raw)


def _table(y: int, item: str, amount: str, *, merged: bool = False) -> bytes:
    """在指定页高处绘制有界线的两列表。

    可选第二行横向合并，验证未绘制的隔线不会创建虚构空值。
    """
    body = f"40 {y} 260 60 re S 40 {y + 30} m 300 {y + 30} l S ".encode()
    body += f"170 {y + 30 if merged else y} m 170 {y + 60} l S\n".encode()
    body += _text(50, y + 40, "项目") + _text(180, y + 40, "金额")
    return body + _text(50, y + 10, item) + (_text(180, y + 10, amount) if not merged else b"")


def sample_pdf() -> bytes:
    """输出两页中文 PDF 供实库测试复用。

    按交错顺序绘制两栏，续表在次页页首重复第一行表头，原始数字包含负号和小数。
    """
    return _document(
        _text(40, 720, "左栏上")
        + _text(340, 720, "右栏上")
        + _text(40, 690, "左栏下")
        + _text(340, 690, "右栏下")
        + _table(40, "设备", "-12.50"),
        _table(690, "材料", "0.00"),
    )


def test_columns_and_continuation_header_reference() -> None:
    """中文双栏按阅读方向排序，续表仅继承与上页一致的表头引用。

    验证左上原点转换、跨页页号、物理行序、重复表头和数值字符串。
    """
    data = sample_pdf()
    validate_upload("样例.pdf", "application/pdf", data)
    out = Builder()
    parse_pdf(data, out)
    doc = out.finish("pdf")
    assert [(page.page, page.width, page.height) for page in doc.pages] == [
        (1, 600, 800),
        (2, 600, 800),
    ]
    assert [b.text for b in doc.blocks if b.kind == "paragraph"] == [
        "左栏上",
        "左栏下",
        "右栏上",
        "右栏下",
    ]
    assert doc.blocks[0].bbox == (40, 68, 76, 80)
    assert [b.order for b in doc.blocks] == list(range(1, 7))
    first, second = doc.blocks[4:]
    assert first.table_id == second.table_id and first.locator != second.locator
    assert first.page == 1 and second.page == 2
    assert first.bbox == (40, 700, 300, 760) and second.bbox == (40, 50, 300, 110)
    assert [c.text for c in first.cells] == ["项目", "金额", "设备", "-12.50"]
    assert [c.text for c in second.cells] == ["项目", "金额", "材料", "0.00"]
    assert [c.row for c in second.cells] == [3, 3, 4, 4]
    assert second.cells[0].header and second.cells[1].header
    assert second.cells[3].header_ref == first.cells[1].locator
    assert second.cells[3].bbox == (170, 80, 300, 110) and second.cells[3].page == 2
    assert {w.code for w in doc.warnings} == {"PDF_TABLE_HEADER_INFERRED", "PDF_TABLE_CONTINUATION"}
    again = Builder()
    parse_pdf(data, again)
    assert again.finish("pdf") == doc


def test_separate_tables_and_merged_cells() -> None:
    """同页多表与非边缘同名表不自动拼接。

    横向和纵向合并区域都只登记一个左上角位置。
    """
    vertical = (
        b"40 500 260 90 re S 40 560 m 300 560 l S 170 530 m 300 530 l S "
        b"170 500 m 170 590 l S\n"
        + _text(50, 570, "分类")
        + _text(180, 570, "产值")
        + _text(50, 530, "合并")
        + _text(180, 540, "1")
        + _text(180, 510, "2")
    )
    first = vertical + _table(40, "小计", "", merged=True)
    second = _table(350, "统计", "10")
    out = Builder()
    parse_pdf(_document(first, second), out)
    doc = out.finish("pdf")
    assert len({b.table_id for b in doc.blocks}) == 3
    a, b, c = doc.blocks
    assert len(a.cells) == 5 and a.cells[2].text == "合并" and a.cells[2].row_span == 2
    assert len(b.cells) == 3 and b.cells[-1].col_span == 2 and b.cells[-1].text == "小计"
    assert b.cells[-1].header_ref is None and c.cells[-1].header_ref == c.cells[1].locator


_SCAN = b"q 600 0 0 800 0 0 cm /Pic Do Q"


def test_partial_scan_preserves_actual_pages_and_warns() -> None:
    """混合文档原始空页和扫描页均占页号，不错认后续出处。

    只提取真实文字，明确记录未解析的图像所在页。
    """
    out = Builder()
    parse_pdf(_document(_SCAN, b"", _text(10, 500, "中文")), out)
    ir = out.finish("pdf")
    assert len(ir.pages) == 3 and len(ir.blocks) == 1 and ir.blocks[0].page == 3
    assert [(w.code, w.locator) for w in ir.warnings] == [
        ("PDF_IMAGE_NOT_PARSED", "pdf/p1"),
        ("PDF_NO_TEXT_LAYER", "pdf/p1"),
        ("PDF_NO_TEXT_LAYER", "pdf/p2"),
    ]


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (_document(_SCAN), ErrorCode.DOC_UNSUPPORTED),
        (_document(b""), ErrorCode.DOC_UNSUPPORTED),
        (_document(_text(40, 710, "\ufffd")), ErrorCode.DOC_CORRUPT),
        (_document(_text(40, 710, "\x01")), ErrorCode.DOC_CORRUPT),
        (
            _document(_text(40, 710, "空"), attrs=b"/CropBox [100 0 500 300]"),
            ErrorCode.DOC_UNSUPPORTED,
        ),
        (_document(b"", attrs=b"/UserUnit 2"), ErrorCode.DOC_UNSUPPORTED),
        (_document(b"").replace(b"/Count 1", b"/Count 0"), ErrorCode.DOC_CORRUPT),
        (_document(b"").replace(b"/Count 1", b"/Count 2"), ErrorCode.DOC_CORRUPT),
        (_document(*([b""] * 257)), ErrorCode.DOC_LIMIT),
        (_document(b"").replace(b"/Root", b"/Encrypt 9 0 R /Root"), ErrorCode.DOC_UNSUPPORTED),
        (b"%PDF-1.7\nsecret /Type /Page\n%%EOF", ErrorCode.DOC_CORRUPT),
        (b"%PDF-1.7\nsecret", ErrorCode.DOC_CORRUPT),
        (b"x" * (8 * 1024 * 1024 + 1), ErrorCode.DOC_LIMIT),
        (
            _document(zlib.compress(b" " * 500_000), filters=b"/Filter /FlateDecode"),
            ErrorCode.DOC_LIMIT,
        ),
        (
            _document(zlib.compress(b"BT ET")[:-2], filters=b"/Filter /FlateDecode"),
            ErrorCode.DOC_CORRUPT,
        ),
        (_document(b"12", filters=b"/Filter /Unsupported"), ErrorCode.DOC_UNSUPPORTED),
    ],
    ids=[
        "scan",
        "blank",
        "replacement",
        "invalid",
        "crop",
        "units",
        "zero-pages",
        "bad-count",
        "page-limit",
        "encrypted",
        "broken",
        "eof",
        "oversize",
        "ratio",
        "truncated",
        "filter",
    ],
)
def test_never_returns_empty_or_unsafe_result(content: bytes, code: ErrorCode) -> None:
    """损坏、加密、编码缺失、纯图片及资源超限不允许空成功。

    返回受控错误码且不能附带原文与底层失败详情。
    """
    with pytest.raises(DomainError) as exc:
        parse_pdf(content, Builder())
    assert exc.value.code == code and not exc.value.retryable
    assert "secret" not in str(exc.value)


@pytest.mark.parametrize("algorithm", ["Flate", "A85", "Hex"])
def test_bounded_content_streams(algorithm: str) -> None:
    """确认直接内容流预检仍支持常见单层和双层编码。

    先限制膨胀率，再将有限字节交给 PDF 字形解释器读取。
    """
    body = _text(14, 31, "原件")
    if algorithm == "A85":
        content = base64.a85encode(zlib.compress(body)) + b"~>"
        filters = b"/Filter [/ASCII85Decode /FlateDecode]"
    elif algorithm == "Hex":
        content = body.hex().encode() + b">"
        filters = b"/Filter /ASCIIHexDecode"
    else:
        content = zlib.compress(body)
        filters = b"/Filter /FlateDecode"
    out = Builder()
    parse_pdf(_document(content, filters=filters), out)
    assert out.finish("pdf").blocks[0].text == "原件"


def test_untrusted_page_counts_and_stream_filters() -> None:
    """页数不一致、过长过滤链及损坏流不能跳过后继续交付部分原件。

    在原文件中等宽替换计数，确保测试进入真实页面树分支。
    """
    mismatch = _document(b"", b"").replace(b"/Count 2", b"/Count 1")
    bad_stream = _document(b"BT ET").replace(b"/Contents 8", b"/Contents 9")
    too_many = _document(b"12", filters=b"/Filter [/AHx /AHx /AHx]")
    predictor = _document(b"12", filters=b"/Filter /Fl /DecodeParms << /Predictor 12 >>")
    hidden = _document(zlib.compress(b"BT ET") + b"unknown", filters=b"/Filter /Fl")
    for data, expected in (
        (mismatch, ErrorCode.DOC_CORRUPT),
        (bad_stream, ErrorCode.DOC_CORRUPT),
        (too_many, ErrorCode.DOC_LIMIT),
        (predictor, ErrorCode.DOC_UNSUPPORTED),
        (hidden, ErrorCode.DOC_CORRUPT),
    ):
        with pytest.raises(DomainError) as error:
            parse_pdf(data, Builder())
        assert error.value.code == expected


def test_negative_complexity_limits() -> None:
    """密集表格和过多图元受限，防止小文件产生无法界定的输出规模。

    两个文档分别触发格数限制与绘图复杂度限制。
    """
    grid = b"".join(f"{i} 0 m {i} 600 l S 0 {i} m 600 {i} l S\n".encode() for i in range(0, 601, 5))
    for content in (grid + b"\n" + _text(22, 31, "表"), b"2 3 4 5 re S\n" * 780):
        with pytest.raises(DomainError) as failure:
            parse_pdf(_document(content), Builder())
        assert failure.value.code == ErrorCode.DOC_LIMIT


def test_malformed_grid_falls_back_to_located_text() -> None:
    """断裂内边线不提供虚构的数字归属。

    同页离页字形不纳入原件，背景矩形和不闭合斜线也不能成为表格。
    """
    content = (
        b"40 40 260 60 re S 170 40 m 170 100 l S 40 70 m 200 70 l S\n"
        b"15 15 m 32 77 l S 10 10 500 500 re f\n"
        + _text(50, 70, "已知")
        + _text(50, 45, "-0.50")
        + _text(620, 700, "离页")
    )
    out = Builder()
    parse_pdf(_document(content), out)
    doc = out.finish("pdf")
    assert [b.text for b in doc.blocks] == ["已知", "-0.50"]
    assert all(b.kind == "paragraph" and b.page == 1 and b.bbox for b in doc.blocks)
    assert any(w.code == "PDF_TABLE_AMBIGUOUS" for w in doc.warnings)


def test_adjacent_cell_boxes_and_sparse_out_of_order_text() -> None:
    """逐格绘制的边框可合并，分散的正文若上下不相交则按行归位。

    同一段保留字符间真实空格、编号和表格相对顺序。
    """
    content = (
        _text(350, 700, "1 A")
        + _text(350, 670, "2 B")
        + _text(20, 510, "3 C")
        + _text(20, 480, "4 D")
        + b"40 40 130 30 re S 170 40 130 30 re S 40 70 130 30 re S 170 70 130 30 re S\n"
        + _text(50, 80, "项目")
        + _text(180, 80, "金额")
        + _text(50, 50, "行")
        + _text(180, 50, "001.20")
    )
    out = Builder()
    parse_pdf(_document(content), out)
    doc = out.finish("pdf")
    assert [b.text for b in doc.blocks[:4]] == ["1 A", "2 B", "3 C", "4 D"]
    assert doc.blocks[4].cells[-1].text == "001.20"
