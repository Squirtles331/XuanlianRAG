"""按提纲拆分异步编写输入。

只传递受控引用及固定版本。任务运行、模型选择和用量记录留给 M09 和 M03。
"""

from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.material import MaterialIR, Reference, Value


class ChapterJob(Value):
    """只为仍可编辑的章节准备一次输入计划。

    保存任务时使用本对象的 digest 作为同一版本同一章节的去重依据。
    """

    material_id: UUID
    chapter_key: str
    base_revision: int
    chapter_digest: str
    snapshot: Reference
    template: Reference
    document: Reference
    evidence: tuple[Reference, ...]
    pending: tuple[str, ...]


def generation_jobs(doc: MaterialIR, ref: Reference) -> tuple[ChapterJob, ...]:
    """分配给受信编排端的最小输入，后续读取仍须鉴权。

    完全锁定的章不生成新任务。传递未决字段清单，防止后台补写为确定值。
    """
    # 对象复制更新不会触发字段复验。即使调用方重算摘要，也不能跳过
    # 待补项、量值和章节证据的完整性校验。
    doc = MaterialIR.model_validate(doc)
    ref = Reference.model_validate(ref)
    if doc.digest() != ref.digest_hex:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "编写任务与材料版本不符")
    lookup = {f.key: f for f in doc.facts}
    return tuple(
        ChapterJob(
            material_id=doc.material_id,
            chapter_key=section.key,
            base_revision=doc.revision,
            chapter_digest=chapter.digest(),
            snapshot=doc.outline.snapshot,
            template=doc.outline.template,
            document=ref,
            evidence=tuple(dict.fromkeys(r for k in section.required for r in lookup[k].evidence)),
            pending=tuple(k for k in section.required if lookup[k].value is None),
        )
        for section, chapter in zip(doc.outline.sections, doc.chapters, strict=True)
        if not all(p.locked for p in chapter.paragraphs)
    )
