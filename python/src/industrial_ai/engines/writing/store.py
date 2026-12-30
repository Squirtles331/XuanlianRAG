"""材料登记与章节恢复的主库边界。

所有对象先在受控存储写为候选，读取和提交均复核真实快照、模板与版本。
外部存储端口只在数据库事务外取回正文。
"""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection, Engine, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.material import (
    MaterialIR,
    Reference,
    RevisionComparison,
    Value,
    compare_revisions,
)
from industrial_ai.platform.security.contracts import Action
from industrial_ai.platform.security.pg_access import PgAccess

type CheckSources = Callable[[Connection, PgAccess, MaterialIR, Action], bool]
type ReadDraft = Callable[[PgAccess, Reference], MaterialIR]


class RevisionSummary(Value):
    """历史版本的受限登记摘要。

    仅列出当次写入的章节，不公开存储地址、命令号或审核凭证。
    """

    revision: int
    base_revision: int
    created_at: datetime
    changed_chapters: tuple[str, ...]


class MaterialStore:
    """每个请求使用独立的认证与来源复核端口。

    check 必须回查模板、事实快照、引文、任务、生成者及候选对象的当前授权。
    """

    def __init__(
        self, engine: Engine, access: PgAccess, check: CheckSources, read: ReadDraft
    ) -> None:
        """绑定服务器端配置，不接受请求体指定的角色或委派。

        项目与租户是固定的查询条件，资料库不能跨请求共享身份。
        """
        if access.project_id is None:
            raise DomainError(ErrorCode.ACL_DENIED, "缺少材料项目")
        self.engine, self.access, self.check, self.read = engine, access, check, read
        self.project = access.project_id
        self.actor = access.principal.principal_id
        self._params = dict(
            t=access.principal.tenant_id, p=self.project, a=self.actor, tr=access.trace_id
        )

    def _load(self, ref: Reference) -> MaterialIR:
        """通过受控读取端取候选并复算正文摘要。

        旧版本和新版本不得共用相同对象号下已变化的正文。
        """
        value = MaterialIR.model_validate(self.read(self.access, ref))
        if ref.digest_hex != value.digest():
            raise DomainError(ErrorCode.VERSION_CONFLICT, "材料正文与引用不符")
        return value

    def _authorize(self, conn: Connection, doc: MaterialIR, ref: Reference, action: Action) -> None:
        """按精确版本确认当前可读性及操作权限。

        依赖失效时连同衍生的材料版本一起阻断。
        """
        self._permissions(conn, doc, ref, action)
        if self.check(conn, self.access, doc, action) is not True:
            raise DomainError(ErrorCode.EVIDENCE_REVOKED, "材料来源未获批准或已经撤销")
        self._permissions(conn, doc, ref, action)

    def _permissions(
        self, conn: Connection, doc: MaterialIR, ref: Reference, action: Action
    ) -> None:
        """重新读取项目、材料和受控对象的动作授权。

        来源检查、锁等待及版本比较期间都可能出现新的权限策略。
        """
        self.access.authorize(conn, self.project, action, "1")
        self.access.authorize(conn, doc.material_id, action, str(doc.revision))
        self.access.authorize(conn, ref.ref, Action.READ, ref.digest_hex)

    def current(self, material_id: UUID) -> MaterialIR:
        """从当前指针恢复受控正文，拒绝并发换版。

        读取外部对象前后分别复核，避免持锁等待对象存储。
        """
        params = {**self._params, "m": material_id}
        query = text("""
            SELECT m.revision,r.content_ref,r.content_hash FROM material m
            JOIN material_revision r ON r.material_id=m.id AND r.revision=m.revision
            WHERE m.id=:m AND m.tenant_id=:t AND m.project_id=:p FOR SHARE
        """)
        with self.engine.begin() as conn:
            self.access.authorize(conn, self.project, Action.READ, "1")
            row = conn.execute(query, params).first()
            if not row:
                raise DomainError(ErrorCode.ACL_DENIED, "材料不可见")
            ref = Reference(ref=row.content_ref, digest_hex=row.content_hash)
            self.access.authorize(conn, material_id, Action.READ, str(row.revision))
            self.access.authorize(conn, ref.ref, Action.READ, ref.digest_hex)
        doc = self._load(ref)
        with self.engine.begin() as conn:
            if (
                doc.material_id != material_id
                or doc.revision != row.revision
                or conn.execute(query, params).first() != row
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "材料已经变更")
            self._authorize(conn, doc, ref, Action.READ)
            self.access.audit(
                conn,
                "material.read",
                material_id,
                allowed=True,
                reason="ALLOW",
                version=ref.digest_hex,
            )
        return doc

    def _history(
        self,
        material_id: UUID,
        versions: tuple[int, ...],
        *,
        before: int | None = None,
        limit: int = 10,
    ) -> tuple[tuple[RevisionSummary, MaterialIR], ...]:
        """限量读取精确版本或历史页，读取前后均核对当前身份和来源。

        不持有主库事务等待对象读取。对比时必须在一次最终授权中复核两份正文，
        防止读取后一份期间，先前底稿已经撤权。
        """
        if (
            type(limit) is not int
            or not 1 <= limit <= 20
            or len(versions) > 2
            or any(
                type(v) is not int or not 1 <= v <= 2**63 - 1
                for v in ((*versions, before) if before is not None else versions)
            )
        ):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "修订范围不合法")
        query = text("""
            SELECT r.revision,r.base_revision,r.created_at,r.content_ref,r.content_hash,
                   ARRAY(SELECT c.chapter_key FROM chapter_revision c
                         WHERE c.material_id=m.id AND c.material_version=r.revision
                         ORDER BY c.chapter_key) AS changed
            FROM material m JOIN material_revision r ON m.id=r.material_id
            WHERE m.id=:m AND m.tenant_id=:t AND m.project_id=:p AND r.revision<=m.revision
              AND (CAST(:before AS bigint) IS NULL OR r.revision<:before)
              AND (:all_versions OR r.revision=ANY(CAST(:versions AS bigint[])))
            ORDER BY r.revision DESC LIMIT :n FOR SHARE OF m,r
        """)
        params = {
            **self._params,
            "m": material_id,
            "before": before,
            "versions": list(versions),
            "all_versions": not versions,
            "n": limit,
        }
        head_query = text("""
                SELECT revision FROM material WHERE id=:m AND tenant_id=:t AND project_id=:p
                FOR SHARE
            """)
        with self.engine.begin() as conn:
            self.access.authorize(conn, self.project, Action.READ, "1")
            head = conn.scalar(head_query, params)
            if head is None:
                raise DomainError(ErrorCode.ACL_DENIED, "材料不可见")
            self.access.authorize(conn, material_id, Action.READ, str(head))
            rows = conn.execute(query, params).all()
            if versions and len(rows) != len(versions):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "指定修订不存在")
            refs = []
            for row in rows:
                ref = Reference(ref=row.content_ref, digest_hex=row.content_hash)
                self.access.authorize(conn, material_id, Action.READ, str(row.revision))
                self.access.authorize(conn, ref.ref, Action.READ, ref.digest_hex)
                refs.append(ref)
        documents = tuple(self._load(ref) for ref in refs)
        result = []
        with self.engine.begin() as conn:
            self.access.authorize(conn, self.project, Action.READ, "1")
            self.access.authorize(conn, material_id, Action.READ, str(head))
            if conn.scalar(head_query, params) != head or conn.execute(query, params).all() != rows:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "材料历史已变化")
            for row, doc, ref in zip(rows, documents, refs, strict=True):
                if doc.material_id != material_id or doc.revision != row.revision:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "历史正文与修订不匹配")
                self._authorize(conn, doc, ref, Action.READ)
                result.append(
                    (
                        RevisionSummary(
                            revision=row.revision,
                            base_revision=row.base_revision,
                            created_at=row.created_at,
                            changed_chapters=tuple(row.changed),
                        ),
                        doc,
                    )
                )
            for doc, ref in zip(documents, refs, strict=True):
                self._permissions(conn, doc, ref, Action.READ)
            self.access.audit(
                conn,
                "material.history",
                material_id,
                allowed=True,
                reason="ALLOW",
                version=str(head),
            )
        return tuple(result)

    def history(
        self, material_id: UUID, *, before: int | None = None, limit: int = 10
    ) -> tuple[RevisionSummary, ...]:
        """按修订号倒序返回已授权的版本摘要。

        将本页最后一个修订号作为下一页的排他上界。
        """
        return tuple(item for item, _ in self._history(material_id, (), before=before, limit=limit))

    def revision(self, material_id: UUID, revision: int) -> MaterialIR:
        """读取某一确切版本，不移动当前指针。

        旧正文的来源或对象权限失效时禁止读取。
        """
        return self._history(material_id, (revision,))[0][1]

    def compare(self, material_id: UUID, base: int, target: int) -> RevisionComparison:
        """在同一批授权中比较历史材料。

        修订号为严格递增的正整数，不能跨材料借用旧章。
        """
        if base >= target:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "修订顺序不合法")
        newer, older = self._history(material_id, (base, target))
        return compare_revisions(older[1], newer[1])

    def create(self, ref: Reference, command_id: UUID) -> int:
        """登记初版提纲和全部初始章节，重放时核对原文摘要。

        后续编辑必须从已保存章节走单独的版本比较。
        """
        with self.engine.begin() as conn:
            self.access.authorize(conn, self.project, Action.WRITE, "1")
            self.access.authorize(conn, ref.ref, Action.READ, ref.digest_hex)
        doc = self._load(ref)
        if doc.revision != 1 or any(
            c.revision != 1 or c.editor != self.actor for c in doc.chapters
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "初始章节版本或作者不符")
        return self._save(doc, ref, command_id, None)

    def _save(
        self,
        doc: MaterialIR,
        ref: Reference,
        command: UUID,
        prior: MaterialIR | None,
        *,
        source_ref: Reference | None = None,
        replay_only: bool = False,
    ) -> int:
        """以写锁和前版摘要保护当前指针，原子提交材料和发生变化的章节。

        版本写入和审计使用原连接，不能只保存一部分章节后再返回成功。
        """
        params = {
            **self._params,
            "m": doc.material_id,
            "v": doc.revision,
            "base": doc.revision - 1,
            "ref": ref.ref,
            "hash": ref.digest_hex,
            "template": doc.outline.template.ref,
            "snapshot": doc.outline.snapshot.ref,
            "outline": doc.outline.digest(),
            "cmd": command,
        }
        with self.engine.begin() as conn:
            self._authorize(conn, doc, ref, Action.WRITE)
            if prior is None:
                conn.execute(
                    text("""
                    INSERT INTO material(id,tenant_id,project_id,revision,trace_id)
                    VALUES (:m,:t,:p,1,:tr) ON CONFLICT(id) DO NOTHING
                """),
                    params,
                )
            actual = conn.execute(
                text("""
                SELECT revision FROM material WHERE id=:m AND tenant_id=:t
                    AND project_id=:p FOR UPDATE
            """),
                params,
            ).scalar_one_or_none()
            if actual is None:
                raise DomainError(ErrorCode.ACL_DENIED, "材料不可见")
            if prior is not None:
                # 读取候选对象时事务外可能发生底稿撤权。锁定材料指针后以
                # 已登记的原始对象复核，不能用同摘要副本替代原版授权。
                source = conn.execute(
                    text("""
                    SELECT content_ref,content_hash FROM material_revision
                    WHERE material_id=:m AND revision=:base
                """),
                    params,
                ).first()
                if (
                    source is None
                    or source_ref is None
                    or source.content_ref != source_ref.ref
                    or source.content_hash != source_ref.digest_hex
                    or source.content_hash != prior.digest()
                ):
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "底稿登记已变化")
                base = Reference(ref=source.content_ref, digest_hex=source.content_hash)
                self._authorize(conn, prior, base, Action.READ)
            # 已有底稿的读权不能代替候选提交的写权。持有版本锁后重新
            # 核验当前动作，同键重放同样不能在撤权后取得成功响应。
            self._permissions(conn, doc, ref, Action.WRITE)
            old = conn.execute(
                text("""
                SELECT actor_id,revision,content_ref,content_hash FROM material_revision
                WHERE material_id=:m AND command_id=:cmd
            """),
                params,
            ).first()
            if old is not None:
                if tuple(old) != (self.actor, doc.revision, ref.ref, ref.digest_hex):
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "材料命令重复但参数不同")
                return doc.revision
            # 在同一把材料版本锁下区分历史重放与新请求。旧式确认摘要
            # 缺少对象编号，不允许以新命令号登记另一个对象。
            if replay_only:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "请重新预览并确认材料对象")
            current = conn.execute(
                text("""
                SELECT content_hash FROM material_revision
                WHERE material_id=:m AND revision=:version
            """),
                {**params, "version": actual},
            ).scalar_one_or_none()
            if prior is None:
                if current is not None or actual != 1:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "不能覆盖已有材料")
            elif (
                actual != prior.revision or current != prior.digest() or actual + 1 != doc.revision
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "材料基础版本已过期")
            conn.execute(
                text("""
                INSERT INTO material_revision
                (material_id,revision,base_revision,actor_id,trace_id,template_revision,
                 fact_snapshot,outline_hash,content_ref,content_hash,command_id)
                VALUES (:m,:v,:base,:a,:tr,:template,:snapshot,:outline,:ref,:hash,:cmd)
            """),
                params,
            )
            for i, chapter in enumerate(doc.chapters):
                if prior is not None and prior.chapters[i] == chapter:
                    continue
                conn.execute(
                    text("""
                    INSERT INTO chapter_revision
                    (material_id,chapter_key,revision,editor,material_version,locked,
                     content_hash,run_id,trace_id)
                    VALUES (:m,:key,:r,:a,:v,:locked,:digest,:run,:tr)
                """),
                    {
                        **params,
                        "key": chapter.key,
                        "r": chapter.revision,
                        "locked": any(p.locked for p in chapter.paragraphs),
                        "digest": chapter.digest(),
                        "run": chapter.run_id,
                    },
                )
            conn.execute(
                text(
                    "UPDATE material SET revision=:v,trace_id=:tr "
                    "WHERE id=:m AND tenant_id=:t AND project_id=:p"
                ),
                params,
            )
            self.access.assert_live(conn)
            self.access.audit(
                conn,
                "material.write",
                doc.material_id,
                allowed=True,
                reason="ALLOW",
                version=ref.digest_hex,
            )
        return doc.revision
