"""材料审核和正式交付共用的实时门禁。

确定性规则先检查当前草稿。语义评估只能读取 M03 已完成的授权结果，
独立签核只能从审批系统获取，模型和工作流节点都不能签发决定。
"""

from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field
from sqlalchemy import Connection, Engine, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.material import MaterialIR, Reference, Value
from industrial_ai.platform.security.contracts import Action
from industrial_ai.platform.security.pg_access import PgAccess


class ReviewRule(Value):
    """已发布规则的固定修订，规则正文不得进日志。

    词表只供确定性检查，语义模型结果另行核准。
    """

    revision: Reference
    required: tuple[str, ...] = ()
    forbidden: tuple[str, ...] = Field(default=(), repr=False, max_length=512)


class ReviewFinding(Value):
    """只登记问题位置、责任人和受控整改种类。

    详细业务说明保存在原受控报告，不复制命中原文。
    """

    severity: Literal["block", "warning"]
    reason: Literal["missing", "sensitive", "unverified", "semantic", "evidence"]
    chapter: str = Field(max_length=64)
    paragraph: int | None = Field(default=None, ge=0, strict=True)
    owner: UUID


class SemanticReview(Value):
    """读取已结算任务的判定引用，禁止现场自动发起另一笔模型请求。

    缺少真实评估时不能出具通过报告。
    """

    receipt: Reference
    material_hash: str
    rule_hash: str
    findings: tuple[ReviewFinding, ...] = Field(max_length=512)


class ReviewReport(Value):
    """每次重新审核保留完整结果，不允许手工删除阻断问题。

    相同正文换版、模板和快照改变都使本次判定失效。
    """

    report_id: UUID
    material_id: UUID
    revision: int
    material_hash: str
    template: Reference
    snapshot: Reference
    rule_hash: str
    assessment: Reference | None
    findings: tuple[ReviewFinding, ...]


class ReviewDecision(Value):
    """外部人工审批系统的已核实决定，不接收客户端自报签核字段。

    审批端口每次需重新验签、核实审核角色、范围和未撤回状态。
    """

    proof: Reference
    report_hash: str
    reviewer: UUID
    action: Literal["approve", "reject", "revise"]
    signed_at: AwareDatetime
    expires_at: AwareDatetime


def evaluate(
    doc: MaterialIR, rule: ReviewRule, assessment: SemanticReview | None, report_id: UUID
) -> ReviewReport:
    """逐章检查必填、敏感词和版本绑定，保留所有阻断项。

    MaterialIR 重新校验断言、数值和证据。预测不能自动替代模板中的事实。
    """
    doc = MaterialIR.model_validate(doc)
    digest = doc.digest()
    findings = []
    sizes = {c.key: len(c.paragraphs) for c in doc.chapters}
    keys = set(sizes)
    for missing in sorted(set(rule.required) - keys):
        findings.append(
            ReviewFinding(
                severity="block", reason="missing", chapter=missing, owner=doc.chapters[0].editor
            )
        )
    for plan, c in zip(doc.outline.sections, doc.chapters, strict=True):
        for i, p in enumerate(c.paragraphs):
            if p.kind == "pending" or p.text.strip() in {"待编写", "待补充"}:
                findings.append(
                    ReviewFinding(
                        severity="block",
                        reason="missing",
                        chapter=c.key,
                        paragraph=i,
                        owner=c.editor,
                    )
                )
            # 事实键也会随证据表一起导出，须和章节标题、正文使用相同词表。
            if any(
                term in plan.title or term in p.text or any(term in key for key in p.facts)
                for term in rule.forbidden
            ):
                findings.append(
                    ReviewFinding(
                        severity="block",
                        reason="sensitive",
                        chapter=c.key,
                        paragraph=i,
                        owner=c.editor,
                    )
                )
    if assessment is not None:
        try:
            assessment = SemanticReview.model_validate(assessment)
        except ValueError:
            raise DomainError(ErrorCode.REVIEW_BLOCKED, "语义审核结果无效") from None
        if (
            assessment.material_hash != digest
            or assessment.rule_hash != rule.digest()
            or any(
                f.chapter not in keys
                or (f.paragraph is not None and f.paragraph >= sizes[f.chapter])
                for f in assessment.findings
            )
        ):
            raise DomainError(ErrorCode.REVIEW_BLOCKED, "语义审核对象或版本不匹配")
        findings.extend(assessment.findings)
    else:
        findings.append(
            ReviewFinding(
                severity="block",
                reason="unverified",
                chapter=doc.chapters[0].key,
                owner=doc.chapters[0].editor,
            )
        )
    return ReviewReport(
        report_id=report_id,
        material_id=doc.material_id,
        revision=doc.revision,
        material_hash=digest,
        template=doc.outline.template,
        snapshot=doc.outline.snapshot,
        rule_hash=rule.digest(),
        assessment=assessment.receipt if assessment else None,
        findings=tuple(findings),
    )


def require_independent(
    report: ReviewReport, decision: ReviewDecision, editors: set[UUID], now: datetime
) -> None:
    """独立性、报告摘要、有效期和阻断问题必须同时满足。

    修订后只能重审，不能在原报告上借一份旧签名。
    """
    try:
        report = ReviewReport.model_validate(report)
        decision = ReviewDecision.model_validate(decision)
    except ValueError:
        raise DomainError(ErrorCode.REVIEW_BLOCKED, "报告或签核身份无效") from None
    if (
        decision.action != "approve"
        or decision.reviewer in editors
        or not editors
        or decision.report_hash != report.digest()
        or not decision.signed_at <= now < decision.expires_at
        or report.assessment is None
        or any(f.severity == "block" for f in report.findings)
    ):
        raise DomainError(ErrorCode.REVIEW_BLOCKED, "缺少有效的独立审核或仍有待整改问题")


type Dependencies = Callable[
    [Connection, PgAccess, MaterialIR], tuple[ReviewRule, SemanticReview | None]
]
type SignedDecision = Callable[[Connection, PgAccess, Reference], ReviewDecision]


class ReviewGate:
    """同一主库事务内绑定材料、审核结果和真实签核引用。

    依赖端口必须验证来源、当前事实与正式模板、评估任务。缺少端口时不提供发布。
    """

    def __init__(
        self, engine: Engine, access: PgAccess, dependencies: Dependencies, signed: SignedDecision
    ) -> None:
        """固定请求身份，拒绝跨项目读取。

        所有检查在已有事务内完成，不持主库锁等待模型。
        """
        if not access.project_id:
            raise DomainError(ErrorCode.ACL_DENIED, "缺少审核项目")
        self.engine, self.access, self.dependencies, self.signed = (
            engine,
            access,
            dependencies,
            signed,
        )
        self.project = access.project_id

    def _review(
        self, conn: Connection, doc: MaterialIR, report_id: UUID, action: Action
    ) -> ReviewReport:
        """从权威版本和实时授权恢复本次审核。

        只接受当前材料指针，版本变化后旧报告无法用于发布。
        """
        if conn.engine is not self.engine or not conn.in_transaction():
            raise DomainError(ErrorCode.ACL_DENIED, "审核事务不匹配")
        self.access.authorize(conn, self.project, action, "1")
        self.access.authorize(conn, doc.material_id, action, str(doc.revision))
        row = conn.execute(
            text("""
            SELECT r.content_hash, r.content_ref FROM material m JOIN material_revision r
                ON r.material_id=m.id AND r.revision=m.revision
            WHERE m.tenant_id=:t AND m.project_id=:p AND m.id=:id AND m.revision=:v FOR SHARE
        """),
            dict(
                t=self.access.principal.tenant_id,
                p=self.access.project_id,
                id=doc.material_id,
                v=doc.revision,
            ),
        ).first()
        if row is None or row.content_hash != doc.digest():
            raise DomainError(ErrorCode.VERSION_CONFLICT, "审核材料已变更")
        self.access.authorize(conn, row.content_ref, Action.READ, row.content_hash)
        rules, assessment = self.dependencies(conn, self.access, doc)
        return evaluate(doc, rules, assessment, report_id)

    def record(self, doc: MaterialIR, report_id: UUID) -> ReviewReport:
        """按受控任务号保存不可变审核报告。

        有问题也保存，便于整改。重试必须对应同一份审核证据。
        """
        with self.engine.begin() as conn:
            report = self._review(conn, doc, report_id, Action.READ)
            self.access.authorize(conn, self.project, Action.WRITE, "1")
            self.access.authorize(conn, doc.material_id, Action.WRITE, str(doc.revision))
            params = dict(
                id=report_id,
                m=doc.material_id,
                v=doc.revision,
                h=report.digest(),
                body=report.model_dump_json(),
                trace=self.access.trace_id,
            )
            conn.execute(
                text("""
                INSERT INTO review_report(id,material_id,revision,digest,body,trace_id)
                VALUES (:id,:m,:v,:h,CAST(:body AS jsonb),:trace) ON CONFLICT(id) DO NOTHING
            """),
                params,
            )
            self._match(conn, report)
            self.access.audit(
                conn,
                "material.review",
                doc.material_id,
                allowed=True,
                reason="RECORDED",
                version=report.digest(),
            )
            return report

    def read_report(
        self,
        load: Callable[[UUID], MaterialIR],
        *,
        report_id: UUID | None = None,
        material_id: UUID | None = None,
    ) -> ReviewReport | None:
        """读取指定报告或当前材料修订最后登记的报告。

        读取不创建新报告，也不发起模型任务。没有审核记录的材料返回空值。
        已有报告须与当前正文、规则和语义评估完全一致。
        """
        if (report_id is None) == (material_id is None):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "只能指定一个审核查询条件")
        if report_id is not None:
            # 只在当前租户和项目内定位原材料，不向其他项目披露报告所指对象。
            with self.engine.begin() as conn:
                self.access.authorize(conn, self.project, Action.READ, "1")
                material_id = conn.scalar(
                    text("""
                    SELECT m.id FROM review_report r JOIN material m ON m.id=r.material_id
                    WHERE r.id=:id AND m.tenant_id=:t AND m.project_id=:p
                """),
                    dict(id=report_id, t=self.access.principal.tenant_id, p=self.project),
                )
        if material_id is None:
            raise DomainError(ErrorCode.ACL_DENIED, "审核报告不可见")
        # 受控存储读取不占用主库锁。回到事务后重新检查当前修订与审核依据。
        doc = load(material_id)
        if doc.material_id != material_id:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "审核材料不匹配")
        with self.engine.begin() as conn:
            if report_id is None:
                self.access.authorize(conn, self.project, Action.READ, "1")
                self.access.authorize(conn, material_id, Action.READ, str(doc.revision))
                report_id = conn.scalar(
                    text("""
                    SELECT id FROM review_report WHERE material_id=:m AND revision=:v
                    ORDER BY created_at DESC,id DESC LIMIT 1
                """),
                    dict(m=material_id, v=doc.revision),
                )
                if report_id is None:
                    return None
            report = self._review(conn, doc, report_id, Action.READ)
            self._match(conn, report)
            self.access.audit(
                conn,
                "material.review.read",
                material_id,
                allowed=True,
                reason="ALLOW",
                version=report.digest(),
            )
            return report

    def _match(self, conn: Connection, report: ReviewReport) -> None:
        """核对已登记的报告摘要和持久化内容。

        修改正文或变更审核方法后不能重用相同报告编号。
        """
        row = conn.execute(
            text("""
            SELECT digest,body FROM review_report WHERE id=:id AND material_id=:m
             AND revision=:v FOR SHARE
        """),
            dict(id=report.report_id, m=report.material_id, v=report.revision),
        ).first()
        if not row or row.digest != report.digest() or row.body != report.model_dump(mode="json"):
            raise DomainError(ErrorCode.REVIEW_BLOCKED, "报告或审核依据已变化")

    def decide(
        self, doc: MaterialIR, report_id: UUID, proof: Reference, *, command: UUID | None = None
    ) -> ReviewDecision:
        """只允许真实决定的签署人登记，拒绝或整改不授予发布权。

        外部审批系统返回的决定必须与操作者、报告和版本完全一致。
        """
        with self.engine.begin() as conn:
            report = self._review(conn, doc, report_id, Action.APPROVE)
            self._match(conn, report)
            decision = self._decision(conn, report, proof)
            if decision.reviewer != self.access.principal.principal_id:
                raise DomainError(ErrorCode.ACL_DENIED, "不可代签")
            self._recheck(conn, doc, report, decision, Action.APPROVE)
            conn.execute(
                text("""
                INSERT INTO review_decision(
                    report_id,proof_ref,digest,reviewer,action,trace_id,command_id)
                VALUES (:id,:proof,:h,:actor,:action,:trace,:cmd) ON CONFLICT DO NOTHING
            """),
                dict(
                    id=report_id,
                    proof=proof.ref,
                    cmd=command or report_id,
                    h=decision.digest(),
                    actor=decision.reviewer,
                    action=decision.action,
                    trace=self.access.trace_id,
                ),
            )
            # 并发重复命令由唯一约束收敛。凭据、报告和命令的任意替换均不得复用。
            self._registered(conn, report_id, decision, command=command or report_id)
            self.access.audit(
                conn,
                "material.decision",
                doc.material_id,
                allowed=True,
                reason=decision.action,
                version=decision.digest(),
            )
            return decision

    def _decision(self, conn: Connection, report: ReviewReport, proof: Reference) -> ReviewDecision:
        """读取受信决定，对所有历史作者检查独立性。

        不能通过更换最后一个编辑者使原生成者取得独立复核资格。
        """
        try:
            decision = ReviewDecision.model_validate(self.signed(conn, self.access, proof))
        except ValueError:
            raise DomainError(ErrorCode.REVIEW_BLOCKED, "签核身份无效") from None
        editors = set(
            conn.execute(
                text("""
            SELECT DISTINCT editor FROM chapter_revision
            WHERE material_id=:m AND material_version<=:v
        """),
                dict(m=report.material_id, v=report.revision),
            ).scalars()
        )
        now = conn.scalar(text("SELECT clock_timestamp()"))
        if (
            decision.proof != proof
            or decision.report_hash != report.digest()
            or not decision.signed_at <= now < decision.expires_at
            or decision.reviewer in editors
        ):
            raise DomainError(ErrorCode.REVIEW_BLOCKED, "签核已过期或无效")
        if decision.action == "approve":
            require_independent(report, decision, editors, now)
        return decision

    def _recheck(
        self,
        conn: Connection,
        doc: MaterialIR,
        report: ReviewReport,
        decision: ReviewDecision,
        action: Action,
    ) -> None:
        """签核端口返回后再核对授权、依赖和批准时限。

        外部核验期间可能发生撤权或来源撤销。只回读已结算的评估，
        不能因重复核验再次发起收费模型请求。
        """
        current = self._review(conn, doc, report.report_id, action)
        if (
            current != report
            or conn.scalar(text("SELECT clock_timestamp()")) >= decision.expires_at
        ):
            raise DomainError(ErrorCode.REVIEW_BLOCKED, "审核依据已变化或签核已到期")

    def _registered(
        self,
        conn: Connection,
        report_id: UUID,
        decision: ReviewDecision,
        *,
        command: UUID | None = None,
    ) -> None:
        """确保独立签核已落库且没有被替换。

        在同一签核报告下无法重复提交不同的决定。
        """
        # 同一行可能保留旧摘要但凭据、签署人或审批动作已不一致。
        # 登记重放与交付读取必须用同一组权威字段和当前外部决定逐一比较。
        row = conn.execute(
            text("""
            SELECT command_id,digest,proof_ref,reviewer,action FROM review_decision
            WHERE report_id=:r FOR SHARE
            """),
            dict(r=report_id),
        ).first()
        if (
            row is None
            or row.digest != decision.digest()
            or row.proof_ref != decision.proof.ref
            or row.reviewer != decision.reviewer
            or row.action != decision.action
            or (command is not None and row.command_id != command)
        ):
            if command is not None:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "签核命令与原决定冲突")
            raise DomainError(ErrorCode.REVIEW_BLOCKED, "签核没有按原版本登记")

    def require(self, conn: Connection, doc: MaterialIR, report_id: UUID, proof: Reference) -> str:
        """正式写入和下载前必须在同一事务重新执行审核门禁。

        未签核或已撤销的决定不能凭历史状态取得正式版本。
        """
        report = self._review(conn, doc, report_id, Action.READ)
        self._match(conn, report)
        decision = self._decision(conn, report, proof)
        self._registered(conn, report_id, decision)
        if decision.action != "approve":
            raise DomainError(ErrorCode.REVIEW_BLOCKED, "审核未通过")
        self._recheck(conn, doc, report, decision, Action.READ)
        self.access.assert_live(conn)
        return decision.digest()
