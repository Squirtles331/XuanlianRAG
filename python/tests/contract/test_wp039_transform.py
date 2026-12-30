"""WP-039 从六种文档的实际解析入口到可逆清洗结果的离线合同。

所有文件内容及身份标识均为虚构样本。验证逐字段转换和异常定位，
不依赖运行中的服务或外部网络，不以合成数据代替真实业务验收。
"""

import hashlib
import json
from uuid import UUID

import pytest
from pydantic import ValidationError
from tests.contract.test_wp038_office import _workbook, sample_docx, sample_xlsx
from tests.contract.test_wp038_pdf import _document, _text, sample_pdf

from industrial_ai.bootstrap.parse_worker import extract
from industrial_ai.contracts.document import DocumentIR
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.scanning import _TYPES
from industrial_ai.knowledge.cleaning.contracts import CleanIR, QualityReport
from industrial_ai.knowledge.cleaning.transform import transform

pytestmark = pytest.mark.contract

_TXT = (
    "第一章 测试\n  设备 A-0007  v1.2.0  \n  -00.550%  \n  2024年2月29日  \n  −0.5 千克  \n"
).encode()
_CSV = (
    '\ufeff编号,含量,日期,备注\r\n"  A\r\n001  "," -1.50% ",2024/01/13,待核实\r\n'
    "零,0.00,2023/02/29,\r\n"
).encode()
_TABLE = "| 设备 | 比率 |\n|---|---|\n| M-008 | -2.50% |\n"
_MD = (
    "# 设备\n\n"
    + _TABLE
    + "\n"
    + _TABLE
    + "\n"
    + _TABLE.replace("-2.50%", "2.50%")
    + "\n"
    + "```txt\n   示例\t-1.0%  \n```\n"
).encode()


def _parse(kind: str, data: bytes) -> DocumentIR:
    """经真实上传预检和解析器获取文档结构，再绑定固定虚构来源。

    不向解析器传递身份，所有输入的原件摘要都由实际字节计算。
    """
    parsed = extract("虚构样本." + kind, _TYPES[kind], data)
    return DocumentIR(
        **parsed.model_dump(),
        tenant_id=UUID(int=1),
        project_id=UUID(int=2),
        space_id=UUID(int=3),
        document_id=UUID(int=4),
        version_id=UUID(int=5),
        source_ref=UUID(int=6),
        parse_id=UUID(int=7),
        source_digest=hashlib.sha256(data).hexdigest(),
        classification="D2_internal",
    )


def test_shared_formula_keeps_both_cached_values_literal() -> None:
    """共享公式的从属格没有公式正文，仍须原样保留缓存。

    不能因为从属格的表达式为空就把该缓存当作可清洗的普通文本。
    """
    data = _workbook(
        "<sheetData><row><c><v>1</v></c>"
        '<c t="str"><f t="shared" si="0" ref="B1:C1">A1</f><v> 01 kg </v></c>'
        '<c t="str"><f t="shared" si="0"/><v> 01 kg </v></c></row></sheetData>'
    )
    doc = _parse("xlsx", data)
    ir = transform(doc)
    primary, dependent = ir.blocks[0].cells[-2:]
    assert dependent.formula is None and primary.formula == "A1"
    assert primary.text == dependent.text == primary.cached == dependent.cached == " 01 kg "
    assert not ir.changes and ir.restore() == doc
    assert any(w.code == "SHARED_FORMULA_REFERENCE" for w in ir.issues)


@pytest.mark.parametrize(
    "records,conflict",
    [
        ("AS-01 ,12\nAS-01,15", True),
        ("AS-01,12 \nAS-01,12", False),
        ("AS-01,12\nAS-01,12.00", True),
        ("AS-01,−12\nAS-01,12", True),
    ],
)
def test_compare_only_cleaned_fields_preserve_numeric_literals(
    records: str, conflict: bool
) -> None:
    """比较完成排版清理的字段，避免尾随空格产生误报或漏报。

    不进行数字精度折叠或去符号操作，冲突双方必须有独立定位。
    """
    doc = _parse("csv", ("编号,值\n" + records).encode())
    ir = transform(doc)
    locations = [i.locator for i in ir.issues if i.code == "VALUE_CONFLICT_CANDIDATE"]
    expected = [doc.blocks[0].cells[i].locator for i in (3, 5)] if conflict else []
    assert locations == expected
    assert ir.restore() == doc


def _page(body: str) -> bytes:
    """构造具有相同页眉、页脚和重复中段的 PDF 页面。

    中段原值含有符号和数字，不能和重复页边一起隐藏。
    """
    return (
        _text(40, 770, "工厂报告")
        + _text(40, 670, body)
        + _text(40, 430, "原值-0.30%")
        + _text(40, 24, "内部资料")
    )


def _hash(value: str) -> str:
    """在测试中独立计算字段的预期摘要。

    禁止使用生产规则返回值作为预期结果。
    """
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@pytest.mark.parametrize(
    "case",
    [
        "wrong_rule",
        "wrong_hint",
        "changed_value_rehashed",
        "dropped_annotation",
        "invented_annotation",
        "dropped_issue",
        "forged_issue",
        "dropped_mapping",
        "forged_mapping",
        "body_as_margin",
    ],
)
def test_reject_inconsistent_derived_data(case: str) -> None:
    """M13-EDGE 除校验日志哈希外，派生信息也必须能溯源到原始事实。

    即使同步更新了派生值摘要或使用真实位置，也不能变造数值、隐藏正文、
    删除复核提示或将两个不一致的表格强行标成重复。
    """
    if case in ("dropped_mapping", "forged_mapping"):
        record = transform(_parse("md", _MD))
    elif case == "body_as_margin":
        record = transform(_parse("pdf", _document(_page("甲"), _page("乙"))))
    else:
        record = transform(_parse("csv", _CSV))
    data = json.loads(record.model_dump_json())
    if case == "wrong_rule":
        data["changes"][0]["rules"] = ["STRIP_BOM"]
    elif case == "wrong_hint":
        data["changes"][2]["hints"] = [["DATE", "2024-01-14"]]
    elif case == "changed_value_rehashed":
        data["blocks"][0]["cells"][5]["text"] = "1.50%"
        data["changes"][1]["after_hash"] = _hash("1.50%")
    elif case == "dropped_annotation":
        data["changes"].pop(2)
    elif case == "invented_annotation":
        data["changes"][0]["hints"] = [["UNIT", "kg"]]
        data["changes"][0]["rules"].append("UNIT_HINT")
    elif case == "dropped_issue":
        data["issues"] = [item for item in data["issues"] if item["code"] != "INVALID_DATE"]
    elif case == "forged_issue":
        data["issues"][-1]["locator"] = "csv:1:r99:c1"
    elif case == "dropped_mapping":
        data["mappings"].clear()
    elif case == "forged_mapping":
        other = record.blocks[3]
        data["mappings"][0].update(
            order=other.order, old_locator=other.locator, before_hash=_hash(other.model_dump_json())
        )
    else:
        original = next(item for item in data["mappings"] if item["rule"] == "DUPLICATE")
        original["rule"] = "REPEATED_MARGIN"
    with pytest.raises(ValidationError):
        CleanIR.model_validate(data)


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
def test_tc039_parse_clean_restore_by_format(kind: str, data: bytes) -> None:
    """TC-039-POS 六格式解析、清洗、序列化及还原均保持原件和物理位置。

    对同一解析版本重复执行，逐字节核对结果并独立重算变动前后摘要。
    """
    source = _parse(kind, data)
    raw = source.model_dump_json()
    result = transform(source)
    replay = transform(DocumentIR.model_validate_json(raw))
    encoded = result.model_dump_json()
    assert encoded == replay.model_dump_json()
    assert CleanIR.model_validate_json(encoded).restore().model_dump_json() == raw
    assert source.model_dump_json() == raw
    assert result.parse_id == source.parse_id and result.parse_digest == _hash(raw)
    assert result.source_digest == hashlib.sha256(data).hexdigest()
    assert result.rule_version == "m13.1" and result.schema_version == 1
    assert result.format == kind and result.pages == source.pages
    assert result.classification == "D2_internal"
    assert [(x.code, x.locator) for x in result.issues if x.source == "parser"] == [
        (w.code, w.locator) for w in source.warnings
    ]
    for before, after in zip(source.blocks, result.blocks, strict=True):
        assert before.model_dump(exclude={"text", "cells"}) == after.model_dump(
            exclude={"text", "cells"}
        )
        for old, new in zip(before.cells, after.cells, strict=True):
            assert old.model_dump(exclude={"text"}) == new.model_dump(exclude={"text"})
    for change in result.changes:
        first = source.blocks[change.order - 1]
        last = result.blocks[change.order - 1]
        old_value = first if change.cell is None else first.cells[change.cell - 1]
        new_value = last if change.cell is None else last.cells[change.cell - 1]
        assert change.old_locator == old_value.locator == change.new_locator == new_value.locator
        assert change.before_hash == _hash(old_value.text)
        assert change.after_hash == _hash(new_value.text)
        assert change.rule_version == result.rule_version
        if new_value.text == old_value.text:
            assert change.original is None and change.hints
        else:
            assert change.original == old_value.text and "TRIM_EDGES" in change.rules
    if kind == "pdf":
        table, continuation = result.blocks[-2:]
        assert (table.page, continuation.page) == (1, 2)
        assert table.cells[-1].text == "-12.50" and continuation.cells[-1].text == "0.00"
        assert continuation.cells[-1].header_ref == table.cells[1].locator
    elif kind == "docx":
        assert result.blocks[3].headings == ("生产统计", "一车间")
        assert result.blocks[3].cells[1].col_span == result.blocks[3].cells[2].row_span == 2
        assert result.blocks[-1].cells[-1].text == "0003"
    elif kind == "xlsx":
        assert [b.sheet for b in result.blocks] == ["产量", "备注"]
        cells = result.blocks[0].cells
        assert cells[1].col_span == 2 and cells[-3].text == "-0.50"
        assert (cells[-2].formula, cells[-2].cached) == ("SUM(B3:C3)", "119.50")
        assert cells[-1].formula == "B3*2" and cells[-1].cached is None and cells[-1].text == ""
        assert any(
            i.locator == cells[-1].locator and i.code == "FORMULA_CACHE_MISSING"
            for i in result.issues
        )
    elif kind == "csv":
        cells = result.blocks[0].cells
        assert (cells[4].text, cells[4].line, cells[4].end_line) == ("A\n001", 2, 3)
        assert (cells[5].text, cells[6].text) == ("-1.50%", "2024/01/13")
        assert tuple(c.text for c in cells[-3:]) == ("0.00", "2023/02/29", "")
        assert result.changes[0].rules == ("NORMALIZE_NEWLINES", "TRIM_EDGES")
    elif kind == "txt":
        assert [b.text for b in result.body] == [
            "第一章 测试",
            "设备 A-0007  v1.2.0",
            "-00.550%",
            "2024年2月29日",
            "−0.5 千克",
        ]
        assert [x.hints for x in result.changes] == [
            (),
            (("UNIT", "%"),),
            (("DATE", "2024-02-29"),),
            (("UNIT", "kg"),),
        ]
    elif kind == "md":
        assert [b.cells[-1].text for b in result.body if b.kind == "table"] == [
            "-2.50%",
            "-2.50%",
            "2.50%",
        ]
        assert result.blocks[-1].text == source.blocks[-1].text and result.blocks[-1].kind == "code"
        assert all(x.order != result.blocks[-1].order for x in result.changes)


def test_revision_changes_follow_identity_even_for_identical_content() -> None:
    """M13-FUNC 版本和安全域均参与修订标识的计算。

    两个虚构租户即使有完全相同的上传字节，也不能得到同一个清洗修订。
    """
    source = _parse("txt", _TXT)
    first = transform(source)
    for key in ("tenant_id", "document_id", "version_id", "parse_id", "project_id", "source_ref"):
        updated = source.model_copy(update={key: UUID(int=100)})
        second = transform(updated)
        assert second.source_digest == first.source_digest
        assert second.clean_id != first.clean_id and second.parse_digest != first.parse_digest
        assert second.restore() == updated


def test_repeated_pdf_edges_and_table_locations() -> None:
    """M13-FUNC 每一个重复位置均能追溯至首次原始位置。

    只在正文视图隐藏后续页眉页脚。正文、不同符号的表格和重复表格均保留。
    """
    source = _parse("pdf", _document(_page("产线甲"), _page("产线乙"), _page("产线丙")))
    clean = transform(source)
    assert clean.restore() == source and clean.blocks == source.blocks
    assert [(x.order, x.target, x.rule) for x in clean.mappings] == [
        (5, 1, "REPEATED_MARGIN"),
        (7, 3, "DUPLICATE"),
        (8, 4, "REPEATED_MARGIN"),
        (9, 1, "REPEATED_MARGIN"),
        (11, 3, "DUPLICATE"),
        (12, 4, "REPEATED_MARGIN"),
    ]
    assert [b.order for b in clean.body] == [1, 2, 3, 4, 6, 7, 10, 11]
    assert sum(b.text == "原值-0.30%" for b in clean.body) == 3
    report = QualityReport.build(clean, None)
    assert report.blocks == 12 and report.hidden_margins == 4 and report.duplicate_blocks == 6
    assert {i.locator for i in clean.issues if i.code == "SENSITIVE_MARKER"} == {
        "pdf/p1/b4",
        "pdf/p2/b4",
        "pdf/p3/b4",
    }
    tables = transform(_parse("md", _MD))
    assert [(m.rule, m.order, m.target) for m in tables.mappings] == [("DUPLICATE", 3, 2)]
    assert tables.body == tables.blocks
    for record in (clean, tables):
        for mapping in record.mappings:
            old = record.blocks[mapping.order - 1]
            target = record.blocks[mapping.target - 1]
            assert mapping.old_locator == old.locator and mapping.new_locator == target.locator
            assert mapping.before_hash == _hash(old.model_dump_json())
            assert mapping.after_hash == _hash(target.model_dump_json())


def test_quality_report_is_auditable_and_has_no_raw_text() -> None:
    """M13-FUNC 逐页保留异常和样本定位，人工动作不覆盖原始警告。

    变化计数、提示计数和日志总量分别计算，公开摘要不得回显业务原值及哈希。
    """
    result = transform(_parse("csv", _CSV))
    first = QualityReport.build(result, None, offset=0, limit=2)
    last = QualityReport.build(result, None, offset=2, limit=2)
    assert first.issue_count == last.issue_count == 4
    assert first.issues + last.issues == result.issues
    assert first.next_offset == 2 and last.next_offset is None
    assert first.status == "needs_review"
    assert (first.changed_fields, first.annotated_fields, first.log_count) == (2, 2, 3)
    assert first.blocks == 1 and first.cells == 12
    assert {i.code for i in result.issues} == {
        "CSV_HEADER_ASSUMED",
        "LOW_QUALITY_VALUE",
        "MISSING_VALUE",
        "INVALID_DATE",
    }
    assert [(s.index, s.order, s.cell, s.locator) for s in first.samples] == [
        (1, 1, 5, "csv:1:r2:c1"),
        (2, 1, 6, "csv:1:r2:c2"),
        (3, 1, 7, "csv:1:r2:c3"),
    ]
    assert all(s.rules == result.changes[s.index - 1].rules for s in first.samples)
    for secret in (
        "待核实",
        "-1.50%",
        "2024/01/13",
        "2024-01-13",
        result.parse_digest,
        result.source_digest,
        result.changes[0].before_hash,
    ):
        assert secret not in first.model_dump_json()
    assert QualityReport.build(result, "acknowledge").status == "acknowledged"
    correction = QualityReport.build(result, "request_correction")
    assert correction.status == "correction_required" and correction.issues == result.issues
    unchanged = QualityReport.build(transform(_parse("txt", "空白值待人工复核".encode())), None)
    assert unchanged.status == "clean" and unchanged.log_count == 0 and unchanged.samples == ()
    many = QualityReport.build(transform(_parse("txt", _TXT)), None)
    assert [s.index for s in many.samples] == [1, 2, 4]


@pytest.mark.parametrize(
    "case",
    ["source", "clean", "logged", "position", "duplicate", "missing", "cell", "origin", "schema"],
)
def test_reject_broken_log_and_cross_version_data(case: str) -> None:
    """TC-039-NEG 拒绝错版、日志重复或缺项、定位越界及未知字段。

    引用完整性和摘要验证在反序列化阶段即生效。
    """
    data = json.loads(transform(_parse("csv", _CSV)).model_dump_json())
    first = data["changes"][0]
    if case == "source":
        data["version_id"] = str(UUID(int=100))
    elif case == "clean":
        data["blocks"][0]["cells"][4]["text"] = "1"
    elif case == "logged":
        first["original"] = "2"
    elif case == "position":
        first["old_locator"] = "csv:1:r2:c2"
    elif case == "duplicate":
        data["changes"].append(first)
    elif case == "missing":
        data["changes"].pop(0)
    elif case == "cell":
        first["cell"] = 100
    elif case == "origin":
        data["parse_digest"] = "0" * 64
    else:
        data["approved"] = True
    with pytest.raises(ValidationError):
        CleanIR.model_validate(data)


def test_defensive_input_validation_and_cancellation() -> None:
    """M13-EDGE 输入副本必须重新校验，处理中取消不能返回半份清洗结果。

    同一个合规输入在原检查点失败后仍可独立复跑。
    """
    doc = _parse("csv", _CSV)
    invalid = doc.model_copy(update={"blocks": ()})
    with pytest.raises(DomainError) as bad:
        transform(invalid)
    assert bad.value.code == ErrorCode.DOC_CORRUPT
    calls = 0
    cancelled = DomainError(ErrorCode.STALE_FENCE, "测试租约已失效")

    def checkpoint() -> None:
        """模拟数据处理中的租约失效。

        首次进入有效，实际处理过程中停止，不改变输入对象。
        """
        nonlocal calls
        calls += 1
        if calls == 3:
            raise cancelled

    with pytest.raises(DomainError) as error:
        transform(doc, checkpoint=checkpoint)
    assert error.value is cancelled and calls == 3
    assert transform(doc).restore() == doc


def test_real_transform_checks_deadline_and_output_size(monkeypatch: pytest.MonkeyPatch) -> None:
    """TC-039-NEG 控制本地时钟和输出上限以触发失败，真实转换逻辑保持原样。

    超时与超限分别暴露固定错误码，禁止在资源不足时悄悄截断。
    """
    doc = _parse("txt", _TXT)
    target = "industrial_ai.knowledge.cleaning.transform."
    clock = iter((100.0, 100.1, 130.0))
    with monkeypatch.context() as patch:
        patch.setattr(target + "monotonic", lambda: next(clock))
        with pytest.raises(DomainError) as timeout:
            transform(doc)
        assert timeout.value.code == ErrorCode.DEADLINE_EXCEEDED
    monkeypatch.setattr(target + "MAX_CLEAN_BYTES", 16)
    with pytest.raises(DomainError) as limited:
        transform(doc)
    assert limited.value.code == ErrorCode.DOC_LIMIT


def test_revalidation_and_issue_limits_are_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """M13-EDGE 对照重演本身超时和待复核列表超限都阻断整个结果。

    控制时钟和预算，确保即使首轮清洗已有产出也不会跳过复验。
    """
    doc = _parse("csv", _CSV)
    target = "industrial_ai.knowledge.cleaning."
    clock = iter((100.0, 130.0))
    with monkeypatch.context() as patch:
        patch.setattr(target + "contracts.monotonic", lambda: next(clock))
        with pytest.raises(DomainError) as timeout:
            transform(doc)
        assert timeout.value.code == ErrorCode.DEADLINE_EXCEEDED
    with monkeypatch.context() as patch:
        patch.setattr(target + "rules.MAX_ISSUES", 2)
        with pytest.raises(DomainError) as limit:
            transform(doc)
        assert limit.value.code == ErrorCode.DOC_LIMIT
    assert len(transform(doc).issues) == 4


def test_bom_only_field_does_not_silently_disappear() -> None:
    """M13-EDGE 原始字段若清理后为空，则保留原值并标记确切位置。

    不使用空字符串或任意占位值替代仍需人工判定的字段。
    """
    source = _parse("txt", "前文\n\ufeff\n后文".encode())
    result = transform(source)
    assert result.blocks == source.blocks
    assert [(i.code, i.order, i.locator) for i in result.issues] == [
        ("EMPTY_AFTER_CLEANING", 2, "line:2")
    ]
    assert result.restore() == source


def test_large_table_with_repeated_values_has_complete_history() -> None:
    """TC-039-POS 大表格多检查点处理后每个原始值仍有独立位置。

    号码不同而百分比相同时仍须逐行可逆，不能按相同字段合并证据。
    """
    rows = 512
    raw = "编号,比例\n" + "".join(f'" AX-{i:04} "," -0.0010% "\n' for i in range(rows))
    source = _parse("csv", raw.encode())
    observed = []
    clean = transform(source, checkpoint=lambda: observed.append(True))
    assert len(observed) > 3
    assert clean.restore() == source
    assert len(clean.changes) == 2 * rows
    for i in range(rows):
        key, amount = clean.blocks[0].cells[2 + 2 * i : 4 + 2 * i]
        assert key.row == amount.row == i + 2
        assert key.text == f"AX-{i:04}" and amount.text == "-0.0010%"
        key_change, value_change = clean.changes[2 * i : 2 * i + 2]
        assert key_change.old_locator == key.locator
        assert value_change.old_locator == amount.locator
        assert value_change.hints == (("UNIT", "%"),)


def test_interrupted_processing_does_not_mutate_input() -> None:
    """TC-039-NEG 执行中资源不足统一转为文档限额拒绝。

    从检查点注入故障，避免为了测试而占用大量主机内存。
    """
    source = _parse("csv", _CSV)
    checkpoints = 0

    def exhausted() -> None:
        """模拟进入实际计算后的内存分配失败。

        不触发系统级资源耗尽。
        """
        nonlocal checkpoints
        checkpoints += 1
        if checkpoints > 1:
            raise MemoryError

    with pytest.raises(DomainError) as failed:
        transform(source, checkpoint=exhausted)
    assert failed.value.code == ErrorCode.DOC_LIMIT
    assert transform(source).restore() == source
