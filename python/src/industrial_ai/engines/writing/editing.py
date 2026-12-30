"""章节差异预览和带版本条件的候选应用。

用户确认绑定基础材料、单章摘要和修改后对象摘要。预览期间不持锁，
最终指针更新与新增章节记录仍由同一 PG 事务保护。
"""

from difflib import unified_diff
from uuid import UUID

from pydantic import Field
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.material import ChapterRevision, MaterialIR, Reference, Value
from industrial_ai.engines.writing.store import MaterialStore
from industrial_ai.platform.security.contracts import Action


class CandidatePatch(Value):
    """针对单一章节的修改，禁止跨版本自动套用。

    自动重生成由运行记录绑定模型和指令，人工解锁需独立提交。
    """

    base_revision: int = Field(gt=0, strict=True)
    base_chapter_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    replacement: ChapterRevision
    unlock: bool = Field(default=False, strict=True)


class Preview(Value):
    """供调用者确认的敏感预览，不能写入运行日志。

    包含底稿摘要和候选摘要，防止修改预览后替换内容。
    """

    base: str
    result: MaterialIR = Field(repr=False)
    patch_hash: str
    diff: str = Field(repr=False)

    def bind(self, base: Reference, candidate: Reference) -> "BoundPreview":
        """将内容差异与本次允许提交的两个不可变对象绑定。

        离线差异本身不含存储身份，不能直接用作首次提交的确认摘要。
        """
        if (
            base.ref == candidate.ref
            or base.digest_hex != self.base
            or candidate.digest_hex != self.result.digest()
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "预览对象与正文不一致")
        return BoundPreview(
            base=self.base,
            result=self.result,
            patch_hash=self.patch_hash,
            diff=self.diff,
            base_ref=base.ref,
            candidate_ref=candidate.ref,
        )


class BoundPreview(Preview):
    """用于人工确认的固定对象预览。

    即使正文完全相同，切换任一对象号也必须重新确认。
    """

    base_ref: UUID
    candidate_ref: UUID


def preview(prior: MaterialIR, patch: CandidatePatch, actor: UUID) -> Preview:
    """按旧章和材料版本判断变更，锁段不能被模型覆盖或移位。

    单独的人工解锁命令只允许去掉已有的锁，不能同时改正文。
    所有新段落仍需经过原材料的事实、单位和必需字段检查。
    """
    # 不能让候选在替换旧章时顺便掩盖底稿损坏。先验证原版，再分别
    # 比对章节条件与候选结构，确保展示的差异来自真实基线。
    try:
        prior = MaterialIR.model_validate(prior)
    except ValueError:
        raise DomainError(ErrorCode.RECOVERY_REQUIRED, "材料底稿不完整") from None
    patch = CandidatePatch.model_validate(patch)
    new = patch.replacement
    old = next((c for c in prior.chapters if c.key == new.key), None)
    if (
        old is None
        or prior.revision != patch.base_revision
        or old.digest() != patch.base_chapter_hash
        or new.revision != old.revision + 1
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "章节版本已经变化")
    if actor != new.editor:
        raise DomainError(ErrorCode.ACL_DENIED, "修改人不匹配")
    if patch.unlock:
        if (
            new.run_id
            or len(old.paragraphs) != len(new.paragraphs)
            or not any(p.locked for p in old.paragraphs)
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "不能自动解锁")
        if any(
            # 只移除本次选中的人工锁，不强制解开其他段落，也不允许附带上锁。
            a != b and (not a.locked or a.model_copy(update={"locked": False}) != b)
            for a, b in zip(old.paragraphs, new.paragraphs, strict=True)
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "解锁不能同时修改正文")
    else:
        for i, part in enumerate(old.paragraphs):
            if part.locked and (i >= len(new.paragraphs) or new.paragraphs[i] != part):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "章节含锁定段落")
        if new.run_id and any(
            p.locked and (i >= len(old.paragraphs) or p != old.paragraphs[i])
            for i, p in enumerate(new.paragraphs)
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "模型不能添加人工锁")
    if new.paragraphs == old.paragraphs:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "候选未改变章节")
    updated = prior.model_copy(
        update={
            "revision": prior.revision + 1,
            "chapters": tuple(new if c.key == new.key else c for c in prior.chapters),
        }
    )
    doc = MaterialIR.model_validate(updated)
    # 显示种类、锁和事实键，避免正文相同但隐藏了证据替换或锁变更。
    changes = unified_diff(
        [p.model_dump_json() for p in old.paragraphs],
        [p.model_dump_json() for p in new.paragraphs],
        fromfile="base",
        tofile="candidate",
        lineterm="",
    )
    return Preview(
        base=prior.digest(), result=doc, patch_hash=patch.digest(), diff="\n".join(changes)
    )


class MaterialEditor(MaterialStore):
    """基于已授权对象库的人工保存和后台再生成候选应用。

    调用端必须先保存不可变候选，外部模型没有直接写材料的权限。
    """

    def prepare(
        self, material_id: UUID, base: Reference, candidate: Reference, patch: CandidatePatch
    ) -> BoundPreview:
        """对受控候选生成只读差异，不保存章节或代替人工确认。

        底稿和候选都按当前身份读取，回读期间发生编辑或撤权时中止。
        后续应用仍需独立核对预览摘要及版本条件。
        """
        current = self.current(material_id)
        if current.digest() != base.digest_hex:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "预览底稿已经变化")
        with self.engine.begin() as conn:
            self._permissions(conn, current, base, Action.WRITE)
            self.access.authorize(conn, candidate.ref, Action.READ, candidate.digest_hex)
        view = preview(current, patch, self.actor).bind(base, candidate)
        if self._load(candidate) != view.result:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "候选内容与预览不一致")
        with self.engine.begin() as conn:
            # 精确绑定登记中的原始对象，禁止同摘要副本替换受控底稿。
            row = conn.execute(
                text("""
                SELECT r.content_ref,r.content_hash FROM material m
                JOIN material_revision r ON m.id=r.material_id AND m.revision=r.revision
                WHERE m.id=:m AND m.tenant_id=:t AND m.project_id=:p AND m.revision=:v
                FOR SHARE
            """),
                {**self._params, "m": material_id, "v": current.revision},
            ).first()
            if row is None or tuple(row) != (base.ref, base.digest_hex):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "预览底稿登记已变化")
            self._authorize(conn, view.result, candidate, Action.WRITE)
            self._authorize(conn, current, base, Action.READ)
            self._permissions(conn, view.result, candidate, Action.WRITE)
            self.access.audit(
                conn,
                "material.preview",
                material_id,
                allowed=True,
                reason="ALLOW",
                version=view.digest(),
            )
        return view

    def apply(
        self,
        base: Reference,
        candidate: Reference,
        patch: CandidatePatch,
        confirmed_preview: str,
        command_id: UUID,
        *,
        material_id: UUID | None = None,
    ) -> int:
        """核对人工确认的精确预览和候选摘要再尝试提交。

        同键重放可取回已登记的版本。并发获胜的其他编辑使旧基础版本失效。
        """
        with self.engine.begin() as conn:
            self.access.authorize(conn, self.project, Action.WRITE, "1")
            for obj in (base, candidate):
                self.access.authorize(conn, obj.ref, Action.READ, obj.digest_hex)
        prior = self._load(base)
        if material_id is not None and prior.material_id != material_id:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "底稿与路径不一致")
        with self.engine.begin() as conn:
            self._authorize(conn, prior, base, Action.READ)
        view = preview(prior, patch, self.actor)
        bound = view.bind(base, candidate)
        # 旧摘要仅能读取相同命令已经登记的精确版本，不能发起新写入。
        replay_only = confirmed_preview == view.digest()
        if not replay_only and bound.digest() != confirmed_preview:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "预览与确认内容不符")
        saved = self._load(candidate)
        if saved != view.result:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "候选对象已变化")
        return self._save(
            saved, candidate, command_id, prior, source_ref=base, replay_only=replay_only
        )
