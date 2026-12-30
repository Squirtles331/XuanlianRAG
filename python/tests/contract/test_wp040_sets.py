"""WP-040 从六种真实解析入口到父子证据集合的离线合同。

仅使用虚构的上传字节和身份。独立核对原版位置、清洗位置、切片字面和摘要，
并检验即使重新计算切片标识也不能跨父块或跨版本替换证据。
"""

import hashlib
import json
from dataclasses import replace
from uuid import UUID

import pytest
from pydantic import ValidationError
from tests.contract.test_wp038_office import sample_docx, sample_xlsx
from tests.contract.test_wp038_pdf import _document, sample_pdf
from tests.contract.test_wp039_transform import _CSV, _MD, _TXT, _page, _parse

from industrial_ai.bootstrap.knowledge import chunk_input
from industrial_ai.contracts.document import DocumentIR
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.chunking.contracts import (
    ChildChunk,
    ChunkSet,
    Span,
    chunk_identifier,
)
from industrial_ai.knowledge.chunking.engine import build_chunks, verify_source
from industrial_ai.knowledge.chunking.planning import Strategy
from industrial_ai.knowledge.cleaning.contracts import CleanIR
from industrial_ai.knowledge.cleaning.transform import transform

pytestmark = pytest.mark.contract


def _sha(text: str) -> str:
    """独立计算 UTF-8 字面摘要。

    不借助被测模块的序列化或摘要辅助函数。
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _assert_location(source: DocumentIR, clean: CleanIR, span: Span, value: str) -> None:
    """在对应原件字段上反查字符和物理位置。

    字段序号是一基，字符偏移是零基。测试中的换行合并是唯一改变区间内部
    长度的规则，原始切点不能落在回车与换行之间。
    """
    old, new = source.blocks[span.order - 1], clean.blocks[span.order - 1]
    assert old.order == new.order == span.order
    assert (span.table_id, span.sheet) == (old.table_id, old.sheet)
    if span.cell is None:
        assert span.field == "text"
        original, normalized = old.text, new.text
        position = old.locator, old.page, old.bbox, old.line, old.end_line
    else:
        before, after = old.cells[span.cell - 1], new.cells[span.cell - 1]
        assert (span.row, span.column) == (before.row, before.column)
        assert (span.row_span, span.col_span) == (before.row_span, before.col_span)
        assert (span.header, span.header_ref) == (before.header, before.header_ref)
        position = before.locator, before.page, before.bbox, before.line, before.end_line
        original = getattr(before, span.field)
        normalized = getattr(after, span.field)
        assert value == normalized == (after.text or after.cached or after.formula or "")
    assert (span.locator, span.page, span.bbox, span.line, span.end_line) == position
    assert 0 <= span.clean_start <= span.clean_end <= len(normalized)
    assert 0 <= span.raw_start <= span.raw_end <= len(original)
    assert normalized[span.clean_start : span.clean_end] == value
    assert original[span.raw_start : span.raw_end].replace("\r\n", "\n") == value


@pytest.mark.parametrize(
    ("kind", "data"),
    [
        ("pdf", sample_pdf()),
        ("docx", sample_docx()),
        ("xlsx", sample_xlsx()),
        ("csv", _CSV),
        ("txt", _TXT),
        ("md", _MD),
    ],
    ids=["pdf", "docx", "xlsx", "csv", "txt", "md"],
)
def test_tc040_parse_clean_chunk_by_format(kind: str, data: bytes) -> None:
    """TC-040-POS 六种格式都可在父块和子块中反查原件。

    覆盖跨页表、合并范围、公式与缺失缓存、空字段、重复表格和标题路径。
    同一版本重复构建，完整序列化结果必须一致。
    """
    source = _parse(kind, data)
    ir = transform(source)
    before = ir.model_dump_json()
    result = build_chunks(chunk_input(ir, strategy=Strategy()))
    replay = build_chunks(chunk_input(transform(source), strategy=Strategy()))
    encoded = result.model_dump_json()
    assert encoded == replay.model_dump_json()
    assert ChunkSet.model_validate_json(encoded) == result
    assert ir.model_dump_json() == before
    assert result.clean_digest == _sha(before)
    for key in (
        "tenant_id",
        "project_id",
        "space_id",
        "document_id",
        "version_id",
        "source_ref",
        "parse_id",
        "clean_id",
        "rule_version",
        "classification",
        "format",
    ):
        assert getattr(result, key) == getattr(ir, key)
    expected = {
        (block.order, cell)
        for block in ir.body
        for cell in (range(1, len(block.cells) + 1) if block.cells else (None,))
    }
    parents = {p.chunk_id for p in result.parents}
    assert parents == {c.parent_id for c in result.children}
    for chunks in (result.parents, result.children):
        seen: dict[tuple[int, int | None], Span] = {}
        for index, chunk in enumerate(chunks, 1):
            assert chunk.ordinal == index and chunk.chunk_set_id == result.chunk_set_id
            assert chunk.token_count == len(chunk.text.encode("utf-8"))
            assert chunk.content_hash == _sha(chunk.text)
            assert chunk.headings == ir.blocks[chunk.spans[0].order - 1].headings
            for span in chunk.spans:
                _assert_location(source, ir, span, chunk.text[span.start : span.end])
                seen[span.order, span.cell] = span
        assert set(seen) == expected
        if kind == "csv":
            field = seen[1, 5]
            assert (field.raw_start, field.raw_end) == (2, 8)
            assert (field.clean_start, field.clean_end) == (0, 5)
            assert (field.line, field.end_line) == (2, 3)
            assert seen[1, 12].start == seen[1, 12].end
        elif kind == "pdf":
            assert (seen[5, 4].page, seen[6, 4].page) == (1, 2)
            assert seen[6, 4].header_ref == seen[5, 2].locator
        elif kind == "docx":
            assert seen[4, 2].col_span == seen[4, 3].row_span == 2
        elif kind == "xlsx":
            assert seen[1, 7].field == "formula"
            assert seen[1, 2].col_span == 2 and seen[2, 1].sheet == "备注"
        elif kind == "md":
            assert seen[2, 4].locator != seen[3, 4].locator
        else:
            assert seen[2, None].raw_start == 2


def test_trimmed_repeated_text_maps_each_overlap_without_search() -> None:
    """M14-FUNC 重复字面不能靠查找首次出现位置还原。

    去掉前后空格后，多字节重复内容会生成多个重叠片，所有切点偏移都必须一致。
    """
    source = _parse("txt", ("   " + "机器复查。" * 480 + "  ").encode())
    ir = transform(source)
    result = build_chunks(chunk_input(ir, strategy=Strategy()))
    assert len(result.children) > len(result.parents) > 2
    for chunk in (*result.parents, *result.children):
        (span,) = chunk.spans
        _assert_location(source, ir, span, chunk.text)
        assert span.raw_start == span.clean_start + 3
        assert span.raw_end == span.clean_end + 3


def test_hidden_margins_keep_original_block_numbers() -> None:
    """只切分正文视图，不把重复页边恢复成待检索的内容。

    页内相同文字属于独立位置，忽略页边后也不能重新编号。
    """
    source = _parse("pdf", _document(_page("机组甲"), _page("机组乙"), _page("机组丙")))
    ir = transform(source)
    assert len(ir.body) < len(ir.blocks)
    result = build_chunks(chunk_input(ir, strategy=Strategy()))
    for items in (result.parents, result.children):
        assert {s.order for x in items for s in x.spans} == {b.order for b in ir.body}
        assert sum(x.text.count("原值-0.30%") for x in items) == 3


def test_identical_content_is_scoped_by_revision_and_strategy() -> None:
    """M14-FUNC 同一字面在不同主体、版本和策略下的编号必须隔离。

    即使短文本只生成单个窗口，也应针对新的口径重新分配身份。
    """
    doc = _parse("txt", _TXT)
    ir = transform(doc)
    baseline = build_chunks(chunk_input(ir, strategy=Strategy()))
    variants = [
        build_chunks(chunk_input(ir, strategy=strategy))
        for strategy in (
            Strategy(parent_tokens=800),
            Strategy(child_tokens=500),
            Strategy(overlap_percent=15),
        )
    ]
    for field in ("version_id", "tenant_id", "space_id", "parse_id"):
        other = transform(doc.model_copy(update={field: UUID(int=701)}))
        variants.append(build_chunks(chunk_input(other, strategy=Strategy())))
    all_sets = [baseline, *variants]
    assert len({r.chunk_set_id for r in all_sets}) == len(all_sets)
    assert len({r.parents[0].content_hash for r in all_sets}) == 1
    assert len({r.parents[0].chunk_id for r in all_sets}) == len(all_sets)
    assert len({r.children[0].chunk_id for r in all_sets}) == len(all_sets)


def _reidentify(child: ChildChunk) -> ChildChunk:
    """重算修改后的单个切片标识，排除仅靠编号不符而拒绝的情况。

    先单独反序列化子块，确保反例针对的是父子关系校验。
    """
    identifier = chunk_identifier(
        child.chunk_set_id,
        child.kind,
        child.ordinal,
        child.parent_id,
        child.content_hash,
        child.spans,
        child.headings,
        child.warnings,
    )
    return ChildChunk.model_validate({**child.model_dump(), "chunk_id": identifier})


@pytest.mark.parametrize("case", ["wrong_parent", "column", "raw", "text", "missing", "warning"])
def test_tc040_reidentified_child_must_still_match_parent(case: str) -> None:
    """TC-040-NEG 重算子块编号也不能变造证据、遗漏字段或隐瞒计量。

    两张表正文完全相同，但表格编号及物理位置不同。移用另一处证据必须失败。
    """
    result = build_chunks(chunk_input(transform(_parse("md", _MD))))
    children = list(result.children)
    current, duplicate = children[1:3]
    assert current.text == duplicate.text and current.parent_id != duplicate.parent_id
    span = current.spans[-1]
    if case == "wrong_parent":
        forged = current.model_copy(update={"spans": duplicate.spans})
    elif case in ("column", "raw"):
        change = {"column": 7} if case == "column" else {"raw_end": span.raw_end + 1}
        altered = span.model_copy(update=change)
        forged = current.model_copy(update={"spans": (*current.spans[:-1], altered)})
    elif case == "warning":
        forged = current.model_copy(update={"warnings": ("OVERSIZE",)})
    else:
        spans = current.spans
        value = current.text.replace("-2.50%", "+2.50%")
        if case == "missing":
            spans = spans[:-1]
            value = current.text[: spans[-1].end]
        assert value != current.text
        forged = current.model_copy(
            update={
                "text": value,
                "content_hash": _sha(value),
                "token_count": len(value.encode()),
                "spans": spans,
            }
        )
    children[1] = _reidentify(forged)
    with pytest.raises(ValidationError):
        ChunkSet.model_validate({**result.model_dump(), "children": tuple(children)})


@pytest.mark.parametrize(
    "case", ["strategy", "clean_digest", "foreign", "parent_id", "hash", "count", "empty", "offset"]
)
def test_invalid_serialized_set_fails_closed(case: str) -> None:
    """M14-EDGE 读回损坏或跨版拼接的序列化结果时必须拒绝。

    不可用同内容的另一清洗修订覆盖当前版本，不能放过计量、哈希或片内坐标变化。
    """
    doc = _parse("txt", _TXT)
    result = build_chunks(chunk_input(transform(doc)))
    encoded = json.loads(result.model_dump_json())
    first = encoded["children"][0]
    if case == "strategy":
        encoded["strategy"]["overlap_percent"] = 15
    elif case == "clean_digest":
        encoded["clean_digest"] = "0" * 64
    elif case == "foreign":
        new_doc = doc.model_copy(update={"version_id": UUID(int=519)})
        other = build_chunks(chunk_input(transform(new_doc)))
        assert other.children[0].text == result.children[0].text
        encoded["children"] = other.model_dump(mode="json")["children"]
    elif case == "parent_id":
        first["parent_id"] = str(UUID(int=99))
    elif case == "hash":
        first["content_hash"] = "0" * 64
    elif case == "count":
        first["token_count"] += 1
    elif case == "empty":
        first["text"] = " "
        first["token_count"] = 1
        first["content_hash"] = _sha(" ")
    else:
        first["spans"][0]["start"] = 1
    with pytest.raises(ValidationError):
        ChunkSet.model_validate_json(json.dumps(encoded))


def test_tc040_oversize_and_hard_limit() -> None:
    """TC-040-EDGE 超候选长度的完整型号必须告警，超过硬限不产出部分结果。

    使用多余一位的同类编号，区分候选长度与真实拒绝边界。
    """
    identifier = "AX-" + "8" * 8189
    source = chunk_input(transform(_parse("txt", identifier.encode())))
    result = build_chunks(source)
    for item in (*result.parents, *result.children):
        assert item.text == identifier and item.token_count == 8192
        assert "OVERSIZE" in item.warnings
    too_long = transform(_parse("txt", (identifier + "9").encode()))
    with pytest.raises(DomainError) as err:
        build_chunks(chunk_input(too_long))
    assert err.value.code == ErrorCode.DOC_LIMIT


def test_empty_projection_cannot_create_a_successful_set() -> None:
    """无正文的端口输入不能被当成空结果提交。

    通过未经验证的副本模拟上游投影丢失，测试正常解析器不产生的坏输入。
    """
    ir = transform(_parse("txt", "有效正文".encode()))
    assert not ir.changes
    missing = ir.model_copy(update={"blocks": ()})
    with pytest.raises(DomainError) as exc:
        build_chunks(chunk_input(missing))
    assert exc.value.code == ErrorCode.DOC_CORRUPT


def test_tc040_cancel_then_replay_has_no_partial_state() -> None:
    """TC-040-NEG 构建中途租约失效必须立即停止。

    相同输入再次执行，应与全新输入的结果逐字节一致，不能拾取失败时的部分集合。
    """
    ir = transform(_parse("txt", ("设备核对。" * 1200).encode()))
    source = chunk_input(ir)
    checks = 0

    def cancel() -> None:
        """在进入分割逻辑后注入租约失效。

        只允许上层统一处理，算法不得擅自继续。
        """
        nonlocal checks
        checks += 1
        if checks == 5:
            raise DomainError(ErrorCode.STALE_FENCE, "测试取消")

    with pytest.raises(DomainError) as error:
        build_chunks(source, checkpoint=cancel)
    assert error.value.code == ErrorCode.STALE_FENCE and checks == 5
    assert build_chunks(source).model_dump_json() == build_chunks(chunk_input(ir)).model_dump_json()


@pytest.mark.parametrize(
    "limit", ["MAX_CHUNKS", "MAX_SPANS", "MAX_TEXT_BYTES", "MAX_WINDOW_PARTS", "MAX_RECORD_BYTES"]
)
def test_tc040_aggregate_limits_abort_before_delivery(
    limit: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M14-EDGE 数量、字段数、字节和单窗片段预算必须分别生效。

    在本地缩小一个上限触发拒绝，避免内存测试实际占满主机资源。
    """
    source = chunk_input(transform(_parse("csv", _CSV)))
    monkeypatch.setattr("industrial_ai.knowledge.chunking.engine." + limit, 1)
    with pytest.raises(DomainError) as error:
        build_chunks(source)
    assert error.value.code == ErrorCode.DOC_LIMIT


def test_tc040_deadline_is_not_a_corrupt_document(monkeypatch: pytest.MonkeyPatch) -> None:
    """超时与输入损坏必须分别返回对应的错误码。

    只改变本地时钟读数，不跳过实际分组和取消检查。
    """
    source = chunk_input(transform(_parse("txt", _TXT)))
    clock = iter((100.0, 100.5, 150.0))
    monkeypatch.setattr("industrial_ai.knowledge.chunking.engine.monotonic", lambda: next(clock))
    with pytest.raises(DomainError) as error:
        build_chunks(source)
    assert error.value.code == ErrorCode.DEADLINE_EXCEEDED


def test_tc040_recheck_source_does_not_trust_same_version_or_text() -> None:
    """保存的切片须与上游当前交付的真实原版逐字段比对。

    即使上游元数据标识和清洗字面仍相同，偏移丢失、原行变化或少了父块也不能交付。
    """
    source = chunk_input(transform(_parse("csv", _CSV)))
    result = build_chunks(source)
    verify_source(result, source)
    with pytest.raises(ValueError):
        verify_source(result, replace(source, offsets={}))
    block = source.blocks[0]
    first = block.cells[0].model_copy(update={"line": 7, "end_line": 7})
    moved = block.model_copy(update={"cells": (first, *block.cells[1:])})
    with pytest.raises(ValueError):
        verify_source(result, replace(source, blocks=(moved,)))
    with pytest.raises(ValueError):
        verify_source(result.model_copy(update={"parents": ()}), source)
    with pytest.raises(ValueError):
        verify_source(result, chunk_input(transform(_parse("txt", _TXT))))


def test_invalid_port_coordinates_fail_before_delivery() -> None:
    """端口提供了重复块号、次序错误或者过短字符映射时终止构建。

    不能在定位损坏后默认为原文偏移，或只保留字典中最后一个同号块。
    """
    source = chunk_input(transform(_parse("txt", _TXT)))
    for bad in (
        replace(source, blocks=source.blocks[::-1]),
        replace(source, blocks=(source.blocks[0], *source.blocks)),
        replace(source, offsets={(2, None): (2,)}),
    ):
        with pytest.raises(DomainError) as error:
            build_chunks(bad)
        assert error.value.code == ErrorCode.DOC_CORRUPT
