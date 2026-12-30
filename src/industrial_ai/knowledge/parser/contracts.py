"""解析协议第一版，保留原文、顺序和可验证位置。

页、行、列及块序号从一开始。坐标以页面左上为原点，公式与原有缓存分别记录。
任何缺失值都不填零，每份解析结果绑定一个不可变原件。
"""

from time import monotonic
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from industrial_ai.contracts.errors import DomainError, ErrorCode

MAX_CELLS = 50_000
MAX_CHARS = 1_000_000
MAX_BLOCKS = 10_000
MAX_PAGES = 256
MAX_WARNINGS = 256
MAX_RESULT = 16 * 1024 * 1024
PARSER_VERSION = "m12.1"

type Locator = Annotated[str, Field(min_length=1, max_length=512)]
type Index = Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
type BBox = tuple[float, float, float, float]
type Kind = Literal["paragraph", "heading", "list", "table", "code"]
type Format = Literal["pdf", "docx", "xlsx", "csv", "txt", "md"]
type Digest = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class _Contract(BaseModel):
    """不可变解析记录，拒绝未知键和无穷坐标。

    防止错误详情及调试表示意外包含原文。
    """

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True, allow_inf_nan=False
    )


class PageRef(_Contract):
    """可核对的物理页面。

    不为没有固定分页的文档推造页码。
    """

    page: Index
    width: float = Field(gt=0)
    height: float = Field(gt=0)


class _Position(_Contract):
    """保留各介质的原始定位。

    页坐标单位为点，文本行号范围包含终点。表格坐标和行号互相独立。
    """

    locator: Locator
    page: Index | None = None
    bbox: BBox | None = None
    line: Index | None = None
    end_line: Index | None = None

    @model_validator(mode="after")
    def ordered(self) -> Self:
        """禁止倒置的坐标或行范围。

        每个块和单元格须有可以追溯到原件的定位。
        """
        if not self.locator.strip() or not self.locator.isprintable():
            raise ValueError("定位不能为空或含控制字符")
        if self.end_line is not None and (self.line is None or self.end_line < self.line):
            raise ValueError("原文行范围无效")
        if self.bbox is not None:
            x, y, right, bottom = self.bbox
            if right < x or bottom < y:
                raise ValueError("原文区域无效")
        return self


class TableCell(_Position):
    """表格单元格与可选的表头锚点。

    合并单元格只记录起始格及跨度。公式缓存按原始字符串保存，不求值。
    """

    row: Index
    column: Index
    text: str = Field(max_length=65536, repr=False)
    row_span: Index = 1
    col_span: Index = 1
    header: bool = False
    header_ref: Locator | None = None
    formula: str | None = Field(default=None, max_length=65536, repr=False)
    cached: str | None = Field(default=None, max_length=65536, repr=False)


class Block(_Position):
    """顺序稳定的一个段落、列表项、代码段、标题或表格。

    文字不从表格重复拼接。标题路径保留到当前块所在层级。
    """

    order: Index
    kind: Kind
    text: str = Field(default="", max_length=MAX_CHARS, repr=False)
    headings: tuple[Annotated[str, Field(max_length=1024)], ...] = Field(
        default=(), max_length=16, repr=False
    )
    table_id: Locator | None = None
    cells: tuple[TableCell, ...] = Field(default=(), max_length=MAX_CELLS, repr=False)
    sheet: str | None = Field(default=None, max_length=128, repr=False)

    @model_validator(mode="after")
    def shape(self) -> Self:
        """校验表结构和原文内容一致。

        避免只有空白或空定位的伪段落被用于后续清洗。
        """
        if self.kind == "table":
            if not self.table_id or not self.cells:
                raise ValueError("缺少表格结构")
        elif self.cells or self.table_id or not self.text.strip():
            raise ValueError("非表格块结构无效")
        return self


class ParseWarning(_Contract):
    """仅使用固定警告码和原件位置。

    不保存解析器的原始错误消息、文件路径或栈。
    """

    code: str = Field(pattern="^[A-Z][A-Z0-9_]{0,79}$")
    locator: Locator


def _length(block: Block) -> int:
    """统计实际文本和重复出现的标题路径及公式。

    一并限制嵌套表格和大量相同标题导致的输出放大。
    """
    return (
        len(block.text)
        + sum(map(len, block.headings))
        + sum(len(c.text) + len(c.formula or "") + len(c.cached or "") for c in block.cells)
    )


class ParsedContent(_Contract):
    """受限的无身份内容，供隔离进程交付。

    返回前和持久化读取时均复验结构。质量采样使用首、中、尾及首张表的稳定序号。
    """

    format: Format
    pages: tuple[PageRef, ...] = Field(max_length=MAX_PAGES)
    blocks: tuple[Block, ...] = Field(min_length=1, max_length=MAX_BLOCKS, repr=False)
    warnings: tuple[ParseWarning, ...] = Field(max_length=MAX_WARNINGS)
    encoding: Literal["utf-8", "utf-8-sig"] | None = None
    delimiter: Literal[",", ";", "\t", "|"] | None = None

    @model_validator(mode="after")
    def consistency(self) -> Self:
        """核验顺序、页码、有效文字和累计上限。

        只有公式时保留公式本身，但不能把缺失的缓存误判为零。
        """
        if self.format == "pdf":
            if not self.pages or any(p.page != n for n, p in enumerate(self.pages, 1)):
                raise ValueError("PDF 物理页顺序无效")
        elif self.pages:
            raise ValueError("非固定版式不应推测页码")
        if (self.format == "csv") != (self.delimiter is not None):
            raise ValueError("分隔符与格式不符")
        if (
            sum(len(b.cells) for b in self.blocks) > MAX_CELLS
            or sum(map(_length, self.blocks)) > MAX_CHARS
        ):
            raise ValueError("内容超过解析配额")
        text_format = self.format in {"txt", "md", "csv"}
        if text_format != (self.encoding is not None):
            raise ValueError("原件编码与格式不符")
        meaningful = False
        # 表号在同一文档内唯一，续表跨页沿用原表号。用已出现的表头定位
        # 核对列覆盖范围，禁止指向后续单元格或另一张表中的同名列。
        headers: dict[tuple[str | None, str], TableCell] = {}
        anchors: set[tuple[str | None, int, int]] = set()
        locations: set[tuple[str | None, str]] = set()
        for n, block in enumerate(self.blocks, 1):
            if block.order != n or (
                self.format == "pdf" and (not block.page or block.page > len(self.pages))
            ):
                raise ValueError("块顺序或来源页不符")
            if self.format == "xlsx":
                if not block.sheet or not block.sheet.strip() or block.kind != "table":
                    raise ValueError("缺少工作表定位")
            elif block.sheet is not None:
                raise ValueError("文档不应附带工作表")
            if self.format == "csv" and block.kind != "table":
                raise ValueError("CSV 缺少表格结构")
            for position in (block, *block.cells):
                if self.format == "pdf":
                    if position.page != block.page or position.bbox is None:
                        raise ValueError("缺少 PDF 页坐标")
                elif position.page is not None or position.bbox is not None:
                    raise ValueError("不适用物理页面定位")
                if text_format and (
                    position.line is None
                    or block.line is None
                    or position.line < block.line
                    or (position.end_line or position.line) > (block.end_line or block.line)
                ):
                    raise ValueError("文本位置不在原行范围")
            for cell in block.cells:
                key = (block.table_id, cell.locator)
                coordinate = (block.table_id, cell.row, cell.column)
                if coordinate in anchors or key in locations:
                    raise ValueError("重复单元格定位")
                anchors.add(coordinate)
                locations.add(key)
                if cell.header_ref is not None:
                    header = headers.get((block.table_id, cell.header_ref))
                    if (
                        header is None
                        or cell.header
                        or cell.row <= header.row
                        or not header.column <= cell.column < header.column + header.col_span
                    ):
                        raise ValueError("表头引用无效")
                if cell.header:
                    headers[key] = cell
            if block.text.strip() or any(c.text.strip() or c.formula for c in block.cells):
                meaningful = True
        if not meaningful:
            raise ValueError("没有可用正文或表格")
        return self

    def sample(self) -> tuple[int, ...]:
        """生成稳定、可回查的抽检位置。

        不把抽样当作企业审核，保留警告以供后续人工核对。
        """
        n = len(self.blocks)
        first_table = next((b.order for b in self.blocks if b.kind == "table"), 1)
        return tuple(sorted({1, (n + 1) // 2, n, first_table}))


class DocumentIR(ParsedContent):
    """供下游按版本引用的完整解析记录。

    身份、作用域和原始摘要只能由授权目录提供，隔离进程不接受这些字段。
    """

    schema_version: Literal[1] = 1
    parser_version: Literal["m12.1"] = "m12.1"
    parse_id: UUID
    tenant_id: UUID
    project_id: UUID
    space_id: UUID
    document_id: UUID
    version_id: UUID
    source_ref: UUID
    source_digest: Digest
    classification: Literal["D1_public", "D2_internal", "D3_restricted"]


class Sample(_Contract):
    """提供少量抽样定位，方便回到原件复查。

    不复制正文、公式、存储路径或完整标题。
    """

    order: Index
    kind: Kind
    locator: Locator
    page: Index | None
    line: Index | None
    bbox: BBox | None


class ParseQuality(_Contract):
    """受授权的解析阶段质检摘要。

    仅反映格式提取情况，后续清洗和人工审定各自记录。
    """

    document_id: UUID
    version_id: UUID
    parse_id: UUID
    parser_version: str
    format: Format
    status: Literal["parsed", "needs_review"]
    pages: int
    blocks: int
    tables: int
    cells: int
    warnings: tuple[ParseWarning, ...]
    samples: tuple[Sample, ...]

    @classmethod
    def from_document(cls, ir: DocumentIR) -> Self:
        """从完整不可变记录汇总，不独立维护状态。

        跨页分片按同一表号归并计数。警告和样本只引用原定位。
        """
        samples = tuple(
            Sample.model_validate(
                {k: getattr(ir.blocks[index - 1], k) for k in Sample.model_fields}
            )
            for index in ir.sample()
        )
        return cls(
            document_id=ir.document_id,
            version_id=ir.version_id,
            parse_id=ir.parse_id,
            parser_version=ir.parser_version,
            format=ir.format,
            status="needs_review" if ir.warnings else "parsed",
            pages=len(ir.pages),
            blocks=len(ir.blocks),
            tables=len({b.table_id for b in ir.blocks if b.table_id is not None}),
            cells=sum(len(b.cells) for b in ir.blocks),
            warnings=ir.warnings,
            samples=samples,
        )


class Builder:
    """受限的单文档累积器。

    建块时立即计量，解析结束后再交给不可变协议复验。
    """

    def __init__(self) -> None:
        """初始化单次解析的独立计数器。

        外层进程另执行不可延长的墙钟超时和内存限制。
        """
        self.blocks: list[Block] = []
        self.pages: list[PageRef] = []
        self.warnings: list[ParseWarning] = []
        self.encoding: str | None = None
        self.delimiter: str | None = None
        self._chars = self._cells = 0
        self._deadline = monotonic() + 12

    def check(self) -> None:
        """检查文档累积耗时。

        长循环和输出操作共享同一个起点。
        """
        if monotonic() >= self._deadline:
            raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "文档解析超时")

    def page(self, page: PageRef) -> None:
        """登记物理页，保留含空白页的实际位置。

        达到上限后拒绝继续分配。
        """
        self.check()
        if len(self.pages) >= MAX_PAGES:
            raise DomainError(ErrorCode.DOC_LIMIT, "页数超限")
        self.pages.append(page)

    def warn(self, code: str, locator: str) -> None:
        """登记可定位的异常并限制警告总量。

        过量警告用显式汇总码提示，避免无限堆积。
        """
        if len(self.warnings) < MAX_WARNINGS:
            self.warnings.append(ParseWarning(code=code, locator=locator))
        elif self.warnings[-1].code != "WARNINGS_TRUNCATED":
            self.warnings[-1] = ParseWarning(code="WARNINGS_TRUNCATED", locator=locator)

    def add(
        self,
        kind: Kind,
        text: str = "",
        *,
        locator: str,
        page: int | None = None,
        bbox: BBox | None = None,
        headings: tuple[str, ...] = (),
        table_id: str | None = None,
        cells: tuple[TableCell, ...] = (),
        sheet: str | None = None,
        line: int | None = None,
        end_line: int | None = None,
    ) -> int:
        """添加原文或表格块并返回连续编号。

        预算包含单元格和重复标题，超限时不保留部分结果。
        """
        self.check()
        self._cells += len(cells)
        if (
            len(self.blocks) >= MAX_BLOCKS
            or self._cells > MAX_CELLS
            or len(text) > MAX_CHARS
            or len(headings) > 16
            or any(len(h) > 1024 for h in headings)
        ):
            raise DomainError(ErrorCode.DOC_LIMIT, "原文结构超限")
        block = Block(
            order=len(self.blocks) + 1,
            kind=kind,
            text=text,
            locator=locator,
            page=page,
            bbox=bbox,
            headings=headings,
            table_id=table_id,
            cells=cells,
            sheet=sheet,
            line=line,
            end_line=end_line,
        )
        self._chars += _length(block)
        if self._chars > MAX_CHARS:
            raise DomainError(ErrorCode.DOC_LIMIT, "原文字数超限")
        self.blocks.append(block)
        return block.order

    def finish(self, kind: Format) -> ParsedContent:
        """校验并冻结解析内容。

        空输出必须给出明确的失败结果，不以零个块作为成功。
        """
        self.check()
        if not self.blocks:
            raise DomainError(ErrorCode.DOC_CORRUPT, "未发现可解析内容")
        return ParsedContent.model_validate(
            dict(
                format=kind,
                blocks=self.blocks,
                pages=self.pages,
                warnings=self.warnings,
                encoding=self.encoding,
                delimiter=self.delimiter,
            )
        )
