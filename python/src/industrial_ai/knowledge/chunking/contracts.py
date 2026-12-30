"""父子切片的版本合同和证据定位。

原始偏移、清洗偏移和片内偏移都是 Unicode 字符的左闭右开区间。
显示分隔符没有原始出处，不能将其充当引文。摘要只在内部合同中提供。
"""

from hashlib import sha256
from typing import Annotated, Literal, Self
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from industrial_ai.contracts.document import BBox, Digest, Format, Index, Locator
from industrial_ai.knowledge.chunking.planning import Strategy, count

MAX_CHUNKS = 20_000
MAX_SPANS = 200_000
MAX_TEXT_BYTES = 16 * 1024 * 1024
MAX_WINDOW_PARTS = 4096
# 复制表头时定位和标题可能远大于正文，单独限制两层记录的序列化总量。
MAX_RECORD_BYTES = 128 * 1024 * 1024
type Level = Literal["parent", "child"]
type Offset = Annotated[int, Field(strict=True, ge=0, le=1_000_000)]
type WarningCode = Annotated[str, Field(pattern="^[A-Z][A-Z0-9_]{0,63}$")]


def digest(value: str) -> str:
    """计算稳定的内容摘要。

    采用原始 UTF-8 文本，不对数字、空格或大小写做二次规范化。
    """
    return sha256(value.encode("utf-8")).hexdigest()


class _Contract(BaseModel):
    """冻结所有权威字段并拒绝未知输入。

    坐标不能包含无穷值，错误表示不携带业务原文。
    """

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True, allow_inf_nan=False
    )


class Span(_Contract):
    """一个连续文本片段或一个完整表格字段的出处。

    表格定位记录物理块内的格序号及逻辑行列、合并范围和真实表头引用。
    公式表达式只在无缓存值时作为表达式展示，禁止将其当作计算结果。
    """

    order: Index
    locator: Locator
    page: Index | None
    bbox: BBox | None
    line: Index | None
    end_line: Index | None
    sheet: str | None = Field(max_length=128, repr=False)
    table_id: Locator | None
    cell: Index | None
    row: Index | None
    column: Index | None
    row_span: Index | None
    col_span: Index | None
    header: bool
    header_ref: Locator | None
    field: Literal["text", "cached", "formula"]
    raw_start: Offset
    raw_end: Offset
    clean_start: Offset
    clean_end: Offset
    start: Offset
    end: Offset
    repeated: bool

    def location(self) -> tuple[object, ...]:
        """返回同一原文字段不可变化的物理和逻辑定位。

        重叠标志与片内起点可以变化，原件页框、表头引用和字段种类必须相同。
        """
        return (
            self.order,
            self.locator,
            self.page,
            self.bbox,
            self.line,
            self.end_line,
            self.sheet,
            self.table_id,
            self.cell,
            self.row,
            self.column,
            self.row_span,
            self.col_span,
            self.header,
            self.header_ref,
            self.field,
        )

    @model_validator(mode="after")
    def validate_ranges(self) -> Self:
        """核对三类偏移与单元格的完整性。

        换行合并可以使清洗长度较短，但不能凭空增加原件长度。
        """
        size = self.end - self.start
        if (
            size < 0
            or size != self.clean_end - self.clean_start
            or self.raw_end - self.raw_start < size
        ):
            raise ValueError("片段偏移不一致")
        fields = (self.table_id, self.row, self.column, self.row_span, self.col_span)
        if self.cell is None:
            if (
                any(v is not None for v in fields)
                or self.field != "text"
                or self.header
                or self.header_ref is not None
                or self.sheet is not None
                or size == 0
            ):
                raise ValueError("正文定位无效")
        elif any(v is None for v in fields) or (self.header and self.header_ref is not None):
            raise ValueError("表格字段定位无效")
        if (self.page is None) != (self.bbox is None):
            raise ValueError("固定版式定位不完整")
        if self.end_line is not None and (self.line is None or self.end_line < self.line):
            raise ValueError("行范围无效")
        return self


class ChunkView(_Contract):
    """向当前有权主体返回的切片内容。

    该视图只表示原版的处理结果，不能推断索引、检索或发布已经获准。
    """

    chunk_id: UUID
    chunk_set_id: UUID
    parent_id: UUID | None
    kind: Level
    ordinal: Index
    text: str = Field(min_length=1, max_length=8192, repr=False)
    headings: tuple[Annotated[str, Field(max_length=1024)], ...] = Field(max_length=16, repr=False)
    token_count: int = Field(strict=True, ge=1, le=8192)
    spans: tuple[Span, ...] = Field(min_length=1, max_length=MAX_WINDOW_PARTS, repr=False)
    warnings: tuple[WarningCode, ...] = Field(max_length=32)


class _Chunk(ChunkView):
    """额外携带内容校验信息的内部记录。

    序号区分正文相同但位置不同的语义块。片段可回查到原版与清洗版。
    """

    content_hash: Digest

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """逐项校验正文、定位连续性和切片身份。

        表格同行用制表符分列，跨行或跨块用换行。缺失分隔符会把两个量值
        拼成新数值。窗口内同一字段只能出现一次，重叠仅发生在不同窗口之间。
        """
        if (
            not self.text.strip()
            or self.token_count != count(self.text)
            or self.content_hash != digest(self.text)
        ):
            raise ValueError("切片为空或计量错误")
        end = 0
        previous: Span | None = None
        seen: set[tuple[int, int | None]] = set()
        for span in self.spans:
            separator = ""
            if previous is not None:
                same_row = (
                    previous.order == span.order
                    and span.row is not None
                    and previous.row == span.row
                )
                separator = "\t" if same_row else "\n"
            key = (span.order, span.cell)
            if (
                key in seen
                or span.start != end + len(separator)
                or span.end > len(self.text)
                or self.text[end : span.start] != separator
            ):
                raise ValueError("片段不连续")
            seen.add(key)
            previous = span
            end = span.end
        if end != len(self.text) or self.chunk_id != chunk_identifier(
            self.chunk_set_id,
            self.kind,
            self.ordinal,
            self.parent_id,
            self.content_hash,
            self.spans,
            self.headings,
            self.warnings,
        ):
            raise ValueError("切片版本或定位不符")
        return self


class ParentChunk(_Chunk):
    """承载连续上下文的父块。

    父块没有上一级引用，同一集合中至少有一个子块。
    """

    kind: Literal["parent"] = "parent"
    parent_id: None = None


class ChildChunk(_Chunk):
    """检索用的精细切片。

    仅引用同一个集合的一个父块，禁止跨版回填。
    """

    kind: Literal["child"] = "child"
    parent_id: UUID


def chunk_identifier(
    set_id: UUID,
    kind: Level,
    ordinal: int,
    parent: UUID | None,
    content_hash: str,
    spans: tuple[Span, ...],
    headings: tuple[str, ...],
    warnings: tuple[str, ...],
) -> UUID:
    """为切片计算含来源、策略域和正文摘要的稳定标识。

    使用确定顺序和分段长度前缀，防止标题、警告和定位串接产生歧义。
    """
    state = sha256()
    for value in (
        kind,
        str(ordinal),
        str(parent),
        content_hash,
        str(len(headings)),
        *headings,
        str(len(warnings)),
        *warnings,
        *(s.model_dump_json() for s in spans),
    ):
        data = value.encode()
        state.update(len(data).to_bytes(4, "big"))
        state.update(data)
    return uuid5(set_id, state.hexdigest())


class ChunkOrigin(_Contract):
    """集合身份所绑定的不可变输入。

    同内容跨租户、跨文档版本、跨清洗或切片策略时不能复用切片编号。
    """

    schema_version: Literal[1] = 1
    tenant_id: UUID
    project_id: UUID
    space_id: UUID
    document_id: UUID
    version_id: UUID
    source_ref: UUID
    parse_id: UUID
    clean_id: UUID
    clean_digest: Digest
    rule_version: str = Field(min_length=1, max_length=64)
    classification: Literal["D1_public", "D2_internal", "D3_restricted"]
    format: Format
    strategy: Strategy

    @field_validator("strategy", mode="before")
    @classmethod
    def stored_strategy(cls, value: object) -> object:
        """还原初版集合，避免把历史定位按新规则解释。

        工作进程传入已构造的策略。只有读取旧的完整序列化记录时才补记初版。
        """
        if isinstance(value, dict) and value.keys() == Strategy.model_fields.keys() - {
            "boundary_revision"
        }:
            return {**value, "boundary_revision": 1}
        return value

    def identity(self) -> UUID:
        """将所有来源标识和策略参数纳入同一命名空间。

        内容摘要来自清洗版本，稳定性不依赖执行时间、重试次数或凭据。
        """
        basis = ChunkOrigin.model_validate({k: getattr(self, k) for k in ChunkOrigin.model_fields})
        if self.strategy.boundary_revision == 1:
            encoded = basis.model_dump_json(exclude={"strategy": {"boundary_revision"}})
            return uuid5(self.clean_id, digest(encoded))
        return uuid5(self.clean_id, digest(basis.model_dump_json()))


class ChunkSet(ChunkOrigin):
    """以单个清洗修订和策略版本为边界的父子集合。

    子块只能包含其父块的真实来源与文本，不允许独立提供无出处的摘要。
    """

    chunk_set_id: UUID
    parents: tuple[ParentChunk, ...] = Field(min_length=1, max_length=MAX_CHUNKS, repr=False)
    children: tuple[ChildChunk, ...] = Field(min_length=1, max_length=MAX_CHUNKS, repr=False)

    @model_validator(mode="after")
    def linked(self) -> Self:
        """核对归属、顺序和父子片段包含关系。

        每个父块独立建立片段索引。按块和单元格定位，避免全文相同的多个出处混用。
        """
        if (
            self.identity() != self.chunk_set_id
            or len(self.parents) + len(self.children) > MAX_CHUNKS
        ):
            raise ValueError("切片集合标识或数量无效")
        ids: set[UUID] = set()
        total = size = 0
        for items, limit in (
            (self.parents, self.strategy.parent_tokens),
            (self.children, self.strategy.child_tokens),
        ):
            for n, chunk in enumerate(items, 1):
                total += len(chunk.spans)
                size += chunk.token_count
                if (
                    chunk.ordinal != n
                    or chunk.chunk_set_id != self.chunk_set_id
                    or chunk.chunk_id in ids
                    or total > MAX_SPANS
                    or size > MAX_TEXT_BYTES
                    or (chunk.token_count > limit) != ("OVERSIZE" in chunk.warnings)
                ):
                    raise ValueError("切片编号、归属或预算无效")
                ids.add(chunk.chunk_id)
        child_index = 0
        for parent in self.parents:
            start = child_index
            while (
                child_index < len(self.children)
                and self.children[child_index].parent_id == parent.chunk_id
            ):
                child_index += 1
            if child_index == start:
                raise ValueError("父块没有子块")
            _check_children(parent, self.children[start:child_index])
        if child_index != len(self.children):
            raise ValueError("子块引用了其他版本或父块")
        return self


def _check_children(parent: ParentChunk, children: tuple[ChildChunk, ...]) -> None:
    """以原始块和单元格为键验证子引用，覆盖全部父块证据。

    子块必须按父块顺序取材，可以重复表头和重叠正文。所有字段均须覆盖，
    包括段内空白、换行、代码缩进和空单元格。单元格不能再按字符切分。
    """
    fields = {(s.order, s.cell): (i, s) for i, s in enumerate(parent.spans)}
    coverage: dict[tuple[int, int | None], int] = {}
    for child in children:
        last_index = -1
        for span in child.spans:
            key = (span.order, span.cell)
            if key not in fields:
                raise ValueError("子块跨越父块来源")
            index, first = fields[key]
            cursor = coverage.get(key, first.clean_start)
            if (
                index <= last_index
                or span.location() != first.location()
                or span.clean_start < first.clean_start
                or span.clean_start > cursor
                or span.clean_end > first.clean_end
                or span.raw_start < first.raw_start
                or span.raw_end > first.raw_end
                or (span.clean_start == first.clean_start and span.raw_start != first.raw_start)
                or (span.clean_end == first.clean_end and span.raw_end != first.raw_end)
                or (
                    span.cell is not None
                    and (span.clean_start != first.clean_start or span.clean_end != first.clean_end)
                )
            ):
                raise ValueError("子块超出父块字段")
            last_index = index
            offset = first.start + span.clean_start - first.clean_start
            if (
                parent.text[offset : offset + span.end - span.start]
                != child.text[span.start : span.end]
            ):
                raise ValueError("子块与父块的文本不一致")
            coverage[key] = max(cursor, span.clean_end)
    for key, (_, field) in fields.items():
        if coverage.get(key) != field.clean_end:
            raise ValueError("子块缺少父块字段或正文")


class ChunkPage(_Contract):
    """按类型和可选父块筛选的受权切片页。

    游标仅能引用当前查询范围内真实返回的切片，不提供跨集合寻址。
    """

    chunk_set_id: UUID
    document_id: UUID
    version_id: UUID
    clean_id: UUID
    strategy: Strategy
    parent_count: Index
    child_count: Index
    matched_count: Index
    items: tuple[ChunkView, ...]
    next_cursor: UUID | None
