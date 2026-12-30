"""在当前目录授权下逐段核对引用的原件位置。

入口只消费本次上下文登记的引用。检索端另在调用前后核验发布、投递代际和
工作权限。这里回读解析与清洗修订，只交付实际坐标和对应原文字段的摘要。
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.bootstrap.knowledge import build_cleaner, chunk_input
from industrial_ai.contracts.document import Block, DocumentIR
from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.knowledge.catalog.service import Catalog
from industrial_ai.knowledge.chunking.contracts import ChildChunk, ParentChunk, Span, digest
from industrial_ai.knowledge.chunking.engine import ChunkInput, _span
from industrial_ai.knowledge.chunking.planning import Part, cell_text
from industrial_ai.knowledge.context.contracts import Citation
from industrial_ai.knowledge.rag.contracts import Citation as RetrievalCitation
from industrial_ai.platform.security.contracts import Action
from industrial_ai.platform.security.pg_access import PgAccess
from industrial_ai.runtime.agent_runtime.contracts import RunContext

type _Locations = tuple[dict[str, Any], ...]
type _Groups = dict[tuple[UUID, UUID], dict[UUID, list[int]]]


@dataclass(frozen=True, slots=True, repr=False)
class SourceQuote:
    """由当前批次证据登记表解析的引文范围。

    text 是完整交付片段。start 与 end 为片内从零开始的字符半开区间，
    不能传入答案字符串的位置、文件字节偏移或模型重新拼接的片段。
    """

    citation: Citation
    text: str
    start: int
    end: int


def _group(quotes: tuple[SourceQuote, ...]) -> _Groups:
    """按不可变文档版本和证据号分组，保留调用方原有的引文次序。

    一份证据可以被多个事实引用。定位元数据只按唯一证据计量一次，
    同一编号却给出不同正文或出处时整批拒绝。
    """
    if not isinstance(quotes, tuple) or not 1 <= len(quotes) <= 128:
        raise DomainError(ErrorCode.CITATION_INVALID, "引用数量无效")
    groups: _Groups = {}
    seen: dict[UUID, SourceQuote] = {}
    used = 0
    for index, quote in enumerate(quotes):
        if (
            not isinstance(quote, SourceQuote)
            or not isinstance(quote.citation, Citation)
            or type(quote.text) is not str
            or type(quote.start) is not int
            or type(quote.end) is not int
            or not 0 <= quote.start < quote.end <= len(quote.text) <= 8192
            or not quote.text[quote.start : quote.end].strip()
        ):
            raise DomainError(ErrorCode.CITATION_INVALID, "引文范围无效")
        ref = Citation.model_validate(quote.citation)
        first = seen.get(ref.evidence_id)
        if first is None:
            seen[ref.evidence_id] = quote
            used += len(ref.source_json.encode())
            if used > 16 * 1024 * 1024:
                raise DomainError(ErrorCode.DOC_LIMIT, "引用登记信息超出上下文上限")
        elif first.citation != ref or first.text != quote.text:
            raise DomainError(ErrorCode.CITATION_INVALID, "同一证据的登记信息不一致")
        group = groups.setdefault((ref.document_id, ref.version_id), {})
        group.setdefault(ref.evidence_id, []).append(index)
    return groups


def _registered(ref: Citation, run: RunContext) -> RetrievalCitation:
    """核对受信登记项和检索时固定的原版、集合及命中层级。

    应用只按登记表解析来源。模型不能自行选择文档、声明父片权限或提供坐标。
    """
    item = RetrievalCitation.model_validate_json(ref.source_json)
    binding = item.binding
    if item.tenant_id != run.principal.tenant_id or item.project_id != run.project_id:
        raise DomainError(ErrorCode.ACL_DENIED, "引用不属于本次工作范围")
    if (
        item.evidence_id != ref.evidence_id
        or item.chunk_id != ref.chunk_id
        or item.content_hash != ref.content_hash
        or item.matches[0].rank != ref.rank
        or binding.document_id != ref.document_id
        or binding.version_id != ref.version_id
        or binding.chunk_set_id != ref.chunk_set_id
        or binding.generation_id != ref.generation_id
    ):
        raise DomainError(ErrorCode.CITATION_INVALID, "引用与检索登记不符")
    for hit in item.matches:
        source = hit.candidate.source
        if (
            hit.candidate.binding != binding
            or source.chunk_set_id != binding.chunk_set_id
            or source.generation_id != binding.generation_id
            or (source.parent_id if item.kind == "parent" else source.chunk_id) != item.chunk_id
            or (
                item.kind == "child"
                and (source.ordinal != item.ordinal or source.content_hash != item.content_hash)
            )
        ):
            raise DomainError(ErrorCode.CITATION_INVALID, "引用与命中来源不符")
    return item


@dataclass(frozen=True, slots=True, repr=False)
class _Field:
    """已核对的一个原始字段，生命周期限定在当前版本的读取事务内。

    位置映射是完整字段的字符边界数组。空数组表示该字段没有发生排版变换。
    """

    span: Span
    headings: tuple[str, ...]
    original: str
    cleaned: str
    offsets: tuple[int, ...]

    def clip(self, quote: SourceQuote) -> dict[str, Any] | None:
        """取引文与本字段的实际交集，分别定位清洗版和原版。

        片间的换行与制表符只用于展示。空格位和未命中的字段不生成虚构坐标，
        也不将相邻单元格拼成一个原始数值。
        """
        span = self.span
        left, right = max(quote.start, span.start), min(quote.end, span.end)
        if left >= right:
            return None
        start = span.clean_start + left - span.start
        end = span.clean_start + right - span.start
        # 清洗可能去掉前导空白，也可能把 CRLF 合并为单字符。两个边界必须
        # 各自查表，不能用片内长度推算原文长度，更不能搜索同一段重复字面。
        before = self.offsets[start] if self.offsets else start
        after = self.offsets[end] if self.offsets else end
        if not 0 <= span.raw_start <= before < after <= span.raw_end <= len(self.original):
            raise DomainError(ErrorCode.CITATION_INVALID, "引文超出原始字段")
        location = span.model_dump(mode="json", exclude_none=True)
        # 多行 CSV 字段和 Markdown 代码的行号可以继续收窄。标题下划线等
        # 结构行不一定出现在字面中，只有原登记行数与字段换行数吻合才细分。
        if (
            span.line is not None
            and span.end_line is not None
            and span.end_line > span.line
            and self.cleaned.count("\n") == span.end_line - span.line
        ):
            location["line"] = span.line + self.cleaned.count("\n", 0, start)
            location["end_line"] = span.line + self.cleaned.count("\n", 0, end - 1)
        return {
            **location,
            "headings": list(self.headings),
            "start": left,
            "end": right,
            "clean_start": start,
            "clean_end": end,
            "raw_start": before,
            "raw_end": after,
            "raw_hash": digest(self.original[before:after]),
        }


def _fields(
    source: ChunkInput,
    original: DocumentIR,
    blocks: dict[int, Block],
    item: RetrievalCitation,
    text: str,
) -> tuple[_Field, ...]:
    """按真实块序号重算完整切片身份和每个来源的映射。

    清洗正文已去除重复页边，块序号因此可能不连续。普通重复段落、跨页表头
    和重叠行组仍必须使用各自登记的位置，不能沿重复映射跳转到首次出现处。
    """
    model = ParentChunk if item.kind == "parent" else ChildChunk
    parent_id = None if item.kind == "parent" else item.matches[0].candidate.source.parent_id
    chunk = model.model_validate(
        {
            "chunk_id": item.chunk_id,
            "chunk_set_id": item.binding.chunk_set_id,
            "kind": item.kind,
            "ordinal": item.ordinal,
            "parent_id": parent_id,
            "text": text,
            "token_count": len(text.encode()),
            "content_hash": item.content_hash,
            "headings": item.headings,
            "spans": tuple(s.model_dump() for s in item.spans),
            "warnings": item.warnings,
        }
    )
    anchor = next((s for s in chunk.spans if not s.repeated), chunk.spans[0])
    if blocks[anchor.order].headings != item.headings:
        raise DomainError(ErrorCode.CITATION_INVALID, "引用章节已变化")
    fields: list[_Field] = []
    for span in chunk.spans:
        block = blocks[span.order]
        raw = original.blocks[span.order - 1]
        part = Part(span.order, span.clean_start, span.clean_end, span.cell, repeated=span.repeated)
        if _span(source, block, part, span.start) != span:
            raise DomainError(ErrorCode.CITATION_INVALID, "引文定位与原版不符")
        before: str | None
        if span.cell is None:
            value, before = block.text, raw.text
        else:
            # 单元格索引是物理块内的一基序号，不能按稀疏表的逻辑行列反推。
            # 公式、缓存和文字独立寻址，表达式不求值，缺少缓存也不补零。
            value = cell_text(block.cells[span.cell - 1])
            cell = raw.cells[span.cell - 1]
            values = {"text": cell.text, "formula": cell.formula, "cached": cell.cached}
            before = values[span.field]
        if (
            not isinstance(before, str)
            or value[span.clean_start : span.clean_end] != text[span.start : span.end]
        ):
            raise DomainError(ErrorCode.CITATION_INVALID, "引用字面与清洗字段不符")
        offsets = source.offsets.get((span.order, span.cell), ()) if span.field == "text" else ()
        if not offsets and value != before:
            raise DomainError(ErrorCode.CITATION_INVALID, "原始字段缺少可逆映射")
        fields.append(_Field(span, raw.headings, before, value, offsets))
    return tuple(fields)


def _verify(
    engine: Engine,
    access: PgAccess,
    catalog: Catalog,
    run: RunContext,
    quotes: tuple[SourceQuote, ...],
) -> tuple[_Locations, ...]:
    """同一原版只回读一次，在目录授权事务内完成分段核对。

    目录核验对象字节，解析和清洗端口逐级校验摘要。调用前后检索端复查
    权限和真实代际，本次读取仍独立核对当前智能体、审批及实际片段读权。
    """
    if (
        run.principal != access.principal
        or run.project_id != access.project_id
        or run.trace_id != access.trace_id
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "原文回查与运行身份不符")
    groups = _group(quotes)
    cleaner = build_cleaner(engine, access, catalog)
    result: list[_Locations] = [()] * len(quotes)
    size = 0
    for (doc, version), group in groups.items():
        if datetime.now(UTC) >= run.deadline:
            raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "回查原文时工作已到期")
        entries = {key: _registered(quotes[ids[0]].citation, run) for key, ids in group.items()}
        binding = next(iter(entries.values())).binding
        with cleaner.processing_source(doc, version, "index.read") as (conn, ir, actor, trace):
            if (
                conn.engine is not engine
                or actor != run.principal.principal_id
                or trace != run.trace_id
                or ir.tenant_id != run.principal.tenant_id
                or ir.project_id != run.project_id
            ):
                raise DomainError(ErrorCode.ACL_DENIED, "原文读取端口与本次运行不一致")
            # 上游已核对原件字节，无需再次下载。仍须复核智能体对私有空间的
            # 授权及固定代际，不能让同一操作者的其他智能体复用本次读取权。
            current, approval = catalog.retrieval_version(
                conn, access, run.agent_id, doc, version, binding.generation_id, verify_bytes=False
            )
            if (
                current.revision != binding.document_revision
                or current.space_id != binding.knowledge_space_id
                or ir.document_id != doc
                or ir.version_id != version
                or ir.space_id != current.space_id
                or current.source_ref != ir.source_ref
                or current.classification != ir.classification
                or approval != binding.approval_id
            ):
                raise DomainError(ErrorCode.EVIDENCE_REVOKED, "原件或发布审批已变化")
            resources: set[UUID] = set()
            for entry in entries.values():
                if (
                    entry.binding != binding
                    or entry.source_ref != ir.source_ref
                    or entry.parse_id != ir.parse_id
                    or entry.clean_id != ir.clean_id
                    or entry.classification != ir.classification
                ):
                    raise DomainError(ErrorCode.EVIDENCE_REVOKED, "引用的处理修订已变化")
                resources.add(entry.chunk_id)
                resources.update(hit.candidate.source.chunk_id for hit in entry.matches)
            for resource in sorted(resources):
                access.authorize(conn, resource, Action.READ, str(binding.chunk_set_id))

            # 仅复用字段及偏移映射。历史集合的切片策略由检索端按保存版本
            # 复核，这里不以默认策略重切，也不查询整份父子块正文。
            source = chunk_input(ir)
            original = ir.restore()
            blocks = {block.order: block for block in source.blocks}
            for key, indexes in group.items():
                try:
                    fields = _fields(
                        source, original, blocks, entries[key], quotes[indexes[0]].text
                    )
                except (KeyError, IndexError, ValueError, TypeError):
                    raise DomainError(ErrorCode.CITATION_INVALID, "引用来源无法还原") from None
                for index in indexes:
                    positions = []
                    for field in fields:
                        position = field.clip(quotes[index])
                        if position is None:
                            continue
                        encoded = json.dumps(position, ensure_ascii=False, separators=(",", ":"))
                        size += len(encoded.encode())
                        if size > 1_048_576:
                            raise DomainError(ErrorCode.DOC_LIMIT, "引用定位超出业务数据上限")
                        positions.append(position)
                    if not positions:
                        raise DomainError(ErrorCode.CITATION_INVALID, "引文没有原文位置")
                    result[index] = tuple(positions)
            if datetime.now(UTC) >= run.deadline:
                raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "原文回查已到期")
    return tuple(result)


def verify_sources(
    engine: Engine,
    access: PgAccess,
    catalog: Catalog,
    run: RunContext,
    quotes: tuple[SourceQuote, ...],
) -> tuple[tuple[dict[str, Any], ...], ...]:
    """按输入顺序返回每条引文在解析原文中的精确位置与原文字面摘要。

    任一项缺失、过期或错配都不交付部分结果。原件、清洗文本、问题和
    解析异常仅在本地处理，不进入日志、错误明细或外部模型。
    """
    if not isinstance(run, RunContext) or not isinstance(run.trace_id, UUID):
        raise DomainError(ErrorCode.ACL_DENIED, "缺少原文回查所需的受信运行")
    detail = ErrorDetail(type="correlation_id", message=str(run.trace_id))
    try:
        return _verify(engine, access, catalog, RunContext.model_validate(run), quotes)
    except DomainError as exc:
        code, retryable = exc.code, exc.retryable
    except (TypeError, ValueError, KeyError, IndexError, OverflowError):
        code, retryable = ErrorCode.CITATION_INVALID, False
    except (OSError, SQLAlchemyError):
        code, retryable = ErrorCode.DEPENDENCY_UNAVAILABLE, True
    raise DomainError(code, "引用原文回查未通过", [detail], retryable=retryable) from None
