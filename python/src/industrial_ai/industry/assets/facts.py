"""在同一授权事务中衔接获批的 I02、M22 事实快照和 I07 诊断方法。

只转换已核实的固定版本。题目选项、方法和适用范围由受信端口提供，
不从事实字面猜测业务分值，不为未知事实补零。
"""

from collections.abc import Callable
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import Field
from sqlalchemy import Connection

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.fact.contracts import DictionaryEntry, FactCandidate, Nature
from industrial_ai.engines.fact.metrics import FactSnapshot, snapshot_digest
from industrial_ai.engines.fact.service import DictionaryReader
from industrial_ai.engines.fact.snapshots import SnapshotService
from industrial_ai.industry.assets.cards import FactDictionary, Method, ReadCard, check_card
from industrial_ai.industry.assets.contracts import Data, Key
from industrial_ai.industry.assets.diagnosis import Answer, Diagnosis, Issue, Observations, Scope
from industrial_ai.industry.assets.service import AssetCatalog

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


class DictionaryRules(Data):
    """固定字典修订对应的已审来源规则。

    I02 的 required_evidence 是证据类别，不能简单把类别个数当作最少证据数。
    审核端须复核类别、适用对象、期间和行业后返回明确口径。
    """

    revision_id: UUID
    allowed: tuple[Nature, ...] = Field(min_length=1, max_length=5)
    minimum_evidence: int = Field(strict=True, ge=1, le=16)


def dictionary_reader(
    catalog: AssetCatalog,
    read: ReadCard,
    rules: Callable[[Connection, "PgAccess", FactCandidate], DictionaryRules],
) -> DictionaryReader:
    """将受信目录绑定到 FactService.dictionary 端口。

    M22 使用字典定义号和修订序号，M21 按修订编号定位。三者须同时一致。
    """

    def resolve(conn: Connection, access: "PgAccess", item: FactCandidate) -> DictionaryEntry:
        """重新核验当前发布、资产类型和精确修订。

        将字典的 string 映射为事实引擎的 text，其余类型与单位原样保留。
        """
        if (
            access is not catalog.access
            or conn.engine is not catalog.engine
            or not conn.in_transaction()
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "字典与事实服务未绑定同一授权事务")
        policy = DictionaryRules.model_validate(rules(conn, access, item))
        revision = catalog.resolve(conn, policy.revision_id)
        if (
            revision.asset_id != item.dictionary_id
            or revision.version != item.dictionary_revision
            or revision.revision_id != policy.revision_id
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "事实字典与批准修订不匹配")
        content = revision.content
        card = check_card(revision, read(conn, access, content.card_ref, content.card_digest))
        if not isinstance(card, FactDictionary):
            raise DomainError(ErrorCode.APPROVAL_REQUIRED, "未取得已批准的事实字典")
        return DictionaryEntry(
            dictionary_id=revision.asset_id,
            dictionary_revision=revision.version,
            attribute_key=card.attribute,
            subject_type=card.subject,
            value_type="text" if card.data_type == "string" else card.data_type,
            unit=card.unit,
            allowed=policy.allowed,
            minimum_evidence=policy.minimum_evidence,
        )

    return resolve


class FactAnswer(Data):
    """一道已审核问题绑定同一快照内的具体事实。

    选项由已授权问卷提供，不允许提交分数、现状字面或替换证据。
    """

    fact_id: UUID
    option: Key | None
    conflict: bool = Field(strict=True)


class Questionnaire(Data):
    """当前运行提交的问卷选择与问题清单。

    未作答的问题保留空缺。问题陈述及依据交给诊断引擎逐题检查。
    """

    answers: dict[Key, FactAnswer] = Field(max_length=128)
    issues: tuple[Issue, ...] = Field(max_length=128)


def _observations(scope: Scope, snapshot: FactSnapshot, selected: Questionnaire) -> Observations:
    """按事实号取值并保留证据，不允许按属性名猜测主体或统计期间。

    此适配器只处理基准期间与工厂或车间范围精确一致的直接事实。
    估计、未知值不充当已知现状，即使问卷选项已填写也不得计分。
    """
    selected = Questionnaire.model_validate(selected)
    if (
        snapshot.snapshot_id != scope.snapshot_id
        or snapshot.digest != scope.snapshot_digest
        or snapshot_digest(snapshot.facts) != snapshot.digest
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "问卷引用的事实快照不一致")
    facts = {row.fact_id: row.data for row in snapshot.facts}
    answers = {}
    for key, selection in selected.answers.items():
        fact = facts.get(selection.fact_id)
        if (
            fact is None
            or fact.key.scope_id != (scope.workshop_id or scope.factory_id)
            or fact.key.period_start != scope.period_start
            or fact.key.period_end != scope.period_end
        ):
            raise DomainError(ErrorCode.CITATION_INVALID, "问卷事实不属于指定快照、评估范围或期间")
        current = None if fact.nature in ("estimate", "unknown") else fact.value
        if current is not None and fact.unit:
            current = f"{current} {fact.unit}"
        answers[key] = Answer(
            option=selection.option if current is not None else None,
            conflict=selection.conflict,
            current=current,
            evidence=tuple(source.evidence_id for source in fact.evidence),
        )
    return Observations(answers=answers, issues=selected.issues)


def snapshot_diagnosis(
    catalog: AssetCatalog,
    read: ReadCard,
    snapshots: SnapshotService,
    questionnaire: Callable[[Connection, "PgAccess", Scope, Method], Questionnaire],
    signed: Callable[[Connection, "PgAccess", UUID, Scope, str], UUID | None],
) -> Diagnosis:
    """为诊断和 Planning.with_diagnosis 复用当前主体的受审事实快照。

    questionnaire 须核验本轮任务、企业归属、方法及提问与事实的适用关系。
    每次候选生成和送审都在原事务内回读 M22，禁止缓存旧授权或审批。
    """
    if snapshots.facts.access is not catalog.access or snapshots.facts.engine is not catalog.engine:
        raise DomainError(ErrorCode.ACL_DENIED, "诊断与快照服务未绑定同一项目身份")

    def current(conn: Connection, access: "PgAccess", scope: Scope, method: Method) -> Observations:
        """先读取受权运行中的选项，再查当前快照与原始依据。

        诊断模板和审批变化仍由 Diagnosis 在此端口返回后复查。
        """
        if (
            access is not catalog.access
            or conn.engine is not catalog.engine
            or not conn.in_transaction()
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "缺少同一目录的快照读取事务")
        selected = questionnaire(conn, access, scope, method)
        return _observations(scope, snapshots.read(conn, scope.snapshot_id), selected)

    return Diagnosis(catalog, read, current, signed)
