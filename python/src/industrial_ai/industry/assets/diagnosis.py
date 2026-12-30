"""智能工厂诊断问卷、问题清单及复算。

评分只从指定的受审 I07 方法读取。缺项、证据不足或冲突会阻止总体
等级。人工确认必须引用真实审批凭据和同一份可复核的结果摘要。
"""

from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from typing import TYPE_CHECKING, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator
from sqlalchemy import Connection

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.cards import Label, Method, ReadCard, load_card
from industrial_ai.industry.assets.contracts import Data, Digest, Key, Version, digest
from industrial_ai.industry.assets.service import AssetCatalog
from industrial_ai.platform.security.contracts import Action

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


class Scope(Data):
    """诊断的授权对象、统计期间和固定版本。

    工厂是必填范围，车间仅能进一步缩小范围。
    """

    enterprise_id: UUID
    factory_id: UUID
    workshop_id: UUID | None = None
    industry: Key
    period_start: date
    period_end: date
    method_revision: UUID
    snapshot_id: UUID
    snapshot_digest: Digest
    run_id: UUID
    revision: Version

    @model_validator(mode="after")
    def interval(self) -> Self:
        """检查基准期。

        不根据资料时间擅自推断评估口径。
        """
        if self.period_end < self.period_start:
            raise ValueError("诊断基准期无效")
        return self


class Answer(Data):
    """经授权快照及问卷共同解析的现状。

    登记的是证据标识，原件、单位、适用范围和冲突由 M22 复核。
    """

    option: Key | None
    evidence: tuple[UUID, ...] = Field(max_length=64)
    conflict: bool = Field(strict=True)
    current: Label | None


class Issue(Data):
    """从当前证据提出的问题与改进建议。

    原因和预期影响保留假设性质，不能提取为已有确认事实。
    """

    question: Key
    phenomenon: Label
    impact_hypothesis: Label
    cause_hypothesis: Label | None
    evidence: tuple[UUID, ...] = Field(min_length=1, max_length=64)
    suggestion: Label
    priority_basis: Label
    owner: UUID
    constraint: Label


class Observations(Data):
    """受信 M09 运行结果及 M22 已确认快照的受权投影。

    不允许客户端提交冲突状态、证据阈值或分数。
    """

    answers: dict[Key, Answer] = Field(max_length=128)
    issues: tuple[Issue, ...] = Field(max_length=128)


class Scored(Data):
    """单项评分和无法评估的具体原因。

    缺项不以零分参与汇总。
    """

    dimension: Key
    reason: Literal["scored", "missing", "conflict", "insufficient"]
    score: str | None


class Candidate(Data):
    """可复算的候选结果，无正式认证含义。

    分子及分母保留均值的精确表达。等级按十进制交叉相乘比较，
    避免某个四舍五入后的分数被用于抬高等级。
    """

    scope: Scope
    method_digest: Digest
    observed: Observations
    results: dict[Key, Scored]
    numerator: str | None
    denominator: Version | None
    grade: Key | None

    def fingerprint(self) -> str:
        """固定本次评估的全部输入和输出。

        现状、问题、方法、版本或证据变化均需重新确认。
        """
        return digest(self.model_dump(mode="json"))


def _score(scope: Scope, method: Method, observed: Observations) -> Candidate:
    """根据当前方法计算各项结果，不自行提供默认标准。

    调用者必须先用目录加载受审方法，并核对当前 M22 快照、主体和证据。
    """
    method = Method.model_validate(method)
    observed = Observations.model_validate(observed)
    if (
        method.demonstration
        or scope.industry not in method.industries
        or "diagnosis" not in method.scenarios
    ):
        raise DomainError(ErrorCode.APPROVAL_REQUIRED, "方法不适用")
    if observed.answers.keys() - method.questions.keys():
        raise DomainError(ErrorCode.VERSION_CONFLICT, "回答不属于问卷")
    results = {}
    values = []
    for key, q in method.questions.items():
        ans = observed.answers.get(key)
        if ans and (
            len(set(ans.evidence)) != len(ans.evidence)
            or (ans.option is not None and ans.option not in q.scores)
        ):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "问卷选项或证据无效")
        if ans and ans.conflict:
            item = Scored(dimension=q.dimension, reason="conflict", score=None)
        elif not ans or ans.option is None or ans.current is None:
            item = Scored(dimension=q.dimension, reason="missing", score=None)
        elif len(ans.evidence) < q.min_evidence:
            item = Scored(dimension=q.dimension, reason="insufficient", score=None)
        else:
            value = q.scores[ans.option]
            item = Scored(dimension=q.dimension, reason="scored", score=value)
            values.append(Decimal(value))
        results[key] = item
    for issue in observed.issues:
        answer = observed.answers.get(issue.question)
        if (
            not answer
            or results[issue.question].reason != "scored"
            or not set(issue.evidence).issubset(answer.evidence)
            or len(set(issue.evidence)) != len(issue.evidence)
        ):
            raise DomainError(ErrorCode.CITATION_INVALID, "问题清单缺少有效依据")
    numerator = None
    denominator = None
    grade = None
    if len(values) == len(results):
        # I07 字面最多 16 位整数与 8 位小数，最多 128 项。十进制精度
        # 足以完成求和和交叉相乘，且不依赖调用线程的默认精度。
        with localcontext() as ctx:
            ctx.prec = 40
            total = sum(values, Decimal(0))
            divisor = len(values) if method.aggregate == "mean" else 1
            eligible = [
                (Decimal(lower), key)
                for key, lower in method.grades.items()
                if total >= Decimal(lower) * divisor
            ]
            numerator = format(total, "f")
            denominator = divisor
            if eligible:
                grade = max(eligible)[1]
    return Candidate(
        scope=scope,
        method_digest=digest(method.model_dump(mode="json")),
        observed=observed,
        results=results,
        numerator=numerator,
        denominator=denominator,
        grade=grade,
    )


@dataclass(frozen=True, slots=True)
class Diagnosis:
    """按受信授权上下文生成候选与读取人工确认。

    read_current 需检查 M09 运行已提交，校验范围、方法、M22 快照摘要、
    原件身份与撤销状态，并将不在证据范围的选项标记为缺失。
    """

    catalog: AssetCatalog
    read: ReadCard
    read_current: Callable[[Connection, "PgAccess", Scope, Method], Observations]
    signed: Callable[[Connection, "PgAccess", UUID, Scope, Digest], UUID | None]

    def _project(self, conn: Connection, scope: Scope) -> Candidate:
        """在同一授权事务内复核真实发布与现状。

        真实业务方法不可由问卷请求替代。
        """
        c = self.catalog
        c.access.authorize(conn, scope.factory_id, Action.READ, "1")
        card = load_card(conn, c, scope.method_revision, self.read)
        if not isinstance(card, Method):
            raise DomainError(ErrorCode.APPROVAL_REQUIRED, "方案缺少已批准方法")
        inputs = self.read_current(conn, c.access, scope, card.model_copy(deep=True))
        # 读取事实快照时可能发生方法撤签或工厂访问权收回。
        # 只允许按同一已核验的原始方法生成候选。
        if load_card(conn, c, scope.method_revision, self.read) != card:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "诊断方法已变化")
        c.access.authorize(conn, scope.factory_id, Action.READ, "1")
        return _score(scope, card, inputs)

    def candidate(self, scope: Scope) -> Candidate:
        """只输出评分候选。

        运行状态和业务事实仍由 M09 与 M22 管理。
        """
        with self.catalog.transaction("diagnosis.read", scope.run_id) as conn:
            return self._project(conn, scope)

    def confirmed(
        self, scope: Scope, expected: Digest, decision: UUID, *, conn: Connection | None = None
    ) -> tuple[Candidate, UUID]:
        """验证已完成人工确认的候选，返回实际确认人。

        仅消费由权威端核实的真实决定，不创建确认记录、不补造等级。
        规划端可传入当前目录事务，沿用原会话的授权锁与快照。
        """
        scope = Scope.model_validate(scope)
        catalog = self.catalog
        if conn is not None:
            # 传入事务须来自同一目录，规划写权限不能代表诊断读取权限。
            if conn.engine is not catalog.engine or not conn.in_transaction():
                raise DomainError(ErrorCode.ACL_DENIED, "缺少同一目录的诊断读取事务")
            catalog.access.authorize(conn, catalog.project, Action.READ, "1")
        with (
            catalog.transaction("diagnosis.confirmed", scope.run_id)
            if conn is None
            else nullcontext(conn)
        ) as active:
            item = self._project(active, scope)
            if item.fingerprint() != expected:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "诊断候选已变化")
            signer = self.signed(active, catalog.access, decision, scope, expected)
            if not isinstance(signer, UUID) or not signer.int:
                raise DomainError(ErrorCode.APPROVAL_REQUIRED, "须有独立人工确认")
            # 签核端可能跨越一次资料撤回或重新确认。复读同一范围的完整证据，
            # 仅比较分数会遗漏结论相同但依据不同的情形。
            current = self._project(active, scope)
            if current.fingerprint() != expected:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "签核期间诊断依据已变化")
            # 重新汇总证据期间签核可能撤回或换人，原有确认不得继续使用。
            if self.signed(active, catalog.access, decision, scope, expected) != signer:
                raise DomainError(ErrorCode.APPROVAL_REQUIRED, "诊断签核已撤销或变更")
            if conn is not None:
                catalog.access.authorize(active, catalog.project, Action.READ, "1")
            return current, signer
