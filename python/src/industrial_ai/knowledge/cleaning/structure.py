"""在同一解析修订内识别重复结构和待复核字段。

只输出块序号、原始位置与固定告警码。本文档以外的内容不参与匹配，
不改写原文、推断缺失数据或判断哪个互相矛盾的数值正确。
"""

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from industrial_ai.contracts.document import Block, DocumentIR, TableCell
from industrial_ai.contracts.errors import DomainError, ErrorCode

type _Warning = tuple[str, int, str]
type _Key = tuple[object, ...]
type _Check = Callable[[], None]
type _Warn = Callable[[str, int, str], None]

_MAX_WARNINGS = 50_000
_UNKNOWN = frozenset(
    {
        "?",
        "？",
        "--",
        "n/a",
        "null",
        "未知",
        "不详",
        "待定",
        "待核实",
        "缺失",
        "#n/a",
        "#ref!",
        "#value!",
        "#div/0!",
        "#num!",
        "#name?",
        "#null!",
    }
)
_UNIT = re.compile(
    r"单位|吨|克|公斤|公里|米|升|瓦|帕|(?<![年月季])度|元|秒|小时|分钟|摄氏"
    r"|[㎡㎥㎏℃℉°%％‰￥¥$±+−-]"
    r"|(?<![A-Za-z])(?:[mkμµgt]?g|[mkc]?m|m?l|[mk]?w[h]?|[mk]?v|[mgk]?pa|hz|s|h|a|t)(?![A-Za-z])",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Structure:
    """当前修订的重复来源和异常定位。

    重复块直接指向最早来源，不形成链接链。页边映射单独保留，
    只有满足版面约束的后续页眉或页脚可从清洗正文中排除。
    """

    duplicates: dict[int, int]
    margins: dict[int, int]
    warnings: tuple[_Warning, ...]


def _table_key(block: Block, check: _Check) -> _Key:
    """比较原始单元格值、合并形状、表头链接和公式缓存。

    物理地址随表格复制而变化，表头定位转换为同表内序号后再比较。
    仅消除整表平移，保留内部的跳行、空列和合并跨度。
    """
    first_row = min(c.row for c in block.cells)
    first_column = min(c.column for c in block.cells)
    indices = {cell.locator: i for i, cell in enumerate(block.cells)}
    shape = []
    for index, cell in enumerate(block.cells):
        if index % 256 == 0:
            check()
        shape.append(
            (
                cell.row - first_row,
                cell.column - first_column,
                cell.row_span,
                cell.col_span,
                cell.header,
                indices[cell.header_ref] if cell.header_ref is not None else None,
                cell.text,
                cell.formula,
                cell.cached,
            )
        )
    return tuple(shape)


def _margins(doc: DocumentIR, check: _Check) -> dict[int, int]:
    """只认定存在正文的不同页面上同边、同文、位置接近的单行段落。

    对数字、单位、跨行、表格和不可靠边界保持保守。页码以及型号等即使
    出现在固定边缘，也不能因重复而从清洗正文中丢失。
    """
    if len(doc.pages) < 2:
        return {}
    body: set[int] = set()
    candidates = []
    for block in doc.blocks:
        if block.order % 128 == 0:
            check()
        if block.page is None or block.bbox is None:
            continue
        page = doc.pages[block.page - 1]
        x, y, right, bottom = block.bbox
        if not (0 <= x < right <= page.width and 0 <= y < bottom <= page.height):
            continue
        if y >= page.height * 0.08 and bottom <= page.height * 0.92:
            body.add(block.page)
            continue
        top = bottom <= page.height * 0.08
        if not top and y < page.height * 0.92:
            continue
        text = block.text
        if (
            block.kind != "paragraph"
            or len(text) > 80
            or not text.isprintable()
            or any(ch.isnumeric() for ch in text)
            or _UNIT.search(text)
        ):
            continue
        key = (top, text, block.headings)
        box = (x / page.width, y / page.height, right / page.width, bottom / page.height)
        candidates.append((block.page, block.order, key, box))

    # 参照首次位置，不能逐页比较相邻位置，否则微小偏移会累积成正文误删。
    # 同页反复排版或左右页眉同时出现时，仅映射满足原始位置约束的那一条。
    first: dict[_Key, tuple[int, int, tuple[float, ...]]] = {}
    margins: dict[int, int] = {}
    for number, order, key, box in candidates:
        if number not in body:
            continue
        origin, initial, ref = first.setdefault(key, (number, order, box))
        if number != origin and all(abs(a - b) <= 0.005 for a, b in zip(box, ref, strict=True)):
            margins[order] = initial
    return margins


def _value(cell: TableCell, order: int, warn: _Warn) -> str | None:
    """区分缺失、低质量占位和真实零值。

    对有公式的字段仅观察现存缓存，不解释公式，也不把缓存缺失当作空值补写。
    """
    if cell.formula is not None or cell.cached is not None:
        if cell.cached is None or not cell.cached.strip():
            warn("FORMULA_CACHE_MISSING", order, cell.locator)
            return None
        value = cell.cached
    else:
        value = cell.text
    if not value.strip():
        warn("MISSING_HEADER" if cell.header else "MISSING_VALUE", order, cell.locator)
        return None
    if value.strip().casefold() in _UNKNOWN:
        warn("LOW_QUALITY_VALUE", order, cell.locator)
        return None
    return value


def _quality(blocks: list[Block], check: _Check, warn: _Warn) -> None:
    """以同一逻辑表为范围检测行宽异常和候选值矛盾。

    使用首列单格值作为候选行标识。仅比较相同标识、同一列、相同表头引用
    的字段，不跨表、跨合并组或按近似数字合并。告警保留冲突各方的原始位置。
    """
    rows: dict[int, list[tuple[int, TableCell, str | None]]] = defaultdict(list)
    boundaries: dict[int, list[tuple[int, int]]] = defaultdict(list)
    first_col = min(c.column for block in blocks for c in block.cells)
    for block in blocks:
        for index, cell in enumerate(block.cells):
            if index % 256 == 0:
                check()
            value = _value(cell, block.order, warn)
            rows[cell.row].append((block.order, cell, value))
            # 每个合并区域只登记四个角。行、列均使用半开区间的端点差分，
            # 超大跨度不会触发按行列展开，同宽但错列的行也可以被识别。
            left, right = cell.column, cell.column + cell.col_span
            boundaries[cell.row].extend(((left, 1), (right, -1)))
            boundaries[cell.row + cell.row_span].extend(((left, -1), (right, 1)))

    differences: dict[int, int] = {}
    header_seen = False
    identities: dict[str, int] = {}
    observations: dict[tuple[int, int, str | None], list[tuple[int, str, str]]] = defaultdict(list)
    for index, row in enumerate(sorted(boundaries)):
        if index % 256 == 0:
            check()
        for column, delta in boundaries[row]:
            difference = differences.get(column, 0) + delta
            if difference:
                differences[column] = difference
            else:
                del differences[column]
        if row not in rows:
            continue
        cells = rows[row]
        if any(cell.header for _, cell, _ in cells):
            # 首个表头作为基线。清空已有端点后，后续变化即为与表头的差，
            # 无需让每行重新扫描整个表头或按列号构造稠密向量。
            if not header_seen:
                differences.clear()
                header_seen = True
            continue
        if header_seen and differences:
            warn("ROW_GAP_CANDIDATE", cells[0][0], cells[0][1].locator)
        key = next(
            (
                value
                for _, cell, value in cells
                if cell.column == first_col and cell.row_span == cell.col_span == 1
            ),
            None,
        )
        if key is None:
            continue
        # 长标识每行只比较一次，避免每个字段都重新比较整段字符串。
        identity = identities.setdefault(key, len(identities))
        for order, cell, value in cells:
            if (
                value is None
                or cell.column == first_col
                or cell.row_span != 1
                or cell.col_span != 1
            ):
                continue
            group = (identity, cell.column, cell.header_ref)
            observations[group].append((order, cell.locator, value))

    for index, fields in enumerate(observations.values()):
        if index % 256 == 0:
            check()
        if any(value != fields[0][2] for _, _, value in fields[1:]):
            for order, locator, _ in fields:
                warn("VALUE_CONFLICT_CANDIDATE", order, locator)


def analyze(doc: DocumentIR, check: _Check) -> Structure:
    """按文档顺序建立同修订来源映射，检查表格字段质量。

    调用方传入取消和期限检查点。中断或超限直接失败，不返回部分结果。
    """
    check()
    warnings: list[_Warning] = []

    def warn(code: str, order: int, locator: str) -> None:
        """以固定码和定位登记待复核事项。

        不把字段内容写入警告，不截断超额警告冒充完整报告。
        """
        if len(warnings) >= _MAX_WARNINGS:
            raise DomainError(ErrorCode.DOC_LIMIT, "结构警告超限")
        warnings.append((code, order, locator))

    groups: dict[str | None, list[Block]] = defaultdict(list)
    for block in doc.blocks:
        if block.kind == "table":
            # 解析协议按表号验证表头链接。跨工作表复用表号会令链接落到
            # 其他工作表，无法作为本表字段的证据，必须在签名比较前拒绝。
            group = groups[block.table_id]
            if group and group[0].sheet != block.sheet:
                raise DomainError(ErrorCode.DOC_CORRUPT, "逻辑表跨工作表引用")
            group.append(block)
    duplicates: dict[int, int] = {}
    seen: dict[_Key, int] = {}
    for block in doc.blocks:
        if block.order % 128 == 0:
            check()
        # 跨页续表是同一张表的不同物理片段，仅其表头重复并不表示内容重复。
        # 只有独立的表才有完整的块级签名，普通段落也需保持标题与类型范围。
        if block.kind == "table" and len(groups[block.table_id]) > 1:
            continue
        key = (
            block.kind,
            block.headings,
            block.sheet,
            block.text,
            _table_key(block, check) if block.cells else (),
        )
        initial = seen.setdefault(key, block.order)
        if initial != block.order:
            duplicates[block.order] = initial
    for blocks in groups.values():
        _quality(blocks, check, warn)
    margins = _margins(doc, check)
    check()
    return Structure(duplicates, margins, tuple(warnings))
