"""将受权问答纠错转为经评价、独立签核的 I10 案例。

审批仅允许登记资产修订。M04 联合发布、后续回归和新智能体绑定需要独立办理。
"""

import json
import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.contracts import Action

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess

Hash = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
Revision = Annotated[int, Field(ge=1, lt=2**63, strict=True)]


def _hash(data: object) -> str:
    """使用无歧义的 JSON 序列化结果绑定审批和命令。

    拒绝非有限值，不保存原幂等键。
    """
    return sha256(
        json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    ).hexdigest()


class Item(BaseModel):
    """拒绝上游附加身份、能力和状态字段。

    域间传递的证据对象也需重新校验。
    """

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True, revalidate_instances="always"
    )

    def fingerprint(self) -> str:
        """为当前精确版本生成审批对象指纹。

        历史签核不能用于修改后的内容。
        """
        return _hash(self.model_dump(mode="json"))


class Propose(Item):
    """从反馈编号选择待脱敏案例。

    目标限定为已管理的 I10 资产和其预期版本。
    """

    feedback_id: UUID
    asset_id: UUID
    asset_revision: Revision


class Evaluate(Item):
    """引用 M26 的评价结果。

    客户端不能声明评价通过、样本数量或安全性。
    """

    expected_revision: Revision
    evaluation_id: UUID


class Decide(Item):
    """使用独立签核引用申请采纳或拒绝。

    实际结论、签核人和有效期由受信签核端提供。
    """

    expected_revision: Revision
    proof_id: UUID


class Source(Item):
    """受信反馈、原回答、纠错与脱敏版本的完整关联。

    从 STEP-121 的反馈读取，原文不进入案例或接口响应。
    """

    tenant_id: UUID
    project_id: UUID
    author_id: UUID
    request: Propose
    run_id: UUID
    result_id: UUID
    expected_revision: Revision
    correction_ref: UUID
    correction_digest: Hash
    category: Literal["wrong", "unsupported", "missing"]
    redacted_ref: UUID
    redacted_digest: Hash
    permission_ref: UUID
    origin_agent: UUID
    consumers: tuple[UUID, ...] = Field(min_length=1, max_length=64)
    share_grant: UUID | None = None
    asset_kind: Literal["I10"]


class Assessment(Item):
    """M26 返回与本次候选内容精确对应的评价。

    授权端须比对数据、判定规则、执行证据并拒绝过期版本。
    """

    evaluation_id: UUID
    candidate_digest: Hash
    evidence_digest: Hash
    covered_agents: tuple[UUID, ...] = Field(min_length=1, max_length=64)
    samples: int = Field(strict=True, ge=0)
    status: Literal["pass", "fail", "blocked", "not_run"]
    safety: Literal["pass", "fail", "not_run"]
    synthetic: bool = Field(strict=True)


class Decision(Item):
    """仅接收当前主体持有的可核验人工审批。

    签名覆盖原始候选和此次评价，两者变化均需重新签核。
    """

    proof_id: UUID
    reviewer: UUID
    subject_digest: Hash
    verdict: Literal["approve", "reject"]
    signed_at: AwareDatetime
    expires_at: AwareDatetime


class Adoption(Item):
    """由受权资产端口核实的 I10 输入和修订结果。

    幂等重放不能替换候选内容或提升公开范围。
    """

    asset_id: UUID
    revision_id: UUID
    card_ref: UUID
    card_digest: Hash
    decision_digest: Hash
    asset_kind: Literal["I10"]


class Candidate(Item):
    """PG 中保存的不可公开业务记录。

    在调用权威端口前只允许通过接收、评价及独立审批三个阶段。
    """

    candidate_id: UUID
    creator: UUID
    source: Source
    revision: Revision = 1
    assessment: Assessment | None = None
    decision: Decision | None = None
    adoption: Adoption | None = None

    def summary(self) -> "Receipt":
        """仅投影编号、当前状态和可供签核的内容指纹。

        接收和批准均不代表已经执行发布。
        """
        if self.decision:
            state = "accepted" if self.adoption else "rejected"
        elif self.assessment:
            state = "evaluated"
        else:
            state = "proposed"
        return Receipt.model_validate(
            dict(
                candidate_id=self.candidate_id,
                revision=self.revision,
                state=state,
                subject_digest=self.fingerprint(),
                asset_revision_id=self.adoption.revision_id if self.adoption else None,
            )
        )


class Receipt(Item):
    """供反馈端读取的最小状态。

    未返回原文、主体身份、脱敏正文或内部凭证。
    """

    candidate_id: UUID
    revision: Revision
    state: Literal["proposed", "evaluated", "accepted", "rejected"]
    subject_digest: Hash
    asset_revision_id: UUID | None = None


def _replay(current: Candidate, request: Propose | Evaluate | Decide, stored: object) -> Receipt:
    """依据复核过的候选还原原始命令的结果。

    后续评价或审批会推进候选版本。重放只返回该命令实际生成过的阶段，
    不信任回执中独立保存的状态、资产修订或摘要，也不重复登记资产。
    """
    original = Candidate(
        candidate_id=current.candidate_id, creator=current.creator, source=current.source
    )
    if isinstance(request, Propose):
        if request != original.source.request:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "提案来源与回执不符")
        historical = original
    elif isinstance(request, Evaluate):
        if current.assessment is None:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "评价命令缺少对应记录")
        historical = evaluate(original, request, current.assessment)
    else:
        if (
            request.expected_revision != 2
            or current.decision is None
            or current.decision.proof_id != request.proof_id
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "审批依据与回执不符")
        historical = current
    expected = historical.summary()
    try:
        receipt = Receipt.model_validate(stored)
    except ValueError as exc:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "命令回执格式无效") from exc
    if receipt != expected:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "命令回执与原始候选版本不符")
    return expected


def check_source(source: Source, request: Propose, tenant: UUID, project: UUID) -> None:
    """项目、目标和反馈来源均需吻合。

    不能直接采用纠错原文，跨智能体消费还须具有专门的共享授权。
    """
    if (
        source.request != request
        or source.tenant_id != tenant
        or source.project_id != project
        or source.correction_ref == source.redacted_ref
        or source.correction_digest == source.redacted_digest
        or len(set(source.consumers)) != len(source.consumers)
        or (set(source.consumers) != {source.origin_agent} and not source.share_grant)
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "来源、脱敏或共享范围不符合要求")


def evaluate(candidate: Candidate, request: Evaluate, outcome: Assessment) -> Candidate:
    """保存当前版本对应的评价记录，包括失败与未执行状态。

    未覆盖全部消费者的结果不能用于本次评价。
    """
    if (
        candidate.revision != 1
        or request.expected_revision != 1
        or candidate.assessment
        or candidate.decision
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "候选已评价或版本发生变化")
    outcome = Assessment.model_validate(outcome)
    if (
        request.evaluation_id != outcome.evaluation_id
        or outcome.candidate_digest != candidate.fingerprint()
        or sorted(outcome.covered_agents) != sorted(candidate.source.consumers)
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "评价对象与候选不一致")
    return candidate.model_copy(update={"revision": 2, "assessment": outcome})


def approve(
    candidate: Candidate, request: Decide, proof: Decision, reviewer: UUID, now: datetime
) -> bool:
    """先核验独立审批，再判断是否具备登记条件。

    失败的评价仍可被独立拒绝，测试样本和未执行的安全回归不能成为批准依据。
    """
    score = candidate.assessment
    if candidate.revision != 2 or request.expected_revision != 2 or not score or candidate.decision:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "候选阶段或版本错误")
    if (
        request.proof_id != proof.proof_id
        or proof.reviewer != reviewer
        or reviewer in {candidate.creator, candidate.source.author_id}
        or proof.subject_digest != candidate.fingerprint()
        or not proof.signed_at <= now < proof.expires_at
    ):
        raise DomainError(ErrorCode.APPROVAL_REQUIRED, "无效独立签核")
    if proof.verdict == "reject":
        return False
    if score.synthetic or score.status != "pass" or score.safety != "pass" or score.samples == 0:
        raise DomainError(ErrorCode.REVIEW_BLOCKED, "评价或安全回归不具备采纳条件")
    return True


@dataclass(frozen=True, slots=True)
class Ports:
    """组合根为当前已认证主体绑定的实时权限和证据读取端口。

    source 核验反馈、记忆、脱敏、共享与 I10 目标权限。adopt 必须在当前事务内以
    目标版本 CAS 创建修订，并在相同事务登记后续回归请求。任何失败均回滚。
    """

    transaction: Callable[[str, UUID, Action], AbstractContextManager[Connection]]
    source: Callable[[Connection, Propose, Action], Source]
    assessment: Callable[[Connection, UUID], Assessment]
    proof: Callable[[Connection, UUID], Decision]
    adopt: Callable[[Connection, Candidate, Decision], Adoption]


def workbench_source(
    correction: Callable[[Connection, UUID], dict[str, UUID | int | str]],
    enrich: Callable[[Connection, Propose, Action], Source],
) -> Callable[[Connection, Propose, Action], Source]:
    """对接工作台纠错与受权脱敏、共享及 I10 目标读取端。

    原反馈由 M06 读取。专业端只能补充权限、脱敏及目标引用，
    不得改变反馈作者、回答版本或纠错对象。
    """

    def resolve(conn: Connection, request: Propose, action: Action) -> Source:
        """在同一事务内复核反馈与专业资料的精确绑定。

        读取脱敏件可能耗时，交付前重查反馈权限，撤权则整体回滚。
        """
        original = correction(conn, request.feedback_id)
        source = Source.model_validate(enrich(conn, request, action))
        fields = source.model_dump()
        required = {
            "tenant_id",
            "project_id",
            "author_id",
            "run_id",
            "result_id",
            "expected_revision",
            "correction_ref",
            "category",
        }
        if (
            source.request != request
            or set(original) != required
            or any(fields[key] != value for key, value in original.items())
            or original != correction(conn, request.feedback_id)
        ):
            raise DomainError(ErrorCode.EVIDENCE_REVOKED, "纠错与经验依据不一致")
        return source

    return resolve


class Experiences:
    """在主体绑定的事务内执行经验候选操作。

    无法读取授权来源、评价、签核或资产时，不推断成功。
    """

    def __init__(self, access: "PgAccess", ports: Ports):
        """只接受可信凭据派生的项目和主体。

        不允许客户端选择其他租户或提交审批人身份。
        """
        if access.project_id is None:
            raise DomainError(ErrorCode.ACL_DENIED, "缺少项目")
        self._access = access
        self._ports = ports
        self._tenant = access.principal.tenant_id
        self._actor = access.principal.principal_id
        self._project = access.project_id
        self._params = {
            "tenant": self._tenant,
            "project": self._project,
            "actor": self._actor,
            "trace": access.trace_id,
        }

    def _source(self, conn: Connection, request: Propose, action: Action) -> Source:
        """每次重放也复查旧反馈和脱敏来源权限。

        不信任工作台调用时的历史认证。
        """
        current = Source.model_validate(self._ports.source(conn, request, action))
        check_source(current, request, self._tenant, self._project)
        return current

    def _load(self, conn: Connection, candidate_id: UUID, action: Action) -> Candidate:
        """按租户、项目和精确候选号读取并复核来源。

        再次消费时检测来源版本变化，撤权后不能返回旧幂等回执。
        """
        row = (
            conn.execute(
                text(
                    "SELECT revision,body FROM experience_candidate WHERE tenant_id=:tenant "
                    "AND project_id=:project AND id=:id FOR UPDATE"
                ),
                {**self._params, "id": candidate_id},
            )
            .mappings()
            .first()
        )
        if not row:
            raise DomainError(ErrorCode.ACL_DENIED, "候选不可见")
        item = Candidate.model_validate(row["body"])
        if (
            item.candidate_id != candidate_id
            or item.revision != row["revision"]
            or self._source(conn, item.source.request, action) != item.source
        ):
            raise DomainError(ErrorCode.EVIDENCE_REVOKED, "候选依据失效")
        self._verify_evidence(conn, item)
        return item

    def _verify_evidence(self, conn: Connection, item: Candidate) -> None:
        """逐阶段还原评价和审批对象，识别失效凭证或错绑修订。

        已采纳只代表历史命令执行过。每次交付状态或重放命令前，仍须
        从受信端读取当前评价和签核，不再次执行资产登记。
        """
        original = Candidate(
            candidate_id=item.candidate_id, creator=item.creator, source=item.source
        )
        score = item.assessment
        decision = item.decision
        if score is None:
            if item != original:
                raise DomainError(ErrorCode.EVIDENCE_REVOKED, "经验评价缺失")
            return
        if (
            self._ports.assessment(conn, score.evaluation_id) != score
            or score.candidate_digest != original.fingerprint()
            or sorted(score.covered_agents) != sorted(original.source.consumers)
        ):
            raise DomainError(ErrorCode.EVIDENCE_REVOKED, "经验评价已变化")
        assessed = original.model_copy(update={"revision": 2, "assessment": score})
        if decision is None:
            if item != assessed:
                raise DomainError(ErrorCode.EVIDENCE_REVOKED, "经验签核缺失")
            return
        # 读取者无需成为原审批人。独立性按审批记录中的签署者与原作者核验。
        if item.revision != 3 or self._ports.proof(conn, decision.proof_id) != decision:
            raise DomainError(ErrorCode.EVIDENCE_REVOKED, "经验签核已变更")
        try:
            accepted = approve(
                assessed,
                Decide(expected_revision=2, proof_id=decision.proof_id),
                decision,
                decision.reviewer,
                datetime.now(UTC),
            )
        except DomainError as exc:
            raise DomainError(ErrorCode.EVIDENCE_REVOKED, "经验签核依据已失效") from exc
        adopted = item.adoption
        if accepted != (adopted is not None) or (
            adopted
            and (
                adopted.asset_id != item.source.request.asset_id
                or adopted.card_ref != item.source.redacted_ref
                or adopted.card_digest != item.source.redacted_digest
                or adopted.decision_digest != decision.fingerprint()
            )
        ):
            raise DomainError(ErrorCode.EVIDENCE_REVOKED, "案例与原签核不一致")

    def get(self, candidate_id: UUID) -> Receipt:
        """返回当前可见候选的最小状态。

        读取时也实时更新重授权结论。
        """
        with self._ports.transaction("experience.get", candidate_id, Action.READ) as conn:
            self._access.authorize(conn, self._project, Action.READ, "1")
            return self._load(conn, candidate_id, Action.READ).summary()

    def apply(
        self, candidate_id: UUID | None, request: Propose | Evaluate | Decide, key: str
    ) -> Receipt:
        """串行化同一主体的命令，再以行锁与版本约束完成一次状态推进。

        审批结果与 I10 修订必须原子保存，拒绝签核不触发登记。
        """
        if not re.fullmatch(r"[!-~]{1,128}", key) or isinstance(request, Propose) != (
            candidate_id is None
        ):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "候选命令无效")
        action = Action.APPROVE if isinstance(request, Decide) else Action.WRITE
        op = f"experience.{type(request).__name__.lower()}"
        params = {
            **self._params,
            "op": op,
            "key": _hash(key),
            "request": _hash([str(candidate_id), request.model_dump(mode="json")]),
        }
        with self._ports.transaction(op, candidate_id or self._project, action) as conn:
            self._access.authorize(conn, self._project, action, "1")
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))"),
                {"scope": f"{self._tenant}/{self._project}/{self._actor}/{op}/{params['key']}"},
            )
            old = (
                conn.execute(
                    text(
                        "SELECT * FROM experience_command WHERE tenant_id=:tenant AND "
                        "project_id=:project AND actor_id=:actor "
                        "AND operation=:op AND key_digest=:key"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
            if old:
                if old["request_digest"] != params["request"] or (
                    candidate_id is not None and candidate_id != old["candidate_id"]
                ):
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "幂等命令冲突")
                loaded = self._load(conn, old["candidate_id"], action)
                return _replay(loaded, request, old["receipt"])
            if isinstance(request, Propose):
                source = self._source(conn, request, action)
                item = Candidate(candidate_id=uuid4(), creator=self._actor, source=source)
                inserted = conn.scalar(
                    text(
                        "INSERT INTO experience_candidate(id,tenant_id,project_id,"
                        "feedback_id,asset_id,actor_id,revision,body,trace_id) "
                        "VALUES(:id,:tenant,:project,:feedback,:asset,:actor,1,"
                        "CAST(:body AS jsonb),:trace) ON CONFLICT DO NOTHING RETURNING id"
                    ),
                    {
                        **params,
                        "id": item.candidate_id,
                        "feedback": request.feedback_id,
                        "asset": request.asset_id,
                        "body": item.model_dump_json(),
                    },
                )
                if not inserted:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "该反馈已有候选")
            elif candidate_id:
                current = self._load(conn, candidate_id, action)
                if request.expected_revision != current.revision:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "候选版本冲突")
                if isinstance(request, Evaluate):
                    outcome = Assessment.model_validate(
                        self._ports.assessment(conn, request.evaluation_id)
                    )
                    item = evaluate(current, request, outcome)
                else:
                    item = self._decide(conn, current, request)
                updated = conn.scalar(
                    text(
                        "UPDATE experience_candidate SET body=CAST(:body AS jsonb),"
                        "revision=revision+1, trace_id=:trace,updated_at=now() "
                        "WHERE tenant_id=:tenant AND "
                        "project_id=:project AND id=:id AND revision=:rev RETURNING revision"
                    ),
                    {
                        **params,
                        "id": candidate_id,
                        "body": item.model_dump_json(),
                        "rev": current.revision,
                    },
                )
                if updated != item.revision:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "候选并发冲突")
            else:
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "缺少候选编号")
            # 资产端口返回后再检查当前来源、权限和签核。失败由外层事务
            # 一并回滚候选变更、资产修订和命令回执。
            self._access.authorize(conn, self._project, action, "1")
            if self._source(conn, item.source.request, action) != item.source:
                raise DomainError(ErrorCode.EVIDENCE_REVOKED, "登记期间来源已变化")
            self._verify_evidence(conn, item)
            receipt = item.summary()
            conn.execute(
                text(
                    "INSERT INTO experience_command(tenant_id,project_id,actor_id,operation,"
                    "key_digest,request_digest,candidate_id,receipt,trace_id) "
                    "VALUES(:tenant,:project,"
                    ":actor,:op,:key,:request,:id,CAST(:receipt AS jsonb),:trace)"
                ),
                {**params, "id": item.candidate_id, "receipt": receipt.model_dump_json()},
            )
            return receipt

    def _decide(self, conn: Connection, current: Candidate, request: Decide) -> Candidate:
        """签核前复查评价是否仍然有效。

        只有经独立批准的脱敏内容可进入 I10，任何错误使同一事务失败。
        """
        score = current.assessment
        if not score or self._ports.assessment(conn, score.evaluation_id) != score:
            raise DomainError(ErrorCode.EVIDENCE_REVOKED, "评价结果不可用")
        proof = Decision.model_validate(self._ports.proof(conn, request.proof_id))
        adopted = None
        if approve(current, request, proof, self._actor, datetime.now(UTC)):
            adopted = Adoption.model_validate(self._ports.adopt(conn, current, proof))
            if (
                adopted.asset_id != current.source.request.asset_id
                or adopted.card_ref != current.source.redacted_ref
                or adopted.card_digest != current.source.redacted_digest
                or adopted.decision_digest != proof.fingerprint()
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "资产登记与签核不符")
        return current.model_copy(update={"revision": 3, "decision": proof, "adoption": adopted})
