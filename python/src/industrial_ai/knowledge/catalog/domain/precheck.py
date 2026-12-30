"""隔离二进制的有界元信息预检，不解析内容或执行扫描。

约束：最多 1 MiB 输入、32 个 ZIP 项、32 KiB 中央目录；不解压、不抽取 XML。
边界：PDF 仅识别外层标记，Office 仅 ZIP 元信息；通过仍必须等待可信扫描。
"""

import re
import stat
import struct
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from industrial_ai.contracts.errors import DomainError, ErrorCode

BINARY_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
PRECHECK_POLICY = "wp037-synthetic-envelope-1"
MAX_INPUT = 1024 * 1024
MAX_ENTRIES = 32
MAX_DIRECTORY = 32 * 1024
MAX_MEMBER = 512 * 1024
MAX_DECLARED = 4 * 1024 * 1024
MAX_RATIO = 20


@dataclass(frozen=True)
class PrecheckReport:
    """返回元信息预检记录，不提供扫描通过属性。

    约束：decision 永远是 WAIT_SCAN，不能用作 ScanResult。
    边界：声明大小和格式标记并不证明正文真实、安全或可解析。
    """

    kind: str
    input_bytes: int
    entries: int
    declared_bytes: int
    policy: str = PRECHECK_POLICY
    decision: str = "WAIT_SCAN"


def _reject(limit: bool = False) -> DomainError:
    """返回不泄漏文件名和内容的固定拒绝。

    约束：不把异常降级成成功的空文档。
    边界：错误只描述预检，不给病毒或正文结论。
    """
    return DomainError(
        ErrorCode.DOC_LIMIT if limit else ErrorCode.DOC_UNSUPPORTED, "隔离元信息不符合本地预检政策"
    )


def precheck_binary(suffix: str, content: bytes) -> PrecheckReport:
    """只读有界元信息并给出继续隔离的结论。

    约束：无文件路径、外部服务、正文解析、解压或写文件入口。
    边界：无法判定的格式拒绝；符合窄子集也不产生 READY。
    """
    if not isinstance(content, bytes) or not content or len(content) > MAX_INPUT:
        raise _reject(True)
    if suffix not in BINARY_TYPES:
        raise _reject()
    if suffix == ".pdf":
        header = re.match(rb"%PDF-(?:1\.[0-7]|2\.0)\r?\n", content[:16])
        trailer = re.search(rb"startxref\s+([0-9]{1,7})\s+%%EOF\s*\Z", content[-128:])
        if not header or not trailer or not header.end() <= int(trailer[1]) < len(content) - 20:
            raise _reject()
        return PrecheckReport("pdf-envelope-only", len(content), 0, len(content))
    return _office_directory(suffix, content)


def _office_directory(suffix: str, content: bytes) -> PrecheckReport:
    """在构造 ZIP 元数据对象之前限制中央目录和条目预算。

    约束：拒绝 ZIP64/分卷/额外尾部，后续只调用 infolist，不调用 read/open/extract。
    边界：不核验压缩正文 CRC，不读取关系或 content-types XML，不宣称 OOXML 合法。
    """
    if len(content) < 22 or content[:4] != b"PK\x03\x04":
        raise _reject()
    signature, disk, start_disk, count_disk, count, size, offset, comment = struct.unpack(
        "<4s4H2LH", content[-22:]
    )
    if (
        signature != b"PK\x05\x06"
        or disk
        or start_disk
        or comment
        or count != count_disk
        or offset + size != len(content) - 22
        or offset < 30
    ):
        raise _reject()
    if not 1 <= count <= MAX_ENTRIES or not 1 <= size <= MAX_DIRECTORY:
        raise _reject(True)
    try:
        with ZipFile(BytesIO(content)) as archive:
            items = archive.infolist()
    except (BadZipFile, UnicodeError, ValueError, NotImplementedError) as exc:
        raise _reject() from exc
    if len(items) != count:
        raise _reject()
    names: set[str] = set()
    total = 0
    cursor = 0
    root = "word/" if suffix == ".docx" else "xl/"
    for item in items:
        name = item.filename
        mode = stat.S_IFMT(item.external_attr >> 16)
        if (
            not name.isascii()
            or len(name) > 128
            or any(ord(c) < 32 for c in name)
            or any(c in name for c in "\\:")
            or name.startswith("/")
            or any(part in {"", ".", ".."} for part in name.split("/"))
            or len(name.split("/")) > 5
            or name.casefold() in names
            or mode not in {0, stat.S_IFREG}
            or item.is_dir()
            or item.flag_bits & ~0x800
            or item.extra
            or item.comment
            or item.compress_type not in {ZIP_STORED, ZIP_DEFLATED}
            or not name.endswith((".xml", ".rels"))
            or (
                name != "[Content_Types].xml" and not name.startswith((root, "_rels/", "docProps/"))
            )
            or any(
                part in name.casefold()
                for part in ("vbaproject", "activex", "embeddings", "externallinks")
            )
        ):
            raise _reject()
        if (
            item.file_size > MAX_MEMBER
            or item.compress_size > MAX_INPUT
            or item.file_size > max(item.compress_size, 1) * MAX_RATIO
        ):
            raise _reject(True)
        total += item.file_size
        if total > MAX_DECLARED:
            raise _reject(True)
        names.add(name.casefold())
        if item.header_offset != cursor or cursor + 30 > offset:
            raise _reject()
        fields = struct.unpack("<4s5H3L2H", content[cursor : cursor + 30])
        magic, _, flags, method, _, _, crc, packed, unpacked, name_len, extra_len = fields
        end_name = cursor + 30 + name_len
        if (
            magic != b"PK\x03\x04"
            or extra_len
            or end_name > offset
            or content[cursor + 30 : end_name] != name.encode("ascii")
            or (flags, method, crc, packed, unpacked)
            != (item.flag_bits, item.compress_type, item.CRC, item.compress_size, item.file_size)
        ):
            raise _reject()
        cursor = end_name + item.compress_size
        if cursor > offset:
            raise _reject()
    required = {
        "[content_types].xml",
        "_rels/.rels",
        "word/document.xml" if suffix == ".docx" else "xl/workbook.xml",
    }
    if cursor != offset or not required <= names:
        raise _reject()
    return PrecheckReport(PurePosixPath(root).name + "-directory-only", len(content), count, total)
