"""按原始位置构造完整的字段变更、质量信号和出处映射。

首次计算与读取时的可逆复验使用同一套规则，禁止从已存日志反推应执行的规则。
"""

from collections.abc import Callable
from dataclasses import dataclass

from industrial_ai.contracts.document import Block, DocumentIR, TableCell
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.cleaning.normalize import normalize
from industrial_ai.knowledge.cleaning.records import (
    MAX_ISSUES,
    QualityIssue,
    SourceMapping,
    TransformationLog,
    digest,
)
from industrial_ai.knowledge.cleaning.structure import analyze

type Checkpoint = Callable[[], None]


@dataclass(frozen=True, slots=True, repr=False)
class Projection:
    """单次计算的可比对结果。

    按原件顺序记录，同一输入不得产生不同的字段、规则、引用或异常。
    """

    blocks: tuple[Block, ...]
    changes: tuple[TransformationLog, ...]
    mappings: tuple[SourceMapping, ...]
    issues: tuple[QualityIssue, ...]


def _mappings(
    blocks: tuple[Block, ...],
    duplicates: dict[int, int],
    margins: dict[int, int],
    check: Checkpoint,
) -> tuple[SourceMapping, ...]:
    """合并重复来源与页边引用，同位置页边优先指向首次同边出现的块。

    保持其他重复正文和表格可见。按块缓存摘要，重复引用不重复序列化大块。
    """
    hashes: dict[int, str] = {}
    records: list[SourceMapping] = []
    for order, first in sorted((duplicates | margins).items()):
        if len(records) % 128 == 0:
            check()
        for i in (first, order):
            if i not in hashes:
                hashes[i] = digest(blocks[i - 1].model_dump_json())
        records.append(
            SourceMapping(
                rule="REPEATED_MARGIN" if order in margins else "DUPLICATE",
                order=order,
                target=first,
                old_locator=blocks[order - 1].locator,
                new_locator=blocks[first - 1].locator,
                before_hash=hashes[order],
                after_hash=hashes[first],
            )
        )
    return tuple(records)


def derive(doc: DocumentIR, check: Checkpoint) -> Projection:
    """逐块清洗正文并累计规则、来源和待核对字段。

    字段按原始顺序处理，表格跨度不展开，单元格和跨页表头位置不重编号。
    """
    changes: list[TransformationLog] = []
    issues = [
        QualityIssue(source="parser", code=w.code, locator=w.locator, order=None)
        for w in doc.warnings
    ]

    def warn(code: str, order: int, locator: str) -> None:
        """完整保留各位置异常，超出上限时停止整个修订。

        不在警告里拷贝字段原文，防止质量接口泄露正文。
        """
        if len(issues) >= MAX_ISSUES:
            raise DomainError(ErrorCode.DOC_LIMIT, "清洗警告超限")
        issues.append(QualityIssue(source="cleaner", code=code, order=order, locator=locator))

    def process(block: Block, index: int | None, field: Block | TableCell) -> str:
        """把变化与规范化提示绑定到具体块和字段。

        代码与公式缓存原封保留。空白或控制字符引起的无内容结果不能替代非空字段。
        """
        # 共享公式只在主格有表达式，其他格可能只有缓存。两者都必须按字面保留。
        literal = block.kind == "code" or (
            isinstance(field, TableCell) and (field.formula is not None or field.cached is not None)
        )
        normalized = normalize(field.text, literal=literal)
        for code in normalized.warnings:
            warn(code, block.order, field.locator)
        if field.text.strip() and not normalized.text.strip():
            warn("EMPTY_AFTER_CLEANING", block.order, field.locator)
            return field.text
        if normalized.rules or normalized.hints:
            annotations = tuple(dict.fromkeys(kind + "_HINT" for kind, _ in normalized.hints))
            changes.append(
                TransformationLog(
                    order=block.order,
                    cell=index,
                    old_locator=field.locator,
                    new_locator=field.locator,
                    before_hash=digest(field.text),
                    after_hash=digest(normalized.text),
                    original=field.text if normalized.text != field.text else None,
                    rules=normalized.rules + annotations,
                    hints=normalized.hints,
                )
            )
        return normalized.text

    blocks = []
    for block in doc.blocks:
        if block.order % 64 == 1:
            check()
        text = process(block, None, block)
        cells = []
        for i, cell in enumerate(block.cells, 1):
            if i % 128 == 0:
                check()
            value = process(block, i, cell)
            cells.append(cell if value == cell.text else cell.model_copy(update={"text": value}))
        blocks.append(block.model_copy(update={"text": text, "cells": tuple(cells)}))
    check()
    # 先清理排版，再按实际交付的字段比较同一行标识下的值。否则键末尾
    # 的空格会掩盖矛盾，值末尾的空格会制造矛盾。比较时仍保留数值字面精度。
    cleaned = tuple(blocks)
    structure = analyze(doc.model_copy(update={"blocks": cleaned}), check)
    for code, order, locator in structure.warnings:
        warn(code, order, locator)
    return Projection(
        cleaned,
        tuple(changes),
        _mappings(cleaned, structure.duplicates, structure.margins, check),
        tuple(issues),
    )
