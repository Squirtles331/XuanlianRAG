"""在已获准的隔离进程内提取 PDF 文本层和正交线框表。

仅消费 PDF 解释器输出的字形、线和矩形。坐标使用旋转后的页面左上角为原点，
单位为页面点。扫描件不会启动 OCR，推断的表头和续表必须保留质检提示。
"""

import io
import math
import re
import unicodedata
import zlib
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise

from pdfminer.ascii85 import ascii85decode, asciihexdecode
from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LTChar, LTFigure, LTImage, LTLine, LTPage, LTRect
from pdfminer.pdfdocument import PDFDocument, PDFEncryptionError
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser
from pdfminer.pdftypes import (
    LITERALS_ASCII85_DECODE,
    LITERALS_ASCIIHEX_DECODE,
    LITERALS_FLATE_DECODE,
    PDFStream,
    dict_value,
    resolve1,
)

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.parser.contracts import (
    MAX_CHARS,
    MAX_PAGES,
    BBox,
    Builder,
    PageRef,
    TableCell,
)

type _Edges = dict[int, list[tuple[int, int]]]


@dataclass(frozen=True, slots=True)
class _Run:
    """单个可见字形或相邻字形构成的一段文字。

    字形层和文本层均只沿用原件的几何包围盒，不生成虚构页号。
    """

    text: str
    box: BBox


@dataclass(frozen=True, slots=True)
class _Grid:
    """同一张表的横纵坐标序列和内部边线。

    缺少内部边线时按实际边线识别合并区，不能凭文字补空白格。
    """

    xs: tuple[int, ...]
    ys: tuple[int, ...]

    @property
    def box(self) -> BBox:
        """取线框覆盖的物理矩形。

        用于将字形归入所属表格并在页面确定输出顺序。
        """
        return self.xs[0], self.ys[0], self.xs[-1], self.ys[-1]


@dataclass(frozen=True, slots=True)
class _Tail:
    """相邻页之间允许匹配的末尾线框表。

    只保存表头及锚点，禁止在后续页复制已有正文或漏掉重复表头。
    """

    columns: tuple[int, ...]
    labels: tuple[str, ...]
    table_id: str
    rows: int
    anchors: dict[int, str]


def _limit() -> DomainError:
    """统一限额错误，避免将字形、路径或第三方异常透传到日志。

    图元和单元格限额与外层进程的时间、内存限制同时生效。
    """
    return DomainError(ErrorCode.DOC_LIMIT, "PDF 页面或版面复杂度超限")


def _pieces(page: LTPage, out: Builder, where: str) -> tuple[list[_Run], _Edges, _Edges]:
    """按页面提取字形和正交线框，跳过图片和非文字内容。

    只遍历当前页和内嵌表单的图元。跳过裁切区之外的字形，
    不能将不可见的离页文字当作可验证的原文。
    """
    width, height = page.width, page.height
    glyphs: list[_Run] = []
    horizontal: _Edges = defaultdict(list)
    vertical: _Edges = defaultdict(list)
    pending = list(page)
    seen = edges = characters = 0
    image = rotated = False
    while pending:
        seen += 1
        if seen % 512 == 0:
            out.check()
        if seen > 60000 or edges > 3000:
            raise _limit()
        item = pending.pop()
        if isinstance(item, LTFigure):
            pending.extend(item)
            continue
        if isinstance(item, LTImage):
            image = True
            continue
        if not isinstance(item, (LTChar, LTLine, LTRect)):
            continue
        x0, y0, x1, y1 = item.x0, height - item.y1, item.x1, height - item.y0
        if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
            raise DomainError(ErrorCode.DOC_CORRUPT, "PDF 坐标无效")
        if isinstance(item, LTChar):
            # 页边界处没有可见面积的字形不能作为证据。竖线的宽度可以为零，
            # 但页边上的这种线仍是有效表框，不能对绘图对象应用字形过滤条件。
            if x1 <= 0 or y1 <= 0 or x0 >= width or y0 >= height:
                continue
            value = item.get_text()
            # 一个字形可能映射成多个字符。先计量再拼接，避免异常字符映射使
            # 极少量图元膨胀成超出文档配额的中间字符串。
            characters += len(value)
            if characters > MAX_CHARS:
                raise _limit()
            if (
                not value
                or re.fullmatch(r"\(cid:\d+\)", value)
                or any(
                    c == "\ufffd" or unicodedata.category(c) in {"Cc", "Cs", "Co"} for c in value
                )
            ):
                raise DomainError(ErrorCode.DOC_CORRUPT, "PDF 字符映射缺失或乱码")
            if x0 >= x1 or y0 >= y1:
                continue
            rotated |= not item.upright
            glyphs.append(_Run(value, (max(0, x0), max(0, y0), min(width, x1), min(height, y1))))
        elif item.stroke and 0 <= x0 <= x1 <= width and 0 <= y0 <= y1 <= height:
            # 以点为单位吸收绘图舍入误差，只取直线及矩形边。
            # 对角线和背景填充不作为单元格边界，避免把插图误判为表格。
            left, top, right, bottom = map(round, (x0, y0, x1, y1))
            if right - left >= 3 and (isinstance(item, LTRect) or top == bottom):
                for y in {top, bottom}:
                    horizontal[y].append((left, right))
                    edges += 1
            if bottom - top >= 3 and (isinstance(item, LTRect) or left == right):
                for x in {left, right}:
                    vertical[x].append((top, bottom))
                    edges += 1
    if image:
        out.warn("PDF_IMAGE_NOT_PARSED", where)
    if rotated:
        out.warn("PDF_ROTATED_TEXT", where)
    return glyphs, horizontal, vertical


def _runs(glyphs: list[_Run]) -> list[_Run]:
    """先按基线聚类，再以实际间隙分段。

    单行内只拼接原件字形，保留全角符号、空格、前导零和负号。
    超过字号的大间隔视为潜在分栏，不用猜测的字符补齐。
    """
    rows: list[list[_Run]] = []
    baseline = 0.0
    for g in sorted(glyphs, key=lambda g: g.box[3]):
        if not rows or g.box[3] - baseline > 0.3 * (g.box[3] - g.box[1]):
            rows.append([])
            baseline = g.box[3]
        rows[-1].append(g)
    result = []
    for row in rows:
        row.sort(key=lambda g: g.box[0])
        groups: list[list[_Run]] = []
        for g in row:
            if not groups or g.box[0] - groups[-1][-1].box[2] > max(5, 1.3 * (g.box[3] - g.box[1])):
                groups.append([])
            groups[-1].append(g)
        for group in groups:
            text = "".join(g.text for g in group)
            if text.strip():
                result.append(
                    _Run(
                        text,
                        (
                            group[0].box[0],
                            min(g.box[1] for g in group),
                            max(g.box[2] for g in group),
                            max(g.box[3] for g in group),
                        ),
                    )
                )
    return result


def _reading_order(lines: list[_Run], depth: int = 0) -> Iterator[_Run]:
    """按贯穿文字区域的纵向空白分栏，栏内从上到下阅读。

    每栏至少两段且纵向相交，避免将偏移的单个小标题误当作独立专栏。
    """
    if depth < 4 and len(lines) >= 4:
        ordered = sorted(lines, key=lambda line: line.box[0])
        right = ordered[0].box[2]
        gap, split = 18.0, 0
        for index, current in enumerate(ordered[1:], 1):
            space = current.box[0] - right
            if 2 <= index <= len(lines) - 2 and space > gap:
                gap, split = space, index
            right = max(right, current.box[2])
        if split:
            left_column, right_column = ordered[:split], ordered[split:]
            top = max(min(g.box[1] for g in col) for col in (left_column, right_column))
            bottom = min(max(g.box[3] for g in col) for col in (left_column, right_column))
            if top < bottom:
                yield from _reading_order(left_column, depth + 1)
                yield from _reading_order(right_column, depth + 1)
                return
    yield from sorted(lines, key=lambda g: (g.box[1], g.box[0]))


def _normalize(edges: _Edges) -> None:
    """合并位于同一直线上首尾相接的线段。

    逐格绘制的边框与整表一次绘制的格线应得到同一组物理边界。
    """
    for axis, segments in edges.items():
        merged: list[tuple[int, int]] = []
        for begin, end in sorted(segments):
            if merged and begin <= merged[-1][1] + 1:
                merged[-1] = merged[-1][0], max(end, merged[-1][1])
            else:
                merged.append((begin, end))
        edges[axis] = merged


def _covers(edges: _Edges, axis: int, begin: int, end: int) -> bool:
    """检查一段边线是否完整覆盖指定区间。

    预先排序的线段可二分检索，防止密集线框逐格反复全扫描。
    """
    segments = edges.get(axis, [])
    pos = bisect_right(segments, (begin, math.inf)) - 1
    return pos >= 0 and segments[pos][1] >= end


def _grids(horizontal: _Edges, vertical: _Edges) -> Iterator[_Grid]:
    """用闭合外框和相交的分隔线识别线框表。

    只将至少两行、两列的闭合网格认作表。对没有可靠边线的内容，
    仍输出带坐标的文本段，不以对齐方式猜造表格键值。
    """
    _normalize(horizontal)
    _normalize(vertical)
    bands: dict[tuple[int, int], list[int]] = defaultdict(list)
    for y, spans in horizontal.items():
        for span in spans:
            bands[span].append(y)
    total = 0
    for (left, right), levels in bands.items():
        levels.sort()
        for first, last in pairwise(levels):
            if not (_covers(vertical, left, first, last) and _covers(vertical, right, first, last)):
                continue
            # 完整横线把相邻行分开，部分横线可能只出现在纵向合并格的右侧。
            # 这里先按外框合并连续带，实际缺失的内边线由单元格阶段核对。
            if first > levels[0] and (
                _covers(vertical, left, first - 1, first)
                and _covers(vertical, right, first - 1, first)
            ):
                continue
            bottom = min(
                next(b for a, b in vertical[x] if a <= first and b >= last) for x in (left, right)
            )
            end = levels[bisect_right(levels, bottom) - 1]
            xs = tuple(
                sorted(
                    x
                    for x, spans in vertical.items()
                    if left <= x <= right and any(a < end and b > first for a, b in spans)
                )
            )
            ys = tuple(
                sorted(
                    y
                    for y, spans in horizontal.items()
                    if first <= y <= end and any(a < right and b > left for a, b in spans)
                )
            )
            if len(xs) >= 3 and len(ys) >= 3:
                total += (len(xs) - 1) * (len(ys) - 1)
                if total > 10000:
                    raise _limit()
                yield _Grid(xs, ys)


def _cells(
    grid: _Grid, glyphs: list[_Run], horizontal: _Edges, vertical: _Edges, page: int, locator: str
) -> list[TableCell]:
    """按实际绘制的分隔线确定单元格跨度和字形归属。

    若内部边线无法形成矩形分区，舍弃不可靠的结构判定并由调用方保留坐标文本。
    """
    xs, ys = grid.xs, grid.ys
    # 真正的合并格缺少完整内边，断线却可能在相邻格内部戛然而止。
    # 线段端点落在格内时不能将其余短缺部分当作有意合并，回退到坐标文字。
    for ranges, axes, ticks in ((horizontal, ys, xs), (vertical, xs, ys)):
        allowed = set(ticks)
        for axis in axes:
            if any(
                ticks[0] < point < ticks[-1] and point not in allowed
                for segment in ranges[axis]
                for point in segment
            ):
                return []
    slots: dict[tuple[int, int], list[_Run]] = defaultdict(list)
    for glyph in glyphs:
        left, top, right, bottom = glyph.box
        col = bisect_right(xs, (left + right) / 2) - 1
        row = bisect_right(ys, (top + bottom) / 2) - 1
        slots[row, col].append(glyph)
    cells = []
    used: set[tuple[int, int]] = set()
    for r in range(len(ys) - 1):
        for c in range(len(xs) - 1):
            if (r, c) in used:
                continue
            end_c, end_r = c + 1, r + 1
            while end_c < len(xs) and not _covers(vertical, xs[end_c], ys[r], ys[r + 1]):
                end_c += 1
            while end_r < len(ys) and not _covers(horizontal, ys[end_r], xs[c], xs[c + 1]):
                end_r += 1
            if end_c == len(xs) or end_r == len(ys):
                return []
            # 检查整个候选矩形的边线，未形成矩形时不猜造合并关系。
            # 曾被其他矩形使用的位置不能再次输出，否则会重复计量同一原值。
            content: list[_Run] = []
            for i in range(r, end_r):
                for j in range(c, end_c):
                    if (i, j) in used or (
                        _covers(horizontal, ys[i], xs[j], xs[j + 1]) != (i == r)
                        or _covers(vertical, xs[j], ys[i], ys[i + 1]) != (j == c)
                        or _covers(horizontal, ys[i + 1], xs[j], xs[j + 1]) != (i == end_r - 1)
                        or _covers(vertical, xs[j + 1], ys[i], ys[i + 1]) != (j == end_c - 1)
                    ):
                        return []
                    used.add((i, j))
                    content.extend(slots.get((i, j), []))
            value = "\n".join(run.text for run in _runs(content))
            if len(value) > 65536:
                raise _limit()
            cells.append(
                TableCell(
                    row=r + 1,
                    column=c + 1,
                    text=value,
                    locator=f"{locator}/r{r + 1}c{c + 1}",
                    header=r == 0,
                    page=page,
                    bbox=(xs[c], ys[r], xs[end_c], ys[end_r]),
                    row_span=end_r - r,
                    col_span=end_c - c,
                )
            )
    return cells


def _emit_table(
    out: Builder,
    page: int,
    height: float,
    grid: _Grid,
    cells: list[TableCell],
    locator: str,
    previous: _Tail | None,
) -> _Tail:
    """匹配重复表头和列界线，将上下页物理区域关联至同一逻辑表。

    仅相邻页边缘的重复表头可继承锚点，禁止仅因列数相同而合并两张表。
    页内重复表头也按真实行保留，并显式要求抽检。
    """
    labels = tuple(cell.text for cell in cells if cell.header)
    table_id = locator
    offset = 0
    anchors = {
        col: cell.locator
        for cell in cells
        if cell.header and cell.text.strip()
        for col in range(cell.column, cell.column + cell.col_span)
    }
    if (
        previous is not None
        and grid.ys[0] <= height * 0.2
        and previous.columns == grid.xs
        and len(labels) >= 2
        and all(t.strip() for t in labels)
        and previous.labels == labels
    ):
        table_id = previous.table_id
        offset = previous.rows
        anchors = previous.anchors
        out.warn("PDF_TABLE_CONTINUATION", locator)
    else:
        out.warn("PDF_TABLE_HEADER_INFERRED", locator)
    linked = tuple(
        cell.model_copy(
            update={
                "row": cell.row + offset,
                "header_ref": None
                if cell.header or cell.col_span != 1
                else anchors.get(cell.column),
            }
        )
        for cell in cells
    )
    out.add("table", table_id=table_id, cells=linked, bbox=grid.box, page=page, locator=locator)
    return _Tail(grid.xs, labels, table_id, offset + len(grid.ys) - 1, anchors)


def _page(layout: LTPage, page: int, out: Builder, previous: _Tail | None) -> _Tail | None:
    """将一页图元转换为不重复的表格和分栏文本，保留页面空缺警告。

    表格字形先从文字集合中划出，再按表格所在高度切分上下文。
    """
    where = f"pdf/p{page}"
    out.page(PageRef(page=page, width=layout.width, height=layout.height))
    glyphs, horizontal, vertical = _pieces(layout, out, where)
    if not any(g.text.strip() for g in glyphs):
        out.warn("PDF_NO_TEXT_LAYER", where)
        return None
    index = 0

    def emit(items: list[_Run]) -> None:
        """对相邻线框之间的文本做栏序恢复。

        页内定位单调编号，正文和单元格不共享锚点。
        """
        nonlocal index
        for line in _reading_order(_runs(items)):
            index += 1
            out.add("paragraph", line.text, locator=f"{where}/b{index}", page=page, bbox=line.box)

    tail = None
    grids = sorted(_grids(horizontal, vertical), key=lambda g: (g.ys[0], g.xs[0]))
    if len(grids) * len(glyphs) > 2_000_000:
        raise _limit()
    for number, grid in enumerate(grids, 1):
        out.check()
        locator = f"{where}/t{number}"
        left, top, right, bottom = grid.box
        before: list[_Run] = []
        inside: list[_Run] = []
        after: list[_Run] = []
        for glyph in glyphs:
            x0, y0, x1, y1 = glyph.box
            x, y = (x0 + x1) / 2, (y0 + y1) / 2
            if y < top:
                before.append(glyph)
            elif left <= x < right and y < bottom:
                inside.append(glyph)
            else:
                after.append(glyph)
        if not any(g.text.strip() for g in inside):
            continue
        cells = _cells(grid, inside, horizontal, vertical, page, locator)
        if not cells:
            out.warn("PDF_TABLE_AMBIGUOUS", locator)
            continue
        emit(before)
        glyphs = after
        tail = _emit_table(out, page, layout.height, grid, cells, locator, previous)
        previous = None
        if bottom < layout.height * 0.8:
            tail = None
    emit(glyphs)
    return tail


def _page_streams(page: PDFPage, remaining: int) -> int:
    """先限制直接页面流的解压和过滤器链，再交给解释器处理图元。

    预解压并替换内存中的阅读视图，避免先检查、后解释时再次无界解压。
    嵌入字体与内嵌表单还有外层强制的进程内存和时间限制。
    """
    if len(page.contents) > 512:
        raise _limit()
    for i, entry in enumerate(page.contents):
        stream = resolve1(entry)
        if (
            not isinstance(stream, PDFStream)
            or stream.objid is None
            or stream.genno is None
            or (data := stream.get_rawdata()) is None
        ):
            raise DomainError(ErrorCode.DOC_CORRUPT, "PDF 缺少页面流")
        limit = min(8 * 1024 * 1024, remaining, 100 * len(data))
        filters = stream.get_filters()
        if len(filters) > 2 or len(data) > limit:
            raise _limit()
        for codec, params in filters:
            if params and (not isinstance(params, dict) or params.get("Predictor", 1) != 1):
                raise DomainError(ErrorCode.DOC_UNSUPPORTED, "不支持此页面预测编码")
            if codec in LITERALS_FLATE_DECODE:
                inflater = zlib.decompressobj()
                data = inflater.decompress(data, limit + 1)
                if len(data) > limit:
                    raise _limit()
                if not inflater.eof or inflater.unused_data.strip():
                    raise DomainError(ErrorCode.DOC_CORRUPT, "PDF 压缩流边界无效")
            elif codec in LITERALS_ASCII85_DECODE:
                data = ascii85decode(data)
            elif codec in LITERALS_ASCIIHEX_DECODE:
                data = asciihexdecode(data)
            else:
                raise DomainError(ErrorCode.DOC_UNSUPPORTED, "不支持此页面流编码")
            if len(data) > limit:
                raise _limit()
        remaining -= len(data)
        # 继承原始对象号，确保解释器的嵌套表单循环引用检测仍然有效。
        decoded = PDFStream({"Length": len(data)}, data)
        decoded.set_objid(stream.objid, stream.genno)
        page.contents[i] = decoded
    return remaining


def parse_pdf(data: bytes, out: Builder) -> None:
    """从隔离处理器传入的已扫描原件提取逐页证据。

    禁止猜测密码、解密受限文档或自动回退到 OCR。解释器只读取内存，
    关闭损坏索引修复与页面缓存，失败统一映射为不含原件信息的类型错误。
    """
    if len(data) > 8 * 1024 * 1024:
        raise _limit()
    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        raise DomainError(ErrorCode.DOC_CORRUPT, "PDF 结构损坏")
    if re.search(rb"/Encrypt\b", data):
        raise DomainError(ErrorCode.DOC_UNSUPPORTED, "不支持受保护的 PDF")
    out.check()
    try:
        doc = PDFDocument(PDFParser(io.BytesIO(data)), caching=False, fallback=False)
        if doc.encryption is not None or not doc.is_extractable:
            raise DomainError(ErrorCode.DOC_UNSUPPORTED, "不支持受保护的 PDF")
        expected = resolve1(dict_value(doc.catalog["Pages"])["Count"])
        if type(expected) is not int or expected < 1:
            raise DomainError(ErrorCode.DOC_CORRUPT, "PDF 页面树无效")
        if expected > MAX_PAGES:
            raise _limit()
        manager = PDFResourceManager(caching=False)
        device = PDFPageAggregator(manager, laparams=None)
        interpreter = PDFPageInterpreter(manager, device)
        tail = None
        count = 0
        remaining = 24 * 1024 * 1024
        for count, page in enumerate(PDFPage.create_pages(doc), 1):
            out.check()
            if count > expected:
                raise DomainError(ErrorCode.DOC_CORRUPT, "PDF 页面数不匹配")
            if page.cropbox != page.mediabox or resolve1(page.attrs.get("UserUnit", 1)) != 1:
                raise DomainError(ErrorCode.DOC_UNSUPPORTED, "不支持裁切或非标准单位的 PDF 页面")
            remaining = _page_streams(page, remaining)
            interpreter.process_page(page)
            tail = _page(device.get_result(), count, out, tail)
        if count != expected:
            raise DomainError(ErrorCode.DOC_CORRUPT, "PDF 页面数不匹配")
    except DomainError:
        raise
    except PDFEncryptionError:
        raise DomainError(ErrorCode.DOC_UNSUPPORTED, "受保护的 PDF") from None
    except (MemoryError, RecursionError):
        raise _limit() from None
    except Exception:
        # 解析器对异常字典、编码和压缩流可能抛出不同异常，
        # 其中常带原始字符串或对象内容，绝不透传其消息和异常链。
        raise DomainError(ErrorCode.DOC_CORRUPT, "PDF 内容或结构损坏") from None
    if not out.blocks:
        raise DomainError(ErrorCode.DOC_UNSUPPORTED, "未找到可用文本层，需要独立审核 OCR 能力")
