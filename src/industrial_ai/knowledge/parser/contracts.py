"""解析器执行预算和抽查视图。

文档结构迁至共享合同层，保持原有导入位置兼容。清洗与解析通过不可变结构交接。
"""

from time import monotonic
from typing import Literal, Self
from uuid import UUID

from industrial_ai.contracts.document import (
    MAX_BLOCKS,
    MAX_CELLS,
    MAX_CHARS,
    MAX_PAGES,
    MAX_RESULT,
    MAX_WARNINGS,
    PARSER_VERSION,
    BBox,
    Block,
    Digest,
    DocumentIR,
    Format,
    Index,
    Kind,
    Locator,
    PageRef,
    ParsedContent,
    ParseWarning,
    TableCell,
    _Contract,
    _length,
)
from industrial_ai.contracts.errors import DomainError, ErrorCode

__all__ = [
    "MAX_BLOCKS",
    "MAX_CELLS",
    "MAX_CHARS",
    "MAX_PAGES",
    "MAX_RESULT",
    "MAX_WARNINGS",
    "PARSER_VERSION",
    "BBox",
    "Block",
    "Builder",
    "Digest",
    "DocumentIR",
    "Format",
    "Index",
    "Kind",
    "Locator",
    "PageRef",
    "ParseQuality",
    "ParseWarning",
    "ParsedContent",
    "Sample",
    "TableCell",
]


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
