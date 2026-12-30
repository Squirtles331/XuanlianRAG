"""只生成元信息演练用的合成二进制外壳。

约束：内容全部在测试内构造，没有真实 Office/PDF 资料或外部文件。
边界：外壳不是可用文档，专门证明预检不等于正文解析和安全扫描。
"""

from io import BytesIO
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

from industrial_ai.knowledge.catalog.domain.isolation import QuarantineObjects
from tests.wp037.support import Harness, harness


def envelope(
    kind: str, *, compression: int = ZIP_STORED, extras: dict[str, bytes] | None = None
) -> bytes:
    """创建有限的 PDF 标记或 Office ZIP 元数据外壳。

    约束：不生成真实文档内容，不执行宏或打开 Office。
    边界：故意不宣称 XML 符合 OOXML 内容合同。
    """
    if kind == "pdf":
        return b"%PDF-1.7\nsynthetic metadata only\nstartxref\n9\n%%EOF\n"
    files = {
        "[Content_Types].xml": b"<synthetic/>",
        "_rels/.rels": b"<synthetic/>",
        "word/document.xml" if kind == "docx" else "xl/workbook.xml": b"<synthetic/>",
    }
    files.update(extras or {})
    stream = BytesIO()
    with ZipFile(stream, "w", compression=compression) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return stream.getvalue()


def binary_harness(root: Path) -> Harness:
    """显式装配仅本测试允许的元信息准入策略。

    约束：仍使用已有目录/权限/仓储端口，无新增 HTTP 接口。
    边界：默认 harness 继续拒绝二进制，真实运行入口不变。
    """
    h = harness(root)
    h.objects = QuarantineObjects(h.objects.root, allow_binary_precheck=True)
    h.service._objects = h.objects
    return h
