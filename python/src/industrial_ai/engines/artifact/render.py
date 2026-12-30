"""从已验证的材料版本产生有界的确定性文档。

固定版式不执行模板表达式。输出仅包含段落、编号和证据表，不创建外部关系。
"""

import re
from io import BytesIO
from typing import Literal
from xml.etree import ElementTree as xml
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.material import MaterialIR

type Format = Literal["md", "docx"]
MIME = {
    "md": "text/markdown; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_LIMIT = 8 * 1024 * 1024


def _escape(value: str) -> str:
    """仅把原输入当作可见文字，避免生成链接、HTML 或嵌入文件。

    原文换行变成空格，不得通过另起一行篡改版式结构。
    """
    return re.sub(r"([\\.*#+!|<>\[\]()_=\x60{}~&\-\x24])", r"\\\1", " ".join(value.split()))


def _word(lines: list[tuple[bool, str]], rows: list[tuple[str, str]]) -> bytes:
    """构造固定部件的 OPC 包，XML 编码及实体转义由标准库处理。

    指定 ZIP 元信息，重放相同输入得到相同字节摘要。
    """
    root = xml.Element("w:document", {"xmlns:w": _NS})
    body = xml.SubElement(root, "w:body")

    def para(parent: xml.Element, content: str, heading: bool = False) -> None:
        """输出受限的正文或标题段落。

        文本只写入 w:t 节点，不允许注入 XML 属性。
        """
        p = xml.SubElement(parent, "w:p")
        run = xml.SubElement(p, "w:r")
        if heading:
            props = xml.SubElement(run, "w:rPr")
            xml.SubElement(props, "w:b")
            xml.SubElement(props, "w:sz", {"w:val": "28"})
        xml.SubElement(run, "w:t", {"xml:space": "preserve"}).text = content

    for heading, content in lines:
        para(body, content, heading)
    table = xml.SubElement(body, "w:tbl")
    grid = xml.SubElement(table, "w:tblGrid")
    for width in ("3200", "5600"):
        xml.SubElement(grid, "w:gridCol", {"w:w": width})
    for i, pair in enumerate(rows):
        tr = xml.SubElement(table, "w:tr")
        for cell in pair:
            para(xml.SubElement(tr, "w:tc"), cell, i == 0)
    xml.SubElement(body, "w:sectPr")
    types = f"""<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
    <Default Extension="rels"
        ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
    <Default Extension="xml" ContentType="application/xml"/>
    <Override PartName="/word/document.xml"
        ContentType="{MIME["docx"]}.main+xml"/>
    </Types>"""
    links = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
    <Relationship Id="rId1" Target="word/document.xml"
        Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"/>
    </Relationships>"""
    buffer = BytesIO()
    with ZipFile(buffer, "w") as package:
        for name, data in (
            ("[Content_Types].xml", types.encode()),
            ("_rels/.rels", links.encode()),
            ("word/document.xml", xml.tostring(root, encoding="utf-8", xml_declaration=True)),
        ):
            package.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    return buffer.getvalue()


def render(doc: MaterialIR, fmt: Format, *, draft: bool) -> bytes:
    """渲染正文并编号，明确标记预测和待补项。

    本函数无写入权限。文件生成和正式交付需由具备门禁的服务完成。
    """
    doc = MaterialIR.model_validate(doc)
    if type(draft) is not bool:
        raise DomainError(ErrorCode.FLOW_INVALID, "成果状态不明确")
    if fmt not in MIME or len(doc.model_dump_json().encode()) > _LIMIT:
        raise DomainError(ErrorCode.FLOW_INVALID, "版式不支持或文档过大")
    lines = [(True, ("草稿 · 禁止正式使用" if draft else "正式成果") + f" · 版本 {doc.revision}")]
    for i, (section, chapter) in enumerate(zip(doc.outline.sections, doc.chapters, strict=True), 1):
        lines.append((True, f"{i}. {section.title}"))
        for j, p in enumerate(chapter.paragraphs, 1):
            label = {"forecast": "【预测】", "pending": "【待补】"}.get(p.kind, "")
            citation = f" 〔{'、'.join(p.facts)}〕" if p.facts else ""
            lines.append((False, f"{i}.{j} {label}{p.text}{citation}"))
    rows = [("事实", "证据引用")]
    for fact in doc.facts:
        rows.append((fact.key, "、".join(str(ref.ref) for ref in fact.evidence) or "待补充"))
    if any(
        # 显式双向排版控制符会重排状态标记和引用，禁止原文改变版式顺序。
        re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\u202a-\u202e\u2066-\u2069\ufffe\uffff]", v)
        for v in [s for _, s in lines] + [s for row in rows for s in row]
    ):
        raise DomainError(ErrorCode.FLOW_INVALID, "成果包含不可导出的字符")
    if fmt == "docx":
        return _word(lines, rows)
    text = "\n\n".join(("## " if h else "") + _escape(line) for h, line in lines)
    table = ["| " + _escape(a) + " | " + _escape(b) + " |" for a, b in rows]
    table.insert(1, "| --- | --- |")
    return (text + "\n\n" + "\n".join(table) + "\n").encode()
