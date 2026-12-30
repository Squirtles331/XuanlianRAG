"""S6 本机合成外壳准入与拒绝策略。

约束：只用标准库合成文件，禁止解压、正文解析或病毒扫描。
边界：所有预检通过结果仅 WAIT_SCAN，不能发布或下载。
"""

import struct
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import State
from industrial_ai.knowledge.catalog.domain.precheck import BINARY_TYPES, precheck_binary
from tests.wp037.binary_support import binary_harness, envelope
from tests.wp037.support import harness


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["pdf", "docx", "xlsx"])
def test_s6_envelope_admission_remains_quarantined(tmp_path: Path, kind: str) -> None:
    """S6：实际落盘外壳预检通过后仍不可读或发布。

    约束：原件由正常上传登记，不手填状态；scan 无可信结果保持隔离。
    边界：通过仅指外层元信息，不证明 PDF/OOXML 内容有效。
    """
    h = binary_harness(tmp_path)
    content = envelope(kind)
    version = h.upload(content, filename="fixture." + kind, media_type=BINARY_TYPES["." + kind])
    assert h.objects.precheck(version).decision == "WAIT_SCAN"
    before = list(h.repository.state.events)
    for operation in [
        lambda: h.service.scan(h.context, version.id),
        lambda: h.service.read(h.context, version.id),
        lambda: h.service.publish(h.context, version.id, version.row_version),
    ]:
        with pytest.raises(DomainError) as error:
            operation()
        assert error.value.code == ErrorCode.SCAN_REQUIRED
    assert h.repository.state.versions[version.id] == version
    assert version.state == State.QUARANTINED
    assert h.repository.state.events == before


@pytest.mark.security
def test_s6_no_decompression_or_extraction(monkeypatch: pytest.MonkeyPatch) -> None:
    """S6：合法压缩元信息可检查，但绝不解压正文。

    约束：封死 ZipFile 正文读取/抽取入口仍完成预检。
    边界：没有压缩正文 CRC 或 XML 语义证明。
    """
    content = envelope("docx", compression=ZIP_DEFLATED)

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("content parsing is not authorized")

    for method in ["read", "open", "extract", "extractall", "testzip"]:
        monkeypatch.setattr(ZipFile, method, forbidden)
    assert precheck_binary(".docx", content).decision == "WAIT_SCAN"


@pytest.mark.security
@pytest.mark.parametrize(
    "fault",
    [
        "empty",
        "oversize",
        "pdf_header",
        "pdf_tail",
        "pdf_offset",
        "zip_signature",
        "truncated",
        "trailing",
        "multidisk",
        "count",
        "directory_budget",
        "many_entries",
        "member_budget",
        "ratio",
        "traversal",
        "absolute",
        "macro",
        "external",
        "wrong_family",
        "duplicate_case",
        "encrypted",
        "local_mismatch",
        "symlink",
        "unknown_extension",
    ],
)
def test_s6_metadata_rejects_unsafe_or_unknown(fault: str) -> None:
    """S6：格式、限额、路径和不确定元信息均失败关闭。

    约束：不需要执行或解压恶意内容即可拒绝。
    边界：这些样例完全在内存合成，非真实恶意文件扫描。
    """
    suffix = ".docx"
    content = envelope("docx")
    if fault == "empty":
        content = b""
    elif fault == "oversize":
        content = b"x" * (1024 * 1024 + 1)
    elif fault.startswith("pdf_"):
        suffix = ".pdf"
        content = envelope("pdf")
        content = {
            "pdf_header": content.replace(b"%PDF", b"%BAD"),
            "pdf_tail": content[:-6],
            "pdf_offset": content.replace(b"xref\n9", b"xref\n9999999"),
        }[fault]
    elif fault == "zip_signature":
        content = b"bad" + content[3:]
    elif fault == "truncated":
        content = content[:-10]
    elif fault == "trailing":
        content += b"extra"
    elif fault in {"multidisk", "count", "directory_budget", "encrypted", "local_mismatch"}:
        data = bytearray(content)
        central = data.index(b"PK\x01\x02")
        if fault == "multidisk":
            struct.pack_into("<H", data, len(data) - 18, 1)
        elif fault == "count":
            struct.pack_into("<HH", data, len(data) - 14, 33, 33)
        elif fault == "directory_budget":
            struct.pack_into(
                "<II", data, len(data) - 10, 32769, len(data) - 22 - 32769 & 0xFFFFFFFF
            )
        elif fault == "encrypted":
            struct.pack_into("<H", data, central + 8, 1)
            struct.pack_into("<H", data, 6, 1)
        else:
            data[30] = ord("X")
        content = bytes(data)
    elif fault == "many_entries":
        content = envelope("docx", extras={f"word/x{i}.xml": b"x" for i in range(30)})
    elif fault == "member_budget":
        content = envelope("docx", extras={"word/big.xml": b"x" * (512 * 1024 + 1)})
    elif fault == "ratio":
        content = envelope("docx", compression=ZIP_DEFLATED, extras={"word/big.xml": b"x" * 10000})
    elif fault == "symlink":
        stream = BytesIO()
        with ZipFile(stream, "w") as archive:
            info = ZipInfo("word/link.xml")
            info.create_system = 3
            info.external_attr = 0o120777 << 16
            archive.writestr(info, b"target")
        content = stream.getvalue()
    else:
        name = {
            "traversal": "word/../bad.xml",
            "absolute": "/word/bad.xml",
            "macro": "word/vbaProject.bin",
            "external": "word/externalLinks/a.xml",
            "wrong_family": "xl/workbook.xml",
            "duplicate_case": "WORD/DOCUMENT.XML",
            "unknown_extension": "word/embedded.exe",
        }[fault]
        content = envelope("docx", extras={name: b"x"})
    with pytest.raises(DomainError) as error:
        precheck_binary(suffix, content)
    assert error.value.code in {ErrorCode.DOC_UNSUPPORTED, ErrorCode.DOC_LIMIT}


@pytest.mark.security
def test_s6_default_off_and_real_missing_object(tmp_path: Path) -> None:
    """S6：默认准入关闭；显式启用后原件缺失依然拒绝。

    约束：只删除该用例创建的确定归属临时文件。
    边界：不访问或清理任何实际项目数据。
    """
    ordinary = harness(tmp_path / "default")
    with pytest.raises(DomainError) as error:
        ordinary.upload(envelope("pdf"), filename="fixture.pdf", media_type="application/pdf")
    assert error.value.code == ErrorCode.DOC_UNSUPPORTED
    h = binary_harness(tmp_path / "enabled")
    version = h.upload(envelope("pdf"), filename="fixture.pdf", media_type="application/pdf")
    (h.objects.root / version.tenant_id.hex / version.blob_id.hex).unlink()
    with pytest.raises(DomainError) as error:
        h.objects.precheck(version)
    assert error.value.code == ErrorCode.DOC_CORRUPT
    assert h.repository.state.versions[version.id].state == State.QUARANTINED
