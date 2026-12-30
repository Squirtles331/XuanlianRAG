"""隔离扫描后的 Word 和 Excel 原版解析。

只读取已核验压缩包内的标准 XML 部件，不解压到文件系统、不加载外部资源。
应用层先执行统一上传预检、可信分级及进程限制，此处额外约束关系与表格坐标。
"""

import io
import re
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Never
from xml.etree import ElementTree as ET

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.parser.contracts import (
    MAX_CELLS,
    MAX_CHARS,
    Builder,
    Kind,
    TableCell,
)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_WORD_BLOCKS = frozenset(_W + tag for tag in ("tbl", "tr", "tc", "p", "altChunk"))
_X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")
_MAX_ROW = 1_048_576
_MAX_COL = 16_384
_MAX_MERGED = 100_000


def _fail(code: ErrorCode = ErrorCode.DOC_CORRUPT) -> Never:
    """只对调用者暴露稳定错误分类。

    压缩包部件路径、XML 片段、表名或公式不应出现在日志与异常链。
    """
    raise DomainError(code, "办公文档结构、关系或内容不符合解析要求") from None


@contextmanager
def _package(data: bytes) -> Iterator[zipfile.ZipFile]:
    """以只读方式借用受控原件。

    上游会限制压缩比、校验 CRC、拒绝宏、外链、重复名和非法路径。
    即使解包时出现异常也不将内部结构传给调用者。
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            yield archive
    except (KeyError, ValueError, ET.ParseError, zipfile.BadZipFile, RuntimeError, EOFError):
        _fail()


def _xml(archive: zipfile.ZipFile, path: str, tag: str) -> ET.Element:
    """只读取指定部件并验证根元素及命名空间。

    强制使用与预检相同的 UTF-8，禁止 XML 解析器按声明切换编码。
    解析前拒绝实体与文档类型，未采用任何包含或远端加载机制。
    """
    item = archive.getinfo(path)
    if item.file_size > 8 * 1024 * 1024:
        _fail(ErrorCode.DOC_LIMIT)
    raw = archive.read(item)
    if b"\x00" in raw or b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        _fail(ErrorCode.DOC_UNSUPPORTED)
    root = ET.fromstring(raw.decode("utf-8-sig"))
    if root.tag != tag:
        _fail()
    # 数字字符引用也可能展开成替代字符。必须在解码后检查，
    # 否则损坏的编号与数值可能以正常证据形式传给清洗和切片。
    if any("\ufffd" in s for s in root.itertext()):
        _fail()
    return root


def _natural(value: str | None, maximum: int, *, minimum: int = 1) -> int:
    """读取有界非负整数。

    不将负数、空值或浮点坐标静默截断成有效索引。
    """
    if not value or not value.isascii() or not value.isdecimal() or len(value) > 10:
        _fail()
    number = int(value)
    if number < minimum:
        _fail()
    if number > maximum:
        _fail(ErrorCode.DOC_LIMIT)
    return number


def _address(value: str) -> tuple[int, int]:
    """将工作表中的 A1 引用拆为一基行列号。

    只允许工作表内部坐标，不读取跨表或外部链接。
    """
    match = _CELL.fullmatch(value)
    if match is None:
        _fail()
    column = 0
    for letter in match[1]:
        column = column * 26 + ord(letter) - ord("A") + 1
    if column > _MAX_COL:
        _fail(ErrorCode.DOC_LIMIT)
    return _natural(match[2], _MAX_ROW), column


def _column_name(column: int) -> str:
    """将省略坐标的连续单元格恢复为确定的列号。

    实际地址由前一个单元格与当前行推导，不能填补未写入的空白行。
    """
    result = ""
    while column:
        column, letter = divmod(column - 1, 26)
        result = chr(ord("A") + letter) + result
    return result


def _workbook_parts(archive: zipfile.ZipFile) -> tuple[dict[str, str], str | None]:
    """按工作簿的真实关系解析工作表和共享字符串位置。

    只允许包内的标准目标。绝对包路径与相对路径都转为已知根下的 ZIP 键，
    不会传入系统路径解析器或 URL 客户端。
    """
    root = _xml(archive, "xl/_rels/workbook.xml.rels", _PACKAGE + "Relationships")
    sheets: dict[str, str] = {}
    shared = None
    seen: set[str] = set()
    for link in root.findall(_PACKAGE + "Relationship"):
        rid, kind, target = link.get("Id", ""), link.get("Type", ""), link.get("Target", "")
        if not rid or rid in seen:
            _fail()
        seen.add(rid)
        if link.get("TargetMode", "Internal") != "Internal" or any(
            x in target for x in ("..", ":", "\\", "%", "//")
        ):
            _fail(ErrorCode.DOC_UNSUPPORTED)
        part = target[1:] if target.startswith("/") else "xl/" + target
        if kind == _REL + "/worksheet":
            if not re.fullmatch(r"xl/worksheets/[^/]+\.xml", part):
                _fail(ErrorCode.DOC_UNSUPPORTED)
            sheets[rid] = part
        elif kind == _REL + "/sharedStrings":
            if shared is not None or not re.fullmatch(r"xl/[^/]+\.xml", part):
                _fail()
            shared = part
    return sheets, shared


def _rich_text(node: ET.Element) -> str:
    """按 XML 顺序拼接共享或内联字符串。

    忽略拼音注释等辅助节点，避免把注音内容重复拼入证据值。
    """
    return "".join(
        (child.text or "") if child.tag == _X + "t" else child.findtext(_X + "t", "")
        for child in node
        if child.tag in {_X + "t", _X + "r"}
    )


type _Coord = tuple[int, int]


def _merges(root: ET.Element) -> tuple[dict[_Coord, _Coord], set[_Coord]]:
    """校验工作表合并范围，按锚点保存跨度。

    限定合并涉及的总格数，防止一个很小的范围声明使稀疏表被扩展为整张网格。
    重叠合并没有唯一归属，直接终止解析。
    """
    spans: dict[_Coord, _Coord] = {}
    occupied: set[_Coord] = set()
    for item in root.findall(f"{_X}mergeCells/{_X}mergeCell"):
        start, end = item.get("ref", "").split(":")
        row, col = _address(start)
        last, bound = _address(end)
        if row > last or col > bound:
            _fail()
        rows, cols = last - row + 1, bound - col + 1
        if len(occupied) + rows * cols > _MAX_MERGED:
            _fail(ErrorCode.DOC_LIMIT)
        spans[row, col] = rows, cols
        for r in range(row, last + 1):
            for c in range(col, bound + 1):
                if (r, c) in occupied:
                    _fail()
                occupied.add((r, c))
    return spans, occupied - set(spans)


def _excel_value(node: ET.Element, shared: list[str]) -> str:
    """保留数值、日期和布尔值等原始词法表示。

    共享字符串按索引解引用，空值不补零。未知单元格类型或错误索引不可猜测。
    """
    kind = node.get("t", "n")
    value = node.findtext(_X + "v", "")
    if kind == "inlineStr":
        inline = node.find(_X + "is")
        return "" if inline is None else _rich_text(inline)
    if kind == "s":
        index = _natural(value, MAX_CELLS, minimum=0)
        if index >= len(shared):
            _fail()
        return shared[index]
    if kind not in ("str", "n", "d", "b", "e"):
        _fail(ErrorCode.DOC_UNSUPPORTED)
    if (
        value
        and kind == "n"
        and not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?", value)
    ):
        _fail()
    if kind == "b" and value not in ("", "0", "1"):
        _fail()
    return value


def _sheet(root: ET.Element, part: str, name: str, shared: list[str], out: Builder) -> None:
    """按工作表声明的稀疏地址解析，不按最大行列展开。

    仅保留合并首格，表头引用定位到实际首格。公式表达式和缓存分离保存，
    禁止计算、调用 Excel 或把缓存缺失表示成数字零。
    """
    spans, covered = _merges(root)
    sheet_data = root.find(_X + "sheetData")
    if sheet_data is None:
        _fail()
    cells: list[TableCell] = []
    headers: dict[int, str] = {}
    previous_row = chars = 0
    header_row = None
    for row in sheet_data.findall(_X + "row"):
        out.check()
        number = _natural(row.get("r", str(previous_row + 1)), _MAX_ROW)
        if number <= previous_row:
            _fail()
        previous_row = number
        previous_column = 0
        for node in row.findall(_X + "c"):
            address = node.get("r", _column_name(previous_column + 1) + str(number))
            r, c = _address(address)
            if r != number or c <= previous_column:
                _fail()
            previous_column = c
            origin = f"{part}#{address}"
            if any(len(node.findall(_X + tag)) > 1 for tag in ("v", "f", "is")):
                _fail()
            formula_node = node.find(_X + "f")
            value = _excel_value(node, shared)
            if (r, c) in covered:
                # 非锚点通常只是格式占位，若有值则合并语义与原件数据矛盾。
                # 不能丢弃该值或假装它属于合并首格。
                if value or formula_node is not None:
                    _fail()
                continue
            formula = cache = None
            if formula_node is not None:
                formula = formula_node.text
                if not formula or not formula.strip():
                    # 共享公式从属格没有表达式，不借用主格的相对坐标猜算。
                    if formula_node.get("t") != "shared":
                        _fail()
                    formula = None
                    out.warn("SHARED_FORMULA_REFERENCE", origin)
                cache = value if value != "" else None
                if cache is None:
                    out.warn("FORMULA_CACHE_MISSING", origin)
            if node.get("t") == "e":
                out.warn("EXCEL_ERROR_VALUE", origin)
            chars += len(value) + len(formula or "") + len(cache or "")
            if (
                chars > MAX_CHARS
                or len(cells) >= MAX_CELLS
                or len(value) > 65536
                or len(origin) > 512
            ):
                _fail(ErrorCode.DOC_LIMIT)
            height, width = spans.get((r, c), (1, 1))
            if header_row is None and (value.strip() or formula):
                header_row = r
                out.warn("HEADER_INFERRED", origin)
            header = header_row == r
            if header:
                for index in range(c, c + width):
                    headers[index] = origin
            cells.append(
                TableCell(
                    locator=origin,
                    row=r,
                    column=c,
                    row_span=height,
                    col_span=width,
                    header=header,
                    header_ref=None if header else headers.get(c),
                    text=value,
                    formula=formula,
                    cached=cache,
                )
            )
    if header_row is None:
        out.warn("EMPTY_SHEET", part)
        return
    if set(spans) - {(cell.row, cell.column) for cell in cells}:
        out.warn("EMPTY_MERGE_ANCHOR", part)
    out.add("table", locator=part, table_id=part, sheet=name, cells=tuple(cells))


def parse_xlsx(data: bytes, out: Builder) -> None:
    """读取已预检的工作簿，逐张保留工作表名称、地址、合并和公式缓存。

    以工作簿定义的次序为准。未绑定的 ZIP 部件不能被当作额外工作表导入。
    """
    with _package(data) as archive:
        book = _xml(archive, "xl/workbook.xml", _X + "workbook")
        links, shared_part = _workbook_parts(archive)
        shared: list[str] = []
        if shared_part is not None:
            strings = _xml(archive, shared_part, _X + "sst")
            shared = [_rich_text(s) for s in strings.findall(_X + "si")]
            if len(shared) > MAX_CELLS:
                _fail(ErrorCode.DOC_LIMIT)
        names: set[str] = set()
        parts: set[str] = set()
        for sheet in book.findall(f"{_X}sheets/{_X}sheet"):
            out.check()
            name = sheet.get("name", "")
            part = links[sheet.get(f"{{{_REL}}}id", "")]
            if not name.strip() or len(name) > 128 or name.casefold() in names or part in parts:
                _fail()
            names.add(name.casefold())
            parts.add(part)
            if sheet.get("state", "visible") != "visible":
                out.warn("HIDDEN_SHEET", part)
            _sheet(_xml(archive, part, _X + "worksheet"), part, name, shared, out)
        if not parts:
            _fail()


def _word_text(paragraph: ET.Element) -> str:
    """保留可见文本的 XML 顺序、制表符与换行。

    不读取修订记录中的删除文本，不执行字段，不根据排版猜测物理页。
    """
    parts = []
    # 段落属性里的 w:tab 仅定义制表位，不能被当成正文制表符。
    # 文本框等嵌套块需独立定位，也可能同时携带兼容副本，不能拼入外层文字。
    content = (node for node in paragraph if node.tag != _W + "pPr")
    for elem in (item for node in content for item in node.iter()):
        if elem.tag in _WORD_BLOCKS:
            _fail(ErrorCode.DOC_UNSUPPORTED)
        if elem.tag == _W + "t":
            parts.append(elem.text or "")
        elif elem.tag == _W + "tab":
            parts.append("\t")
        elif elem.tag in (_W + "br", _W + "cr"):
            parts.append("\n")
        elif elem.tag == _W + "noBreakHyphen":
            parts.append("\u2011")
    return "".join(parts)


def _word_style(para: ET.Element, styles: dict[str, ET.Element]) -> tuple[Kind, int]:
    """解析段落的大纲级别、标题名或列表属性。

    优先采用作者显式的段落设置，缺少时再读取对应样式。列表保留原文字，
    不将自动编号误写成证据中的数值。
    """
    prop = para.find(_W + "pPr")
    if prop is None:
        return "paragraph", 0
    style_ref = prop.find(_W + "pStyle")
    ident = style_ref.get(_W + "val", "") if style_ref is not None else ""
    style = styles.get(ident)
    name = style.find(_W + "name") if style is not None else None
    label = name.get(_W + "val", ident) if name is not None else ident
    inherited = style.find(_W + "pPr") if style is not None else None
    numbered = False
    for current in (prop, inherited):
        if current is None:
            continue
        outline = current.find(_W + "outlineLvl")
        if outline is not None:
            level = _natural(outline.get(_W + "val"), 9, minimum=0)
            if level < 9:
                return "heading", level + 1
        number = current.find(_W + "numPr")
        if number is not None:
            num_id = number.find(_W + "numId")
            numbered = num_id is None or num_id.get(_W + "val") != "0"
    if match := re.fullmatch(r"(?:heading|标题)\s*([1-9])", label, re.I):
        return "heading", int(match[1])
    if numbered or re.match(r"(?:list|列表)", label, re.I):
        return "list", 0
    return "paragraph", 0


def _word_children(parent: ET.Element, tag: str) -> Iterator[ET.Element]:
    """按原始次序读取可直接定位的表行、单元格或段落。

    仅忽略不含文字或结构的样式和标记。控件可能包裹整行甚至空白单元格，
    直接跳过会令后续数值错列，展开又会伪造原件路径，因此整份拒绝。
    """
    for child in parent:
        if child.tag == _W + tag:
            yield child
        elif any(node.tag in _WORD_BLOCKS or node.tag == _W + "t" for node in child.iter()):
            _fail(ErrorCode.DOC_UNSUPPORTED)


def _word_table(table: ET.Element, path: str, headings: tuple[str, ...], out: Builder) -> None:
    """还原 Word 网格逻辑列号、横向跨度和连续的纵向合并。

    纵向继续格必须继承上一行对应位置的首格及相同列宽，防止无锚点合并。
    表头按列回指，原文中没有重复表头标志时保留推断警告。
    """
    cells: list[TableCell] = []
    headers: dict[int, str] = {}
    above: dict[int, int] = {}
    chars = header_width = 0
    for r, row in enumerate(_word_children(table, "tr"), 1):
        out.check()
        before = row.find(f"{_W}trPr/{_W}gridBefore")
        col = 1 + (
            _natural(before.get(_W + "val"), _MAX_COL, minimum=0) if before is not None else 0
        )
        marker = row.find(f"{_W}trPr/{_W}tblHeader")
        header = marker is not None and marker.get(_W + "val") not in ("false", "0", "off")
        if marker is None and r == 1:
            header = True
            out.warn("HEADER_INFERRED", path)
        active: dict[int, int] = {}
        for n, cell in enumerate(_word_children(row, "tc"), 1):
            origin = f"{path}/tr[{r}]/tc[{n}]"
            props = cell.find(_W + "tcPr")
            span = props.find(_W + "gridSpan") if props is not None else None
            width = _natural(span.get(_W + "val"), _MAX_COL) if span is not None else 1
            if col + width - 1 > _MAX_COL:
                _fail(ErrorCode.DOC_LIMIT)
            if props is not None and props.find(_W + "hMerge") is not None:
                _fail(ErrorCode.DOC_UNSUPPORTED)
            content = "\n".join(_word_text(p) for p in _word_children(cell, "p"))
            merge = props.find(_W + "vMerge") if props is not None else None
            if merge is not None:
                mode = merge.get(_W + "val", "continue")
                if mode == "continue":
                    if col not in above or content.strip():
                        _fail()
                    i = above[col]
                    anchor = cells[i]
                    if width != anchor.col_span:
                        _fail()
                    cells[i] = anchor.model_copy(update={"row_span": anchor.row_span + 1})
                    active[col] = i
                    col += width
                    continue
                if mode != "restart":
                    _fail()
                active[col] = len(cells)
            chars += len(content)
            if chars > MAX_CHARS or len(cells) >= MAX_CELLS or len(content) > 65536:
                _fail(ErrorCode.DOC_LIMIT)
            if header:
                # 重复表头可人为声明极宽的跨度。先限制累计宽度，再展开列映射，
                # 使空白小文件也无法通过重复循环拖住整个解析进程。
                header_width += width
                if header_width > _MAX_MERGED:
                    _fail(ErrorCode.DOC_LIMIT)
                for index in range(col, col + width):
                    headers[index] = origin
            cells.append(
                TableCell(
                    row=r,
                    column=col,
                    text=content,
                    col_span=width,
                    locator=origin,
                    header=header,
                    header_ref=None if header else headers.get(col),
                )
            )
            col += width
        above = active
    if not any(c.text.strip() for c in cells):
        out.warn("EMPTY_TABLE", path)
        return
    out.add("table", locator=path, headings=headings, table_id=path, cells=tuple(cells))


def parse_docx(data: bytes, out: Builder) -> None:
    """按 Word 正文部件的实际次序提取标题、列表、段落及表格。

    即使空段落不成块也计入定位序号。表格使用自己的 XML 位置，不会因段落
    过滤、样式识别变化或同名标题而漂移。
    """
    with _package(data) as archive:
        root = _xml(archive, "word/document.xml", _W + "document")
        body = root.find(_W + "body")
        if body is None:
            _fail()
        styles = {}
        if "word/styles.xml" in archive.namelist():
            style_root = _xml(archive, "word/styles.xml", _W + "styles")
            for style in style_root.findall(_W + "style"):
                ident = style.get(_W + "styleId")
                if ident and style.get(_W + "type") == "paragraph":
                    if ident in styles:
                        _fail()
                    styles[ident] = style
        paragraphs = tables = 0
        path = "word/document.xml#body"
        headings: dict[int, str] = {}
        for node in body:
            out.check()
            if node.tag == _W + "p":
                paragraphs += 1
                loc = f"{path}/p[{paragraphs}]"
                text = _word_text(node)
                if not text.strip():
                    continue
                kind, level = _word_style(node, styles)
                if kind == "heading":
                    headings = {n: title for n, title in headings.items() if n < level}
                    headings[level] = text
                out.add(kind, text, locator=loc, headings=tuple(headings.values()))
            elif node.tag == _W + "tbl":
                tables += 1
                _word_table(node, f"{path}/tbl[{tables}]", tuple(headings.values()), out)
            elif node.tag != _W + "sectPr" and next(node.iter(_W + "t"), None) is not None:
                out.warn("UNSUPPORTED_WORD_BLOCK", path)
