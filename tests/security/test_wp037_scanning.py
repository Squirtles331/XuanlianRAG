"""WP-037 隔离上传安全检查。

只用内存里的虚构原件，不调用杀毒服务、解析器或网络。授权和扫描回执另有服务测试。
"""

import io
import stat
import struct
import zipfile
import zlib
from collections.abc import Callable

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog import scanning
from industrial_ai.knowledge.catalog.scanning import MAX_BYTES, validate_upload

pytestmark = pytest.mark.security
_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006/"


class _Stream(io.BytesIO):
    """模拟只支持顺序写入的 ZIP 输出。

    标准库写入数据描述符时会走这条分支。
    """

    def seek(self, *args: int, **kwargs: int) -> int:
        """禁止覆盖已输出的标头。

        抛出标准库判定顺序写入所需的可预期错误。
        """
        raise io.UnsupportedOperation("仅允许追加")


def _office(
    *extra: tuple[str | zipfile.ZipInfo, bytes],
    book: bool = False,
    streamed: bool = False,
    stored: bool = False,
) -> bytes:
    """生成只含一个主文档的最小 Office 合同样本。

    可加入额外部件，所有文件名均为测试常量，ZIP 从不解压到磁盘。
    """
    target, mime = ("xl/workbook.xml", _XLSX) if book else ("word/document.xml", _DOCX)
    buf = _Stream() if streamed else io.BytesIO()
    mode = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(buf, "w", mode) as archive:
        archive.writestr(
            "[Content_Types].xml",
            f'<Types xmlns="{_PACKAGE}content-types">'
            f'<Override PartName="/{target}" ContentType="{mime}.main+xml"/></Types>',
        )
        archive.writestr(
            "_rels/.rels",
            f'<Relationships xmlns="{_PACKAGE}relationships">'
            f'<Relationship Type="{_REL}officeDocument" Target="{target}" Id="rId1"/>'
            "</Relationships>",
        )
        archive.writestr(
            target,
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"/>'
            if book
            else '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>虚构说明</w:t></w:r></w:p></w:body></w:document>",
        )
        for name, data in extra:
            archive.writestr(name, data)
    return buf.getvalue()


def _blocked(filename: str, media: str, data: bytes, code: ErrorCode) -> None:
    """确保拒绝时只输出脱敏的领域错误。

    内容、显示文件名和底层异常不能进入问题详情，也不应触发自动重试。
    """
    with pytest.raises(DomainError) as error:
        validate_upload(filename, media, data)
    assert error.value.code == code
    assert not error.value.retryable
    assert not error.value.details
    assert error.value.message == "文档格式、安全检查或资源限制未通过"


@pytest.mark.parametrize(
    ("filename", "media", "data"),
    [
        ("记录.TXT", "text/plain", "虚构记录".encode()),
        ("项目-1.md", "text/markdown", b"\xef\xbb\xbf# Title\n"),
        ("试验 2.csv", "text/csv", b"a,b\r\nc,\td"),
        ("图样.pdf", "application/pdf", b"%PDF-1.7\n1 0 obj << /Type/Page >> endobj\n%%EOF\n"),
        ("操作指南（新版）.docx", _DOCX, _office(("word/media/t.png", b"\x89PNG\r\n\x1a\n"))),
        (
            "工艺.xlsx",
            _XLSX,
            _office(
                ("xl/worksheets/", b""),
                ("xl/worksheets/sheet1.xml", b"<sheet><c><f>SUM(A1:A3)</f><v>6</v></c></sheet>"),
                book=True,
                streamed=True,
            ),
        ),
        ("未压缩.docx", _DOCX, _office(stored=True)),
    ],
)
def test_allowed_inputs(filename: str, media: str, data: bytes) -> None:
    """六种受支持的原件可通过本地结构检查。

    空返回值不会充当下游安全扫描证明。
    """
    check: Callable[[str, str, bytes], object] = validate_upload
    assert check(filename, media, data) is None


@pytest.mark.parametrize(
    "filename",
    [
        ".txt",
        "../报告.txt",
        r"C:\资料\报告.txt",
        "附件.txt:资料.txt",
        "NUL.txt",
        "lpt1.txt",
        "资料.txt.",
        " 资料.txt",
        "资料．txt",
        "资料\u202etxt.txt",
        "资料\x00.txt",
        "控制%2f.txt",
        "未批准.exe",
        "多" * 256 + ".txt",
    ],
)
def test_unsafe_names(filename: str) -> None:
    """显示名不能兼用路径、设备名或附加流。

    同时限制视觉混淆字符、未知格式和超长名称。
    """
    _blocked(filename, "text/plain", b"abc", ErrorCode.DOC_UNSUPPORTED)


@pytest.mark.parametrize("media", [None, 37, b"text/plain"])
def test_invalid_metadata(media: str) -> None:
    """覆盖绕过接口合同后直接调用业务函数时的错误类型。

    即使参数来自未进行类型检查的内部调用者，也要按业务错误返回。
    """
    _blocked("文件.txt", media, b"data", ErrorCode.DOC_UNSUPPORTED)


@pytest.mark.parametrize(
    ("filename", "media", "payload", "code"),
    [
        ("a.txt", "text/csv", b"a", ErrorCode.DOC_UNSUPPORTED),
        ("a.txt", "text/plain", b"", ErrorCode.DOC_CORRUPT),
        ("a.txt", "text/plain", b"\xff\x00", ErrorCode.DOC_CORRUPT),
        ("a.txt", "text/plain", b"abc\x00", ErrorCode.DOC_CORRUPT),
        ("a.txt", "text/plain", b"\xef\xbb\xbf%PDF-1.7", ErrorCode.DOC_UNSUPPORTED),
        ("a.pdf", "application/pdf", b"%PDF-1.4", ErrorCode.DOC_CORRUPT),
        ("a.pdf", "application/pdf", b"%PDF-1.4\n/Type /Pages\n%%EOF", ErrorCode.DOC_CORRUPT),
        ("a.docx", _DOCX, b"PK\x03\x04", ErrorCode.DOC_CORRUPT),
        ("a.docx", _DOCX, _office(book=True), ErrorCode.DOC_CORRUPT),
        ("a.docx", _DOCX, _office()[:-1], ErrorCode.DOC_CORRUPT),
    ],
)
def test_invalid_headers(filename: str, media: str, payload: bytes, code: ErrorCode) -> None:
    """拒绝任一层的格式不一致。

    同属一个容器格式的文档也必须确认预期的主部件。
    """
    _blocked(filename, media, payload, code)


@pytest.mark.parametrize(
    "key", [b"/Encrypt", b"/ObjStm", b"/OpenAction", b"/JavaScript", b"/J#53", b"/URI"]
)
def test_pdf_unsafe_objects(key: bytes) -> None:
    """拒绝主动动作、隐藏对象与加密标志。

    PDF 名称中的十六进制表示不能使同一键得到不同结论。
    """
    data = b"%PDF-1.5\n/Type /Page\n" + key + b"\n%%EOF"
    _blocked("样本.pdf", "application/pdf", data, ErrorCode.DOC_UNSUPPORTED)


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("../资料.xml", b"<r/>"),
        ("/绝对.xml", b"<r/>"),
        (r"word\..\资料.xml", b"<r/>"),
        ("word/%2e%2e/资料.xml", b"<r/>"),
        ("Word/Document.xml", b"<r/>"),
        ("word/vbaProject.bin", b"data"),
        ("word/附件.zip", b"PK\x03\x04"),
        ("word/extra.xml", b'<Default ContentType="application/macroEnabled"/>'),
        ("word/extra.xml", b'<Override ContentType="application/vnd.ms-office.vbaProject"/>'),
        ("word/extra.xml", b"<r><oleObject/></r>"),
        ("word/extra.xml", b"<r><instrText/></r>"),
        ("word/extra.xml", b"<!DOCTYPE root><root/>"),
        ("word/extra.xml", b'<?xml-stylesheet href="data" ?><root/>'),
        ("word/extra.xml", b"<r><f>HYPER&#76;INK(1)</f></r>"),
        ("word/extra.xml", b"<r><f><inner/></f></r>"),
        ("word/extra.xml", b"<r><f>[other]sheet!A1</f></r>"),
        ("word/extra.xml", b'<r xml:base="https://invalid"/>'),
        ("word/_rels/document.xml.rels", b'<Relationship TargetMode="External" Target="X"/>'),
        ("word/_rels/document.xml.rels", b'<Relationship Target="https&#58;//invalid"/>'),
    ],
)
def test_unsafe_office_parts(name: str, data: bytes) -> None:
    """逐项确认恶意路径、宏标志、外部引用和 XML 指令均被拒绝。

    即使附加部件与主文档没有关系，也必须在隔离区扫描。
    """
    _blocked("文件.docx", _DOCX, _office((name, data)), ErrorCode.DOC_UNSUPPORTED)


def test_symlink_and_corruption() -> None:
    """验证符号链接和损坏数据不会按普通成员处理。

    CRC、XML 结构与图片魔数各有独立反例。
    """
    link = zipfile.ZipInfo("word/link.xml")
    link.create_system = 3
    link.external_attr = stat.S_IFLNK << 16
    _blocked("文件.docx", _DOCX, _office((link, b"<r/>")), ErrorCode.DOC_UNSUPPORTED)
    for bad in (
        _office(stored=True).replace(b"<Types", b"<Other", 1),
        _office(("word/x.xml", b"<r>")),
        _office(("word/x.jpg", b"<r/>")),
    ):
        _blocked("文件.docx", _DOCX, bad, ErrorCode.DOC_CORRUPT)


def test_wrong_declared_size() -> None:
    """核对解压实际长度，不能只信目录声明和截断内容的校验和。

    样本的前四个字节构成完整 XML，实际多出的内容也要触发失败。
    """
    data = bytearray(_office(("word/long.xml", b"<r/>tail")))
    # 将两处元数据改成合法前缀的长度和校验和，压缩流仍保留额外数据。
    # 这条用例仅操作合成内存文件，不向真实服务提交。
    local, central = data.rfind(b"PK\x03\x04"), data.rfind(b"PK\x01\x02")
    for pos in (local + 14, central + 16):
        struct.pack_into("<I", data, pos, zlib.crc32(b"<r/>"))
        struct.pack_into("<I", data, pos + 8, 4)
    _blocked("文件.docx", _DOCX, bytes(data), ErrorCode.DOC_CORRUPT)


def test_archive_header_integrity() -> None:
    """核查本地文件头、流式描述符、卷号及目录与首个文件的位置。

    任何视图不一致都要在交给文档处理端之前拒绝。
    """
    streamed = _office(streamed=True)
    for data, offset in (
        (_office(), 8),
        (_office(), 18),
        (_office(), -18),
        (streamed, streamed.find(b"PK\x07\x08") + 4),
    ):
        bad = bytearray(data)
        bad[offset] ^= 1
        _blocked("文档.docx", _DOCX, bytes(bad), ErrorCode.DOC_CORRUPT)
    malformed = bytearray(_office())
    malformed[malformed.find(b"PK\x01\x02") + 42] = 1
    _blocked("文档.docx", _DOCX, bytes(malformed), ErrorCode.DOC_CORRUPT)
    _blocked("文档.docx", _DOCX, _office(("word/d/", b"x")), ErrorCode.DOC_CORRUPT)
    encrypted = bytearray(_office())
    encrypted[encrypted.find(b"PK\x01\x02") + 8] |= 1
    _blocked("文档.docx", _DOCX, bytes(encrypted), ErrorCode.DOC_UNSUPPORTED)


def test_manifest_and_primary_part() -> None:
    """主部件、内容类型、根关系都要与扩展名一致。

    各样本重新封装以确保 CRC 和长度合法，只破坏一处语义。
    """
    with zipfile.ZipFile(io.BytesIO(_office())) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    for name, wrong in (
        ("word/document.xml", b"<workbook/>"),
        ("[Content_Types].xml", parts["[Content_Types].xml"].replace(b"main", b"other")),
        ("_rels/.rels", parts["_rels/.rels"].replace(b"word/document", b"word/other")),
        ("_rels/.rels", parts["_rels/.rels"].replace(b"officeDocument", b"style")),
    ):
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w") as modified:
            for key, content in parts.items():
                modified.writestr(key, wrong if key == name else content)
        _blocked("文件.docx", _DOCX, target.getvalue(), ErrorCode.DOC_CORRUPT)


def test_resource_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """分别覆盖原始字节、展开比例、项数、深度、页面与累计耗时。

    只生成小型压缩样本。时间限制使用可重复的时钟输入。
    """
    _blocked("文件.txt", "text/plain", b"a" * (MAX_BYTES + 1), ErrorCode.DOC_LIMIT)
    _blocked("文件.docx", _DOCX, _office(("x.xml", b"a" * 100_000)), ErrorCode.DOC_LIMIT)
    _blocked("文件.docx", _DOCX, _office(("x.xml", b"<r>" * 129)), ErrorCode.DOC_LIMIT)
    for large in (b"<f>" + b"12345" * 1639, b'<r xmlns="' + b"1234" * 129 + b'"/>'):
        _blocked("文件.docx", _DOCX, _office(("x.xml", large), stored=True), ErrorCode.DOC_LIMIT)
    many = _office(*[(f"d/{n}.xml", b"<r/>") for n in range(510)])
    _blocked("文件.docx", _DOCX, many, ErrorCode.DOC_LIMIT)
    for part in (b"/Type/Page " * 257, b"/Type/Page /Count 257"):
        data = b"%PDF-1.4\n" + part + b"\n%%EOF"
        _blocked("文件.pdf", "application/pdf", data, ErrorCode.DOC_LIMIT)
    clock = iter([0, 10])
    monkeypatch.setattr(scanning, "monotonic", lambda: next(clock))
    _blocked("文件.txt", "text/plain", b"test", ErrorCode.DOC_LIMIT)


def test_combined_part_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """多个分别合格的部件仍须受同一个展开总额约束。

    仅在测试作用域缩小限额，在边界上核对等于上限与多一字节的不同结果。
    """
    data = _office(("word/extra.xml", b"<r/>"))
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        total = sum(part.file_size for part in archive.infolist())
    monkeypatch.setattr(scanning, "_MAX_TOTAL", total)
    validate_upload("说明.docx", _DOCX, data)
    monkeypatch.setattr(scanning, "_MAX_TOTAL", total - 1)
    _blocked("说明.docx", _DOCX, data, ErrorCode.DOC_LIMIT)
