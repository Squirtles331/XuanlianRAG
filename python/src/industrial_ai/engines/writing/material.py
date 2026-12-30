"""材料提纲、章节计划和受控生成结果。

编写计划由可信任务端根据模板、快照和证据生成。排版与模型结果只影响草稿，
确认过的数字必须来自本段绑定的事实，缺失项目保留明确占位。
"""

import hashlib
import json
from collections.abc import Callable
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.context.quantities import require_quantities
from industrial_ai.runtime.agent_runtime.schema import check_text


class Value(BaseModel):
    """限制跨进程传递的材料结构。

    仅从完整字段重建版本摘要，业务文本不出现在校验异常中。
    """

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True, revalidate_instances="always"
    )

    def digest(self) -> str:
        """按稳定的对象键序计算内容摘要。

        PG JSONB 的键顺序变化不能使同一内容失效。
        """
        raw = json.dumps(
            self.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        return hashlib.sha256(raw.encode()).hexdigest()


class Reference(Value):
    """固定不可漂移的来源引用和内容摘要。

    同一对象换版后需重新规划。
    """

    ref: UUID
    digest_hex: str = Field(pattern=r"^[a-f0-9]{64}$")


class Fact(Value):
    """从已确认快照读取的一条受权事实。

    缺失值不带断言或推定为零。证据字面必须由读取端从权威版本核对。
    """

    key: str = Field(min_length=1, max_length=128)
    value: str | None = Field(default=None, min_length=1, max_length=2048, repr=False)
    evidence: tuple[Reference, ...] = Field(default=(), max_length=32)

    @model_validator(mode="after")
    def sourced(self) -> Self:
        """已知事实必须有可复核证据。

        空白不是合法事实值，未知值只能以空值声明。
        """
        if self.value is not None and (not self.evidence or not check_text(self.value).strip()):
            raise ValueError("事实缺少证据或有效内容")
        if len({source.ref for source in self.evidence}) != len(self.evidence):
            raise ValueError("同一事实不能重复登记证据")
        return self


class Section(Value):
    """模板批准的章节顺序和必需事实键。

    键独立于显示顺序，编辑时据此定位。
    """

    key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
    title: str = Field(min_length=1, max_length=256)
    required: tuple[str, ...] = Field(max_length=128)


class Outline(Value):
    """在固定授权版本下生成可分派给 M09 的章节计划。

    事实键的字典由批准模板确定，禁止在未知版本之间尝试模糊匹配。
    """

    template: Reference
    snapshot: Reference
    sections: tuple[Section, ...] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def unique(self) -> Self:
        """禁止模板同一章重复或声明重叠事实。

        同一事实可以在不同章节分别出现。
        """
        if len(set(s.key for s in self.sections)) != len(self.sections):
            raise ValueError("章节重复")
        for section in self.sections:
            if not check_text(section.title).strip() or len(set(section.required)) != len(
                section.required
            ):
                raise ValueError("章节标题或事实要求无效")
        return self


class Paragraph(Value):
    """每段都必须明确来源或未决性质。

    预测不可标记为已确认事实，待补项不向正式审核冒充正文。
    """

    kind: Literal["fact", "forecast", "pending", "prose"]
    text: str = Field(min_length=1, max_length=8192, repr=False)
    facts: tuple[str, ...] = Field(default=(), max_length=64)
    locked: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def coherent(self) -> Self:
        """拒绝空段和重复键，避免丢失段落来源。

        具体数字在与快照绑定时再检查。
        """
        if not check_text(self.text).strip() or (self.kind == "fact" and not self.facts):
            raise ValueError("段落缺少内容或事实绑定")
        if len(set(self.facts)) != len(self.facts):
            raise ValueError("事实绑定重复")
        return self


class ChapterRevision(Value):
    """章节内容按版本不可变，单章可以独立恢复。

    自动生成必须记录固定的模型、指令和运行来源。
    """

    key: str
    revision: int = Field(gt=0, strict=True)
    paragraphs: tuple[Paragraph, ...] = Field(min_length=1, max_length=512, repr=False)
    editor: UUID
    run_id: UUID | None = None
    model: Reference | None = None
    prompt: Reference | None = None

    @model_validator(mode="after")
    def provenance(self) -> Self:
        """模型来源必须成套提供。

        人工编辑通过操作人和修订号单独追踪。
        """
        if sum(x is not None for x in (self.model, self.prompt, self.run_id)) not in (0, 3):
            raise ValueError("生成来源不完整")
        return self


class MaterialIR(Value):
    """可独立核对的材料版本，保留章节次序和证据引用。

    仅为编写结果，缺少独立审核与签核不得成为正式成果。
    """

    material_id: UUID
    revision: int = Field(gt=0, strict=True)
    outline: Outline
    facts: tuple[Fact, ...] = Field(max_length=1024, repr=False)
    chapters: tuple[ChapterRevision, ...] = Field(repr=False)

    @model_validator(mode="after")
    def linked(self) -> Self:
        """按章节声明限制数字来源，不允许在别章借用未声明的事实。

        数值校验不代表语义支持。未知事实必须保留待补项，重新获取快照才可消除。
        """
        known = {item.key: item for item in self.facts}
        # 章节之间可以共享证据，但同一份材料不能把两个原版摘要都交给
        # 后台按同一个对象编号读取，否则后续核验无法区分实际使用的版本。
        sources: dict[UUID, str] = {}
        for fact in self.facts:
            for source in fact.evidence:
                if sources.setdefault(source.ref, source.digest_hex) != source.digest_hex:
                    raise ValueError("材料证据版本冲突")
        if len(known) != len(self.facts) or set(known) != {
            k for s in self.outline.sections for k in s.required
        }:
            raise ValueError("事实清单与提纲不一致")
        if len(self.outline.sections) != len(self.chapters):
            raise ValueError("章节不完整")
        for plan, chapter in zip(self.outline.sections, self.chapters, strict=True):
            if plan.key != chapter.key:
                raise ValueError("章节顺序或编号不一致")
            covered: set[str] = set()
            for p in chapter.paragraphs:
                if not set(p.facts) <= set(plan.required):
                    raise ValueError("跨章使用未声明事实")
                if p.kind == "pending":
                    if (
                        len(p.facts) != 1
                        or known[p.facts[0]].value is not None
                        or p.text != "待补充"
                    ):
                        raise ValueError("待补项内容不符")
                    covered.update(p.facts)
                    continue
                values = tuple(known[k].value for k in p.facts)
                if any(v is None for v in values):
                    raise ValueError("未知事实不能作为确定性依据")
                if p.kind == "fact":
                    covered.update(p.facts)
                # 无引文的普通段落也不能自行填入具体量值。预测需显式标注，
                # 其假设中的数字仍要有可核实的输入，避免生成自造指标。
                require_quantities(p.text, tuple(v for v in values if v is not None) or ("无数值",))
            if covered != set(plan.required):
                raise ValueError("必需事实未覆盖")
        return self


class ChapterChange(Value):
    """一章在两个固定修订中的完整内容。

    保留段落锁、事实键与生成来源，避免只比较纯文本时漏掉权限相关变化。
    """

    before: ChapterRevision = Field(repr=False)
    after: ChapterRevision = Field(repr=False)


class RevisionComparison(Value):
    """材料修订间发生变化的章节。

    使用原始提纲顺序，未改动的章不会重复传回。
    """

    material_id: UUID
    base_revision: int
    target_revision: int
    changes: tuple[ChapterChange, ...]


def compare_revisions(base: MaterialIR, target: MaterialIR) -> RevisionComparison:
    """对同一材料、模板与快照进行逐章比较。

    读取与来源权限由存储端复核。换模板、事实口径或跨材料不能按章节对齐。
    """
    base = MaterialIR.model_validate(base)
    target = MaterialIR.model_validate(target)
    if (
        base.material_id != target.material_id
        or base.revision >= target.revision
        or base.outline != target.outline
        or base.facts != target.facts
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "材料版本或事实口径不适合比较")
    return RevisionComparison(
        material_id=base.material_id,
        base_revision=base.revision,
        target_revision=target.revision,
        changes=tuple(
            ChapterChange(before=left, after=right)
            for left, right in zip(base.chapters, target.chapters, strict=True)
            if left != right
        ),
    )


def outline_draft(
    material_id: UUID, editor: UUID, outline: Outline, resolve: Callable[[str], Fact | None]
) -> MaterialIR:
    """将固定快照投影成草稿，各事实只读取一次。

    读取失败直接中断。只有明确查无字段时才写待补，不能将权限失败改为空结果。
    """
    items: dict[str, Fact] = {}
    chapters = []
    for section in outline.sections:
        paragraphs = []
        for key in section.required:
            if key not in items:
                fact = resolve(key)
                if fact is not None and fact.key != key:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "事实字典键不一致")
                items[key] = fact or Fact(key=key)
            value = items[key].value
            paragraphs.append(
                Paragraph(kind="fact" if value else "pending", text=value or "待补充", facts=(key,))
            )
        chapters.append(
            ChapterRevision(
                key=section.key,
                revision=1,
                editor=editor,
                paragraphs=tuple(paragraphs) or (Paragraph(kind="prose", text="待编写"),),
            )
        )
    return MaterialIR(
        material_id=material_id,
        revision=1,
        outline=outline,
        facts=tuple(items.values()),
        chapters=tuple(chapters),
    )
