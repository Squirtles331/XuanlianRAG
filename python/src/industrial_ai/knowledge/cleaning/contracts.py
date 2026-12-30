"""清洗修订、可逆转换记录和人工复核协议。

原版与清洗版分别寻址，转换仅发生在文本字段。内部记录受原件权限保护，
对外质量摘要只含计数、定位与固定码，不返回正文、公式、内容摘要或规范化值。
"""

from time import monotonic
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from industrial_ai.contracts.document import (
    Block,
    Digest,
    DocumentIR,
    Index,
    Locator,
    ParsedContent,
)
from industrial_ai.knowledge.cleaning.records import (
    MAX_ISSUES,
    RULE_VERSION,
    Code,
    QualityIssue,
    SourceMapping,
    TransformationLog,
    _Record,
    clean_identifier,
    digest,
)
from industrial_ai.knowledge.cleaning.rules import Projection, derive

__all__ = [
    "MAX_ISSUES",
    "RULE_VERSION",
    "ChangeSample",
    "CleanIR",
    "QualityIssue",
    "QualityReport",
    "ReviewCommand",
    "SourceMapping",
    "TransformationLog",
]

type Decision = Literal["acknowledge", "request_correction"]
type CheckStatus = Literal["clean", "needs_review", "acknowledged", "correction_required"]


class CleanIR(ParsedContent):
    """独立版本的清洗内容与完整转换血缘。

    结构位置、标题路径、公式缓存和所有原始块都保留。下游按 body 读取去除
    重复页边的视图，按 blocks 读取可逆对照。人工处理不修改此记录。
    """

    schema_version: Literal[1] = 1
    rule_version: Literal["m13.1"] = RULE_VERSION
    clean_id: UUID
    parse_id: UUID
    parse_digest: Digest
    parser_version: Literal["m12.1"]
    tenant_id: UUID
    project_id: UUID
    space_id: UUID
    document_id: UUID
    version_id: UUID
    source_ref: UUID
    source_digest: Digest
    classification: Literal["D1_public", "D2_internal", "D3_restricted"]
    changes: tuple[TransformationLog, ...] = Field(max_length=60_000, repr=False)
    mappings: tuple[SourceMapping, ...] = Field(max_length=10_000, repr=False)
    issues: tuple[QualityIssue, ...] = Field(max_length=MAX_ISSUES, repr=False)

    @property
    def body(self) -> tuple[Block, ...]:
        """按原始顺序提供去重复页边后的正文。

        不改变块序号，确保引用能定位到原版。表格和跨页锚点始终保留。
        """
        hidden = {m.order for m in self.mappings if m.rule == "REPEATED_MARGIN"}
        return tuple(b for b in self.blocks if b.order not in hidden)

    def restore(self) -> DocumentIR:
        """由转换日志反向还原解析修订，核对每个字段和整份输入的摘要。

        先按块分组，再一次性重建每个块。大表格的恢复不能反复复制整行或整表。
        """
        grouped: dict[int, list[TransformationLog]] = {}
        seen = set()
        for change in self.changes:
            key = (change.order, change.cell)
            if key in seen or change.order > len(self.blocks):
                raise ValueError("清洗字段定位重复或越界")
            seen.add(key)
            grouped.setdefault(change.order, []).append(change)
        restored = list(self.blocks)
        for order, changes in grouped.items():
            block = self.blocks[order - 1]
            cells = list(block.cells)
            text = block.text
            for change in changes:
                pos = change.cell
                if pos is not None and pos > len(cells):
                    raise ValueError("原单元格不存在")
                field = block if pos is None else cells[pos - 1]
                before = change.original if change.original is not None else field.text
                if (
                    field.locator != change.new_locator
                    or field.locator != change.old_locator
                    or digest(field.text) != change.after_hash
                    or digest(before) != change.before_hash
                    or (before == field.text and not change.hints)
                ):
                    raise ValueError("清洗日志与字段不一致")
                if pos is None:
                    text = before
                else:
                    cells[pos - 1] = cells[pos - 1].model_copy(update={"text": before})
            restored[order - 1] = block.model_copy(update={"text": text, "cells": tuple(cells)})
        source = DocumentIR.model_validate(
            {
                **{key: getattr(self, key) for key in DocumentIR.model_fields},
                "blocks": tuple(restored),
            }
        )
        if digest(source.model_dump_json()) != self.parse_digest:
            raise ValueError("原版解析摘要不匹配")
        return source

    @model_validator(mode="after")
    def lineage(self) -> Self:
        """验证结构归属、可逆变更和重复映射。

        映射只允许单向引用先前的实际块。格式警告必须原样带入复核记录。
        """
        if self.clean_id != clean_identifier(self.parse_id, self.parse_digest):
            raise ValueError("清洗编号与来源不一致")
        # 仅核验日志内自报的前后摘要不能防止错误规则与结果一起写入。
        # 还原后重新计算全部变更、空值信号和来源，防止删除告警或隐藏正文。
        deadline = monotonic() + 15

        def check() -> None:
            """限制历史记录复验的计算时间。

            不能在结构分析超时后继续返回未经验证的清洗结果。
            """
            if monotonic() >= deadline:
                raise TimeoutError("清洗复验超时")

        expected = derive(self.restore(), check)
        if expected != Projection(self.blocks, self.changes, self.mappings, self.issues):
            raise ValueError("字段、转换规则、重复映射或告警与输入不符")
        return self


class ReviewCommand(_Record):
    """只针对一个确定的清洗修订提交异常处置。

    确认已阅或请求更正均不签署事实、替换原件或批准发布。
    """

    version_id: UUID
    clean_id: UUID
    decision: Decision


class ChangeSample(_Record):
    """提供变化字段的脱敏抽查引用。

    只显示规则和定位，实际前后值只能在重新授权后查看。
    """

    index: Index
    order: Index
    cell: Index | None
    locator: Locator
    rules: tuple[Code, ...]


class FieldComparison(_Record):
    """经复核权限检查后按序号查看单个变更。

    只显示选中的原字段和清洗字段，禁止把正文带入普通质量报告或审计日志。
    """

    clean_id: UUID
    index: Index
    order: Index
    cell: Index | None
    locator: Locator
    rules: tuple[Code, ...]
    before: str = Field(repr=False)
    after: str = Field(repr=False)
    hints: tuple[tuple[str, str], ...] = Field(repr=False)


class QualityReport(_Record):
    """清洗质量的可分页快照。

    异常保留最初定位，处置结果不能改变警告数或清除其他警告。
    """

    document_id: UUID
    version_id: UUID
    parse_id: UUID
    clean_id: UUID
    rule_version: str
    status: CheckStatus
    blocks: int
    cells: int
    changed_fields: int
    annotated_fields: int
    duplicate_blocks: int
    hidden_margins: int
    issue_count: int
    issues: tuple[QualityIssue, ...]
    next_offset: int | None
    samples: tuple[ChangeSample, ...]
    log_count: int

    @classmethod
    def build(
        cls, ir: CleanIR, decision: Decision | None, offset: int = 0, limit: int = 20
    ) -> Self:
        """汇总清洗前后的计数并提供确定性首中尾抽查。

        只分页显示异常，指标覆盖整份修订。没有人工事件时不推断处置结果。
        """
        status: CheckStatus = "needs_review" if ir.issues else "clean"
        if decision == "acknowledge":
            status = "acknowledged"
        elif decision == "request_correction":
            status = "correction_required"
        n = len(ir.changes)
        samples = []
        for index in sorted({1, (n + 1) // 2, n}) if n else []:
            change = ir.changes[index - 1]
            samples.append(
                ChangeSample(
                    index=index,
                    order=change.order,
                    cell=change.cell,
                    locator=change.old_locator,
                    rules=change.rules,
                )
            )
        return cls(
            document_id=ir.document_id,
            version_id=ir.version_id,
            parse_id=ir.parse_id,
            clean_id=ir.clean_id,
            rule_version=ir.rule_version,
            status=status,
            blocks=len(ir.blocks),
            cells=sum(len(b.cells) for b in ir.blocks),
            changed_fields=sum(c.original is not None for c in ir.changes),
            annotated_fields=sum(bool(c.hints) for c in ir.changes),
            duplicate_blocks=len(ir.mappings),
            hidden_margins=len(ir.blocks) - len(ir.body),
            issue_count=len(ir.issues),
            issues=ir.issues[offset : offset + limit],
            next_offset=offset + limit if offset + limit < len(ir.issues) else None,
            samples=tuple(samples),
            log_count=n,
        )
