"""智能工厂工作台与反馈。

入口只指向已发布的 M05 修订。工作台不保留其他模块对象的镜像，提要
通过现有运行服务提交，反馈独立保存且不会自动进入知识库。
"""

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from hashlib import sha256
from itertools import islice
from typing import TYPE_CHECKING, Any, Literal, Self
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Connection, RowMapping, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.contracts.qa import answer_schema
from industrial_ai.platform.releases.errors import unavailable_in_list
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.agent_registry.contracts import RevisionSpec
from industrial_ai.runtime.task_engine.contracts import CreateTask

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


class Model(BaseModel):
    """严格校验端口返回与入口定义。

    错误不得包含客户上传内容。
    """

    model_config = ConfigDict(
        extra="forbid", frozen=True, revalidate_instances="always", hide_input_in_errors=True
    )


class Entry(Model):
    """应用管理员注册的固定发布入口。

    分场景选择仅允许经 M05 验证的发布版本与用途。
    """

    scene: Literal["qa", "summary", "analysis", "diagnosis", "planning", "writing"]
    agent_id: UUID
    release_id: UUID
    purpose: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=100)
    profile_digest: str = Field(pattern="^[0-9a-f]{64}$")


class Shortcut(Model):
    """最近会话或业务对象的最小定位信息。

    待办、异常与任务必须能定位到实际运行。
    """

    kind: Literal["session", "document", "task", "artifact", "pending", "exception"]
    ref: UUID
    run_id: UUID | None = None
    revision: int = Field(strict=True, ge=1)

    @model_validator(mode="after")
    def locate(self) -> Self:
        """禁止返回无法定位的待办。

        由真实任务读取端核对对应关系。
        """
        if self.kind in ("task", "pending", "exception") and not self.run_id:
            raise ValueError("缺少运行定位")
        return self


class Dashboard(Model):
    """本次身份选定项目的授权视图。

    快捷项按上游最近活动排序，默认不展示正文。
    """

    project_id: UUID
    entries: tuple[Entry, ...]
    items: tuple[Shortcut, ...]


class Feedback(Model):
    """指向已提交回答及版本的反馈。

    纠错正文只使用已经登记的受控对象引用。
    """

    run_id: UUID
    result_id: UUID
    expected_revision: int = Field(ge=1, lt=2**63, strict=True)
    rating: int = Field(strict=True, ge=1, le=5)
    category: Literal["useful", "missing", "unsupported", "wrong", "other"]
    correction_ref: UUID | None = None


class FeedbackId(Model):
    """返回已受理的反馈编号。

    不具备任何业务审核权限。
    """

    feedback_id: UUID


class FeedbackRecord(FeedbackId):
    """已提交反馈及其固定回答版本。

    仅包含该主体提交过的评分和对象引用，不输出内部幂等键和审计字段。
    """

    created_at: AwareDatetime
    feedback: Feedback


class FeedbackPage(Model):
    """当前主体可见的反馈，按提交时间由新到旧。

    游标只引用本页最后一项，隐藏记录不会暴露编号或总数。
    """

    items: tuple[FeedbackRecord, ...]
    next_cursor: UUID | None = None


_CORRECTIONS = ("wrong", "missing", "unsupported")


def _feedback_body(row: RowMapping) -> Feedback:
    """核对查询所用的运行和回答列与持久化正文一致。

    普通查询和转入经验候选共用这一检查，避免索引列错绑到其他回答。
    """
    data = Feedback.model_validate(row["body"])
    if row["run_id"] != data.run_id or row["answer_id"] != data.result_id:
        raise DomainError(ErrorCode.ACL_DENIED, "反馈不可见")
    return data


def eligible(entry: Entry, project: UUID, binding: dict[str, Any]) -> None:
    """核验固定发布绑定及问答必需的知识和引用配置。

    M05 已经验证清单和资源访问权，额外核对项目、用途和配置摘要。
    """
    if (
        binding.get("agent_id") != str(entry.agent_id)
        or binding.get("release_id") != str(entry.release_id)
        or binding.get("manifest_id") != str(entry.release_id)
        or binding.get("scope_type") != "project"
        or binding.get("scope_id") != str(project)
        or binding.get("purpose") != entry.purpose
        or binding.get("digest") != entry.profile_digest
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "入口不可用")
    spec = RevisionSpec.model_validate(binding["definition"])
    if spec.digest() != entry.profile_digest:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "入口配置摘要不符")
    if entry.scene in ("qa", "summary") and (
        not spec.knowledge_bindings
        or not spec.context_profile_ref
        or not spec.retrieval_profile_ref
        or spec.output_schema != answer_schema()
    ):
        raise DomainError(ErrorCode.NODE_DISABLED, "入口缺少可核验的问答配置")


type CorrectionPolicy = Callable[[Connection, "PgAccess", UUID, UUID, Feedback], bool]


@dataclass(frozen=True, slots=True)
class Workbench:
    """由组合根按请求绑定工作台授权和各模块受信读取端。

    recent 只提供当前主体有权读取的对象，inspect 逐条复核来源、项目及版本。
    target 在同一事务中锁定已提交答复、版本、引用和纠错对象并检查所有权。
    """

    access: "PgAccess"
    transaction: Callable[[str, UUID, Action], AbstractContextManager[Connection]]
    entries: tuple[Entry, ...]
    resolve: Callable[[Connection, "PgAccess", UUID, str, UUID], dict[str, Any]]
    recent: Callable[[Connection, "PgAccess", int], Iterable[Shortcut]]
    inspect: Callable[[Connection, "PgAccess", Shortcut], bool]
    target: Callable[[Connection, "PgAccess", Feedback], bool]
    submit_question: Callable[[UUID, CreateTask, str], dict[str, Any]]
    review_correction: CorrectionPolicy | None = None

    @property
    def project(self) -> UUID:
        """固定请求所选项目。

        未绑定项目时不能从请求正文补填。
        """
        if self.access.project_id is None:
            raise DomainError(ErrorCode.ACL_DENIED, "无可用项目")
        return self.access.project_id

    def _check(self, conn: Connection, entry: Entry) -> None:
        """实时核对主体与发布版本，避免跨请求复用授权。

        使用 M05 的事务内解析端口。
        """
        bound = self.resolve(conn, self.access, entry.agent_id, entry.purpose, entry.release_id)
        eligible(entry, self.project, bound)

    def _visible_entry(self, conn: Connection, entry: Entry) -> bool:
        """工作台初筛和交付前逐项核验同一组可见性条件。

        发布或依赖审批到期只影响该入口。版本不一致或依赖故障仍应中止本次查询。
        """
        try:
            self._check(conn, entry)
        except DomainError as exc:
            if not unavailable_in_list(exc):
                raise
            return False
        return True

    def view(self, limit: int = 20) -> Dashboard:
        """过滤无权入口，缺少受信依赖则整体失败。

        不向请求者披露被过滤对象的计数或名称。
        """
        if type(limit) is not int or not 1 <= limit <= 50 or len(self.entries) > 128:
            raise DomainError(ErrorCode.PLAN_LIMIT, "工作台窗口超限")
        with self.transaction("workbench.view", self.project, Action.READ) as conn:
            visible = [entry for entry in self.entries if self._visible_entry(conn, entry)]
            items = []
            # 端口返回可迭代对象，不保证会自己停止。限制实际读取量，
            # 防止无权项目占满窗口时继续扫描未请求的历史。
            for item in islice(self.recent(conn, self.access, limit), limit):
                item = Shortcut.model_validate(item)
                if self.inspect(conn, self.access, item) is True:
                    items.append(item)
            # 逐项读取期间可能已出现更新的策略版本。交付时只允许缩小范围，
            # 不用缓存授权，也不在撤权后补读更多历史。
            items = [item for item in items if self.inspect(conn, self.access, item) is True]
            entries = tuple(entry for entry in visible if self._visible_entry(conn, entry))
            return Dashboard(project_id=self.project, entries=entries, items=tuple(items))

    def summarize(self, session: UUID, data: CreateTask, key: str) -> dict[str, Any]:
        """以提要专用问答发布提交文档摘要任务。

        输入引用、知识绑定、会话、模型配额及截止时间仍由 M06/M09 复核。
        """
        self.require_scene("summary", data)
        return self.submit_question(session, data, key)

    def require_scene(
        self,
        scene: Literal["summary", "analysis", "diagnosis", "planning", "writing"],
        data: CreateTask,
    ) -> None:
        """要求固定用途和发布唯一指向所请求的业务场景。

        仍须由 M06 及 M09 在创建任务时复核输入和真实权限。
        """
        chosen = [
            x
            for x in self.entries
            if x.agent_id == data.agent_id
            and x.release_id == data.release_id
            and x.purpose == data.purpose
        ]
        if len(chosen) != 1 or chosen[0].scene != scene:
            raise DomainError(ErrorCode.ACL_DENIED, "业务入口不可用")
        with self.transaction("workbench.entry", self.project, Action.EXECUTE) as conn:
            self._check(conn, chosen[0])

    def feedback(self, data: Feedback, key: str) -> FeedbackId:
        """按主体和命令键幂等记录反馈。

        同键不同载荷返回冲突，重放前对目标与纠错建议重新授权。
        """
        data = Feedback.model_validate(data)
        if not 1 <= len(key) <= 128 or any(not 33 <= ord(ch) <= 126 for ch in key):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "幂等键无效")
        subject = self.access.principal
        with self.transaction("workbench.feedback", data.run_id, Action.WRITE) as conn:
            if self.target(conn, self.access, data) is not True:
                raise DomainError(ErrorCode.ACL_DENIED, "反馈目标不可用")
            result = conn.execute(
                text("""
                INSERT INTO qa_feedback(id,tenant_id,project_id,principal_id,key_hash,
                    run_id,answer_id,body,trace_id)
                VALUES(:id,:tenant,:project,:actor,:key,:run,:result,CAST(:body AS jsonb),:trace)
                ON CONFLICT(tenant_id,project_id,principal_id,key_hash) DO UPDATE
                    SET key_hash=excluded.key_hash WHERE qa_feedback.body=excluded.body
                RETURNING id
            """),
                dict(
                    id=uuid4(),
                    tenant=subject.tenant_id,
                    project=self.project,
                    actor=subject.principal_id,
                    key=sha256(key.encode()).hexdigest(),
                    run=data.run_id,
                    result=data.result_id,
                    body=data.model_dump_json(),
                    trace=self.access.trace_id,
                ),
            ).scalar_one_or_none()
            if result is None:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "反馈请求冲突")
            # 唯一键竞争可能等待其他事务。刷新提交时的答复和纠错对象权限。
            if self.target(conn, self.access, data) is not True:
                raise DomainError(ErrorCode.ACL_DENIED, "反馈目标不可用")
            return FeedbackId(feedback_id=result)

    def _feedback_owner(self) -> dict[str, UUID]:
        """限定只查询当前主体本人提交的反馈。

        项目和身份均从当前请求获取，任何查询参数都不能覆盖。
        """
        principal = self.access.principal
        return dict(tenant=principal.tenant_id, project=self.project, actor=principal.principal_id)

    def _own_feedback(self, conn: Connection, feedback_id: UUID) -> FeedbackRecord:
        """按身份、项目和编号锁定反馈并检查回答与纠错引用。

        单项读取和游标定位使用同一权限边界，缺失及无权统一拒绝。
        """
        row = (
            conn.execute(
                text("""
                SELECT id, created_at, run_id, answer_id, body FROM qa_feedback
                WHERE tenant_id=:tenant AND project_id=:project AND principal_id=:actor
                  AND id=:id FOR SHARE
            """),
                {**self._feedback_owner(), "id": feedback_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(ErrorCode.ACL_DENIED, "反馈不可见")
        data = _feedback_body(row)
        if self.target(conn, self.access, data) is not True:
            raise DomainError(ErrorCode.ACL_DENIED, "反馈不可见")
        return FeedbackRecord(feedback_id=row["id"], created_at=row["created_at"], feedback=data)

    def get_feedback(self, feedback_id: UUID) -> FeedbackRecord:
        """返回当前主体本人提交的单条反馈。

        历史提交成功不能代替当前读取许可。
        """
        with self.transaction("workbench.feedback.get", feedback_id, Action.READ) as conn:
            return self._own_feedback(conn, feedback_id)

    def list_feedback(
        self,
        *,
        cursor: UUID | None = None,
        limit: int = 20,
        run_id: UUID | None = None,
        result_id: UUID | None = None,
        corrections_only: bool = False,
    ) -> FeedbackPage:
        """按运行、回答或具备纠错引用的反馈分页。

        同一时刻的记录以编号固定排序。权限过滤在分页之前完成，
        提交新反馈不会使上一页的最后一项在下一页重复出现。
        """
        if type(limit) is not int or not 1 <= limit <= 50 or type(corrections_only) is not bool:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "反馈查询参数无效")
        with self.transaction("workbench.feedback.list", self.project, Action.READ) as conn:
            anchor = self._own_feedback(conn, cursor) if cursor else None
            if anchor and (
                (run_id and anchor.feedback.run_id != run_id)
                or (result_id and anchor.feedback.result_id != result_id)
                or (
                    corrections_only
                    and (
                        anchor.feedback.category not in _CORRECTIONS
                        or anchor.feedback.correction_ref is None
                    )
                )
            ):
                raise DomainError(ErrorCode.ACL_DENIED, "反馈不可见")
            # 只在本人历史中查找。最多核验 256 条，过多不可见项时提示
            # 缩小检索范围，不返回隐藏编号，也不伪称后面已无数据。
            rows = conn.execute(
                text("""
                    SELECT id, created_at, run_id, answer_id, body FROM qa_feedback
                    WHERE tenant_id=:tenant AND project_id=:project AND principal_id=:actor
                      AND (CAST(:run AS uuid) IS NULL OR run_id=:run)
                      AND (CAST(:result AS uuid) IS NULL OR answer_id=:result)
                      AND (NOT :corrections OR (body->>'category'=ANY(CAST(:kinds AS text[]))
                           AND body->>'correction_ref' IS NOT NULL))
                      AND (CAST(:cursor AS uuid) IS NULL
                           OR (created_at,id) < (:created,:cursor))
                    ORDER BY created_at DESC, id DESC LIMIT 257
                """),
                {
                    **self._feedback_owner(),
                    "run": run_id,
                    "result": result_id,
                    "corrections": corrections_only,
                    "kinds": list(_CORRECTIONS),
                    "cursor": cursor,
                    "created": anchor.created_at if anchor else None,
                },
            ).mappings()
            items: list[FeedbackRecord] = []
            for index, row in enumerate(rows):
                if index == 256:
                    raise DomainError(ErrorCode.PLAN_LIMIT, "请按运行或回答缩小反馈范围")
                data = _feedback_body(row)
                try:
                    if self.target(conn, self.access, data) is not True:
                        continue
                except DomainError as exc:
                    if not unavailable_in_list(exc) and exc.code != ErrorCode.EVIDENCE_REVOKED:
                        raise
                    continue
                items.append(
                    FeedbackRecord(
                        feedback_id=row["id"], created_at=row["created_at"], feedback=data
                    )
                )
                if len(items) > limit:
                    break
            # 后续检查可能导致先前的许可失效，复核失败则整页不交付。
            for item in items:
                if self.target(conn, self.access, item.feedback) is not True:
                    raise DomainError(ErrorCode.ACL_DENIED, "反馈不可见")
            return FeedbackPage(
                items=tuple(items[:limit]),
                next_cursor=items[limit - 1].feedback_id if len(items) > limit else None,
            )

    def correction(self, conn: Connection, feedback_id: UUID) -> dict[str, UUID | int | str]:
        """为经验处理端提供已授权纠错来源，只返回引用及绑定版本。

        必须沿用经验命令事务，避免锁定的反馈与后续审批采用不同快照。
        公开评分和一般建议不能作为纠错案例。
        """
        if not conn.in_transaction():
            raise DomainError(ErrorCode.ACL_DENIED, "缺少反馈读取事务")
        self.access.authorize(conn, self.project, Action.READ, "1")
        tenant = self.access.principal.tenant_id
        row = (
            conn.execute(
                text("""
            SELECT principal_id,run_id,answer_id,body FROM qa_feedback
            WHERE tenant_id=:tenant AND project_id=:project AND id=:feedback FOR SHARE
        """),
                dict(tenant=tenant, project=self.project, feedback=feedback_id),
            )
            .mappings()
            .first()
        )
        if row is None:
            raise DomainError(ErrorCode.ACL_DENIED, "纠错反馈不可见")
        data = _feedback_body(row)
        if data.category not in _CORRECTIONS or data.correction_ref is None:
            raise DomainError(ErrorCode.ACL_DENIED, "纠错反馈不可见")
        author = row["principal_id"]
        # 独立审核人不能借用原作者的私有会话。仅当专业端显式允许当前审核人
        # 使用这一条纠错的脱敏投影时，向经验服务传递待比对的标识和版本。
        # 不改变反馈详情、分页、问答历史的本人限定，也不回退到另一种授权。
        if author != self.access.principal.principal_id and self.review_correction is not None:
            allowed = self.review_correction(conn, self.access, feedback_id, author, data)
        else:
            allowed = self.target(conn, self.access, data)
        if allowed is not True:
            raise DomainError(ErrorCode.ACL_DENIED, "纠错反馈不可见")
        self.access.authorize(conn, self.project, Action.READ, "1")
        return dict(
            tenant_id=tenant,
            project_id=self.project,
            author_id=row["principal_id"],
            run_id=data.run_id,
            result_id=data.result_id,
            expected_revision=data.expected_revision,
            correction_ref=data.correction_ref,
            category=data.category,
        )
