"""在隔离区对原件实施有界的本地格式检查。

仅检查文件结构与明显危险特征，不执行文档指令、不落盘或联网。
通过此处的检查仍需可信扫描与分级回执，后续解析也须独立限制资源。
"""

import io
import re
import stat
import struct
import unicodedata
import zipfile
import zlib
from time import monotonic
from typing import Never
from xml.parsers import expat

from industrial_ai.contracts.errors import DomainError, ErrorCode

# 未获得企业容量配置时使用固定工程上限。总展开量只计算实际校验通过的部件，
# 每个部件解压前同时检查单项比例，防止用无关的低压缩率附件稀释异常部件。
MAX_BYTES = 8 * 1024 * 1024
_MAX_TOTAL = 24 * 1024 * 1024
_MAX_RATIO = 100
_MAX_PARTS = 512
_MAX_PAGES = 256
_MAX_SECONDS = 5
_OFFICE = "application/vnd.openxmlformats-officedocument."
_TYPES = {
    "txt": "text/plain",
    "md": "text/markdown",
    "csv": "text/csv",
    "pdf": "application/pdf",
    "docx": _OFFICE + "wordprocessingml.document",
    "xlsx": _OFFICE + "spreadsheetml.sheet",
}
_MAIN = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml"}
_RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9]) *(?:\.|$)")


def _reject(code: ErrorCode = ErrorCode.DOC_UNSUPPORTED) -> Never:
    """统一脱敏失败出口。

    不把部件名、正文、底层库错误消息或服务器路径加入返回值。
    """
    raise DomainError(code, "文档格式、安全检查或资源限制未通过") from None


def _check_time(deadline: float) -> None:
    """按单次调用限制累计检查耗时。

    按部件和 XML 输入块协作检查，避免大量小部件累计拖长整个请求。
    """
    if monotonic() >= deadline:
        _reject(ErrorCode.DOC_LIMIT)


def _check_name(name: str) -> None:
    """拒绝平台相关的路径、设备名和混淆字符。

    同时适用于显示文件名和压缩包内的单个路径分量。
    """
    if (
        not 0 < len(name) <= 255
        or name != name.strip()
        or name.endswith(".")
        or ".." in name
        or unicodedata.normalize("NFKC", name) != name.replace("（", "(").replace("）", ")")
        or _RESERVED.match(name)
        or any(not c.isalnum() and c not in " _.-()[]（）【】" for c in name)
    ):
        _reject()


def _check_text(data: bytes) -> None:
    """识别有效的 UTF-8 文本，允许 BOM 和常见的换行与制表符。

    文本只作为数据传递，此处不渲染标记、访问链接或计算表格公式。
    """
    text = data.decode("utf-8-sig")
    if not text.strip() or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", text):
        _reject(ErrorCode.DOC_CORRUPT)
    if text.lstrip().startswith("%PDF-"):
        _reject()


def _check_pdf(data: bytes) -> None:
    """限制可直接检查页面和对象名称的 PDF 子集。

    拒绝加密、脚本、动作、附件和压缩对象字典。正文流由后续解析器单独限额。
    """
    if not re.match(rb"%PDF-(?:1\.[0-7]|2\.0)[\r\n]", data) or not data.rstrip().endswith(b"%%EOF"):
        _reject(ErrorCode.DOC_CORRUPT)
    # 在名称中用十六进制转义可以让同一个动作有多种拼法。保守拒绝转义名称，
    # 不在原件上做有损替换，也不对 PDF 流或对象执行任何操作。
    if re.search(
        rb"/(?:[^\s/()<>\[\]%#]*#[a-fA-F\d]{2}|JS\b|JavaScript\b|Launch\b|OpenAction\b"
        rb"|AA\b|URI\b|GoToR\b|GoToE\b|SubmitForm\b|ImportData\b|RichMedia\b|XFA\b"
        rb"|EmbeddedFile|Filespec\b|Encrypt\b|ObjStm\b|AcroForm\b)",
        data,
    ):
        _reject()
    pages = 0
    for item in re.finditer(rb"/Type\s*/Page\b|/Count\s+\+?(\d+)", data):
        count = item.group(1)
        if count is None:
            pages += 1
        if pages > _MAX_PAGES or (count and (len(count) > 6 or int(count) > _MAX_PAGES)):
            _reject(ErrorCode.DOC_LIMIT)
    if not pages:
        _reject(ErrorCode.DOC_CORRUPT)


class _Package:
    """用流式 XML 回调检查 Office 包的清单、关系和高风险元素。

    共享包级节点与深度限制，不为每个 XML 建立完整内存树。
    """

    def __init__(self, kind: str, deadline: float) -> None:
        """记录扩展名对应的主文档与限额。

        所有验证状态只在本次扫描内有效。
        """
        self.main = _MAIN[kind]
        self.root = self.main.rsplit("/", 1)[-1].removesuffix(".xml")
        self.content_type = _TYPES[kind] + ".main+xml"
        self.deadline = deadline
        self.has_type = self.has_relationship = False
        self.part = ""
        self.depth = self.nodes = 0
        self.formula: list[str] | None = None
        self.length = 0

    def _start(self, tag: str, attributes: dict[str, str]) -> None:
        """验证包关系、清单绑定和敏感 XML 元素。

        XML 解析器已经展开字符引用，检查不依赖调用方给出的命名空间前缀。
        """
        self.depth += 1
        self.nodes += 1
        if self.depth > 128 or self.nodes > 200_000 or len(attributes) > 128:
            _reject(ErrorCode.DOC_LIMIT)
        name = tag.rsplit("}", 1)[-1].lower()
        if self.part == self.main and self.depth == 1 and name != self.root:
            _reject(ErrorCode.DOC_CORRUPT)
        if "http://www.w3.org/XML/1998/namespace}base" in attributes:
            _reject()
        if name in {
            "oleobject",
            "altchunk",
            "instrtext",
            "fldsimple",
            "ddelink",
            "externalreference",
        }:
            _reject()
        if self.formula is not None:
            _reject()
        if name in {"f", "formula", "formula1", "formula2", "definedname"}:
            self.formula = []
            self.length = 0
        if name not in {"override", "default", "relationship"}:
            return
        kind = attributes.get("ContentType", "")
        relation = attributes.get("Type", "")
        marker_text = (kind + relation).lower()
        if any(
            marker in marker_text
            for marker in (
                "macro",
                "vba",
                "activex",
                "oleobject",
                "externallink",
                "attachedtemplate",
            )
        ):
            _reject()
        if (
            self.part == "[Content_Types].xml"
            and name == "override"
            and attributes.get("PartName") == "/" + self.main
        ):
            if self.has_type or kind != self.content_type:
                _reject(ErrorCode.DOC_CORRUPT)
            self.has_type = True
        if name == "relationship":
            target = attributes.get("Target", "")
            if (
                attributes.get("TargetMode", "Internal") != "Internal"
                or not target
                or target.startswith("//")
                or any(c in target for c in (":", "\\", "%", ".."))
            ):
                _reject()
            if self.part == "_rels/.rels" and relation.endswith("/officeDocument"):
                if self.has_relationship or target.removeprefix("/") != self.main:
                    _reject(ErrorCode.DOC_CORRUPT)
                self.has_relationship = True

    def _end(self, tag: str) -> None:
        """核查跨块公式中的外链与可执行引用。

        保留普通公式供后续读取缓存值，禁止求值与外部数据访问。
        """
        self.depth -= 1
        if self.formula is not None:
            expression = "".join(self.formula).upper()
            if re.search(
                r"\[|\||(?:WEBSERVICE|HYPERLINK|RTD|CALL|EXEC|REGISTER|DDE)\s*\(", expression
            ):
                _reject()
            self.formula = None

    def _characters(self, text: str) -> None:
        """只暂存公式检测所需的字符片段。

        其他文本直接丢弃，不作为业务解析结果传递。
        """
        if self.formula is not None:
            self.length += len(text)
            if self.length > 8192:
                _reject(ErrorCode.DOC_LIMIT)
            self.formula.append(text)

    def inspect(self, part: str, data: bytes) -> None:
        """在隔离内存内按部件类型检查字节。

        附件仅允许常见位图，所有 XML 均禁用 DTD 和处理指令。
        """
        self.part = part
        if part.lower().endswith((".jpg", ".jpeg", ".png")):
            magic = b"\x89PNG\r\n\x1a\n" if part.lower().endswith(".png") else b"\xff\xd8\xff"
            if not data.startswith(magic):
                _reject(ErrorCode.DOC_CORRUPT)
            return
        if not part.endswith((".xml", ".rels")):
            _reject()
        # 禁用声明的替代编码，避免 XML 解析器触达运行环境注册的任意编码。
        # 限定命名空间 URI，避免一个冗长声明在大量小元素中反复展开。
        parser = expat.ParserCreate(encoding="UTF-8", namespace_separator="}")
        parser.StartNamespaceDeclHandler = self._namespace
        parser.StartDoctypeDeclHandler = lambda *_: _reject()
        parser.ProcessingInstructionHandler = lambda *_: _reject()
        parser.StartElementHandler = self._start
        parser.EndElementHandler = self._end
        parser.CharacterDataHandler = self._characters
        for offset in range(0, len(data), 65536):
            _check_time(self.deadline)
            parser.Parse(data[offset : offset + 65536], False)
        parser.Parse(b"", True)

    @staticmethod
    def _namespace(prefix: str | None, uri: str | None) -> None:
        """限制命名空间展开所需的内存。

        标准 Office 命名空间均为短 URL，解除绑定时解析器可能传入空值。
        """
        if uri and len(uri) > 512:
            _reject(ErrorCode.DOC_LIMIT)


def _read_part(member: zipfile.ZipInfo, data: bytes, end: int) -> bytes:
    """交叉验证中央目录、本地标头与实际压缩流。

    ZipExtFile 会按声明长度截断输出，无法发现伪造短长度并配套前缀校验和的情况。
    此处最多多读一个展开字节，且要求流结束、无未消费尾部并复核 CRC。
    """
    offset = member.header_offset
    sig, flags, method, crc, compressed, size, names, extra = struct.unpack_from(
        "<4s2xHH4xIIIHH", data, offset
    )
    raw_name = data[offset + 30 : offset + 30 + names]
    start = offset + 30 + names + extra
    stop = start + member.compress_size
    if (
        sig != b"PK\x03\x04"
        or flags != member.flag_bits
        or method != member.compress_type
        or raw_name.decode("utf-8" if flags & 0x800 else "cp437") != member.orig_filename
        or stop > end
    ):
        _reject(ErrorCode.DOC_CORRUPT)
    # 流式写入可以把长度信息放在独立描述符中。未声明时不允许部件间留缝隙，
    # 否则不同解压工具可能对同一串字节识别出不同的文件或忽略附加内容。
    expected = member.CRC, member.compress_size, member.file_size
    if flags & 8:
        descriptor = data[stop:end].removeprefix(b"PK\x07\x08")
        if descriptor != struct.pack("<III", *expected):
            _reject(ErrorCode.DOC_CORRUPT)
    elif stop != end or (crc, compressed, size) != expected:
        _reject(ErrorCode.DOC_CORRUPT)
    block = data[start:stop]
    if method == zipfile.ZIP_DEFLATED:
        decoder = zlib.decompressobj(-zlib.MAX_WBITS)
        block = decoder.decompress(block, member.file_size + 1)
        if not decoder.eof or decoder.unused_data:
            _reject(ErrorCode.DOC_CORRUPT)
    if len(block) != member.file_size or zlib.crc32(block) != member.CRC:
        _reject(ErrorCode.DOC_CORRUPT)
    return block


def _check_office(kind: str, data: bytes, deadline: float) -> None:
    """只接受有界、无加密且可逐项核对的标准 ZIP 容器。

    不解压到文件系统。成员名、声明大小、重复项、展开量、校验和及主文档均须通过。
    """
    # 先限制中央目录的字节数，避免在构造 ZipFile 时已分配大量成员描述对象。
    # 只支持单盘、无归档注释的普通 ZIP，拒绝自解压前缀和附加尾部内容。
    if not data.startswith(b"PK\x03\x04") or data[-22:-18] != b"PK\x05\x06":
        _reject(ErrorCode.DOC_CORRUPT)
    disk, start_disk, count, total, size, offset, comment = struct.unpack("<4H2IH", data[-18:])
    if (
        disk
        or start_disk
        or count != total
        or comment
        or offset + size != len(data) - 22
        or data[-42:-38] == b"PK\x06\x07"
    ):
        _reject(ErrorCode.DOC_CORRUPT)
    if total > _MAX_PARTS or size > 256 * _MAX_PARTS:
        _reject(ErrorCode.DOC_LIMIT)
    package = _Package(kind, deadline)
    seen: set[str] = set()
    expanded = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if len(archive.infolist()) != total or package.main not in archive.namelist():
            _reject(ErrorCode.DOC_CORRUPT)
        members = sorted(archive.infolist(), key=lambda item: item.header_offset)
        if members[0].header_offset:
            _reject(ErrorCode.DOC_CORRUPT)
        for index, member in enumerate(members):
            _check_time(deadline)
            part = member.orig_filename
            for component in part.removesuffix("/").split("/"):
                _check_name(component)
            mode = stat.S_IFMT(member.external_attr >> 16)
            if (
                part != member.filename
                or part.casefold() in seen
                or member.flag_bits & ~0x80E
                or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or mode not in (0, stat.S_IFDIR if member.is_dir() else stat.S_IFREG)
                or any(k in part.lower() for k in ("vba", "activex", "externallinks", "macrosheet"))
            ):
                _reject()
            seen.add(part.casefold())
            expanded += member.file_size
            if (
                expanded > _MAX_TOTAL
                or member.file_size > MAX_BYTES
                or member.file_size > member.compress_size * _MAX_RATIO
            ):
                _reject(ErrorCode.DOC_LIMIT)
            end = members[index + 1].header_offset if index + 1 < total else offset
            payload = _read_part(member, data, end)
            if member.is_dir() and payload:
                _reject(ErrorCode.DOC_CORRUPT)
            if not member.is_dir():
                package.inspect(part, payload)
    if not package.has_type or not package.has_relationship:
        _reject(ErrorCode.DOC_CORRUPT)


def validate_upload(filename: str, media_type: str, data: bytes) -> None:
    """对显示名称、标准 MIME 和原件字节执行交叉校验。

    未知格式、结构异常或超限均抛出不可自动重试的领域错误。调用方负责先限制接收量，
    不得用此返回值直接发布、授权读取或跳过独立安全扫描。
    """
    deadline = monotonic() + _MAX_SECONDS
    if not isinstance(data, bytes) or not data:
        _reject(ErrorCode.DOC_CORRUPT)
    if len(data) > MAX_BYTES:
        _reject(ErrorCode.DOC_LIMIT)
    if not isinstance(filename, str) or not isinstance(media_type, str):
        _reject()
    _check_name(filename)
    stem, _, kind = filename.rpartition(".")
    kind = kind.lower()
    if not stem or not media_type.isascii() or _TYPES.get(kind) != media_type.lower():
        _reject()
    try:
        if kind in _MAIN:
            _check_office(kind, data, deadline)
        elif kind == "pdf":
            _check_pdf(data)
        else:
            _check_text(data)
    except (
        ValueError,
        zipfile.BadZipFile,
        EOFError,
        zlib.error,
        expat.ExpatError,
        struct.error,
        NotImplementedError,
        LookupError,
        OverflowError,
    ):
        _reject(ErrorCode.DOC_CORRUPT)
    _check_time(deadline)
