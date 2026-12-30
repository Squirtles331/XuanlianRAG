"""M21 工业资产卡的受限数据和签核校验。

内容通过原有受控对象存储读取。提交 JSON 不会生成审批凭证、执行公式或
写入经验。仅在签核端口、原始资料及全部引用仍有效时返回可用业务卡。
"""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, Field, TypeAdapter, model_validator
from sqlalchemy import Connection

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.contracts import (
    AssetRevision,
    Data,
    Digest,
    Key,
    Resource,
    digest,
    revision_digest,
)
from industrial_ai.runtime.agent_runtime.schema import check_text

if TYPE_CHECKING:
    from industrial_ai.industry.assets.service import AssetCatalog
    from industrial_ai.platform.security.pg_access import PgAccess


def _safe(value: str) -> str:
    """保留原有业务描述，不将其解释为代码。

    拒绝空白、控制字符和明显凭据。
    """
    if value.strip() != value or not value.isprintable():
        raise ValueError("资产描述无效")
    return check_text(value)


Label = Annotated[str, Field(strict=True, min_length=1, max_length=1024), AfterValidator(_safe)]
Keys = Annotated[tuple[Key, ...], Field(min_length=1, max_length=128)]
MaterialKind = Literal["diagnosis", "construction", "transformation", "application", "presales"]
Number = Annotated[str, Field(strict=True, pattern=r"^-?(?:0|[1-9]\d{0,15})(?:\.\d{1,8})?$")]


class Card(Data):
    """所有专业卡必须声明业务语义及适用范围。

    演示材料可以单独解析，永远不能进入可供正式使用的目录。
    """

    asset_key: Key
    industries: Keys
    scenarios: Keys
    demonstration: bool = Field(default=False, strict=True)


class Term(Card):
    """I01 术语所属行业的名称、别名和明确定义。

    不基于别名自动覆盖其他工厂的同名术语。
    """

    kind: Literal["I01"]
    name: Label
    aliases: tuple[Label, ...] = Field(max_length=64)
    definition: Label


class FactDictionary(Card):
    """I02 事实候选的专业口径。

    无数值单位时要显式声明无量纲，冲突不能自动确认。
    """

    kind: Literal["I02"]
    subject: Key
    attribute: Key
    data_type: Literal["decimal", "string", "date", "boolean"]
    unit: Label | None
    period: Label
    required_evidence: Keys
    critical: bool = Field(strict=True)
    conflict_rule: Literal["retain", "manual"]

    @model_validator(mode="after")
    def require_unit(self) -> Self:
        """数值口径须提供量纲说明。

        文本和日期可以无单位。
        """
        if self.data_type == "decimal" and not self.unit:
            raise ValueError("数值口径缺少单位")
        return self


class Formula(Card):
    """I03 指标公式只引用受审求值器及明确的单位。

    缺数、分母为零及范围不符由 M22 判定不可计算。
    """

    kind: Literal["I03"]
    formula_key: Key
    input_units: dict[Key, Label] = Field(min_length=1, max_length=64)
    output_unit: Label
    denominator_rule: Literal["positive", "nonzero", "none"]
    period: Label
    precision: int = Field(strict=True, ge=0, le=16)


class Rule(Card):
    """I04 采用封闭比较和动作集合描述业务规则。

    所有表达式均为固定字段比较，不含脚本或任意调用。
    """

    kind: Literal["I04"]
    field: Key
    comparison: Literal["eq", "gt", "ge", "lt", "le", "missing"]
    operand: Number | None
    action: Literal["flag", "request_review", "require_evidence"]
    severity: Literal["info", "warning", "blocking"]
    evidence: Keys
    owner: UUID

    @model_validator(mode="after")
    def effect(self) -> Self:
        """缺失判断只能使用空操作数。

        不允许把缺失值补作数值零。
        """
        if (self.comparison == "missing") != (self.operand is None):
            raise ValueError("规则操作数无效")
        return self


class SkillCard(Card):
    """I05 引用 M19 发布的业务方法。

    只声明适用条件和合同摘要，不嵌入执行器。
    """

    kind: Literal["I05"]
    ref: Resource
    conditions: Label
    input_digest: Digest
    output_digest: Digest
    risk: Key
    evaluation_ref: UUID


class ToolCard(Card):
    """I06 引用受审 M20 操作。

    P0 仅声明读取或内部候选写入，未知动作必须对账。
    """

    kind: Literal["I06"]
    ref: Resource
    permissions: Keys
    risk: Literal["read", "candidate_write"]
    recovery: Literal["reconcile"]


class Question(Data):
    """I07 的一项经审核问题。

    选项得分和证据门槛必须来自实际授权的方法。
    """

    dimension: Key
    text: Label
    scores: dict[Key, Number] = Field(min_length=1, max_length=64)
    min_evidence: int = Field(strict=True, ge=1, le=64)


class Method(Card):
    """I07 诊断问卷、计分、汇总和等级下限。

    只能使用真实批准人的方法，未登记任何缺省企业等级。
    """

    kind: Literal["I07"]
    questions: dict[Key, Question] = Field(min_length=1, max_length=128)
    aggregate: Literal["sum", "mean"]
    grades: dict[Key, Number] = Field(min_length=1, max_length=32)
    approver: UUID

    @model_validator(mode="after")
    def bounds(self) -> Self:
        """相同下限不得对应不同等级。

        以十进制比较，保持专业口径。
        """
        if len({Decimal(v) for v in self.grades.values()}) != len(self.grades):
            raise ValueError("等级区间冲突")
        return self


class Template(Card):
    """I08 五类正式材料的章节与格式。

    授权版本须另行绑定签核，不能根据类型自动生成企业模板。
    """

    kind: Literal["I08"]
    material_type: MaterialKind
    sections: Keys
    required_facts: Keys
    layout: Key
    formats: tuple[Literal["md", "docx"], ...] = Field(min_length=1, max_length=2)

    @model_validator(mode="after")
    def unique(self) -> Self:
        """同一模板不得出现多份同名章节。

        避免局部修订误改其他章节。
        """
        for values in (self.sections, self.required_facts, self.formats):
            if len(values) != len(set(values)):
                raise ValueError("模板配置重复")
        return self


class ReviewRule(Card):
    """I09 人工审核所依据的固定规则。

    规则仅能增加限制，不取代中央审核门禁。
    """

    kind: Literal["I09"]
    grade: Key
    trigger: Key
    location: Key
    blocking: bool = Field(strict=True)
    required_signer: Key


class Case(Card):
    """I10 受控案例引用。

    使用前必须复核原始授权、脱敏证明及证据可见范围。
    """

    kind: Literal["I10"]
    authorization_ref: UUID
    redaction_ref: UUID
    evidence: tuple[UUID, ...] = Field(min_length=1, max_length=64)


class Dataset(Card):
    """I11 已标注、复核并按客户或资料族分组的评测集。

    标签和评测结果仍由 M26 保管。
    """

    kind: Literal["I11"]
    ref: Resource
    license_ref: UUID
    annotation_ref: UUID
    review_ref: UUID
    grouping: Literal["customer", "document_family"]
    holdout_ref: UUID


class Strategy(Card):
    """I12 限定智能体的受审优化策略。

    仅允许固定资源变更，禁用通过局部设置修改权限、审批和安全预算。
    """

    kind: Literal["I12"]
    agent_id: UUID
    base_profile: Resource
    changes: tuple[Resource, ...] = Field(min_length=1, max_length=32)
    evaluation_ref: UUID
    rollback: Resource

    @model_validator(mode="after")
    def allowed(self) -> Self:
        """限制策略类别和可回退的版本关系。

        回退必须与原始画像同属一个资源。
        """
        if (
            self.base_profile.kind not in ("retrieval_profile", "model_profile", "context_profile")
            or self.rollback.kind != self.base_profile.kind
            or self.rollback.resource_key != self.base_profile.resource_key
            or any(r.kind in ("tool", "dataset") for r in self.changes)
            or len({(r.kind, r.resource_key) for r in self.changes}) != len(self.changes)
        ):
            raise ValueError("策略超出变更范围")
        return self


type IndustrialCard = (
    Term
    | FactDictionary
    | Formula
    | Rule
    | SkillCard
    | ToolCard
    | Method
    | Template
    | ReviewRule
    | Case
    | Dataset
    | Strategy
)
_CARD: TypeAdapter[IndustrialCard] = TypeAdapter(
    Annotated[
        Term
        | FactDictionary
        | Formula
        | Rule
        | SkillCard
        | ToolCard
        | Method
        | Template
        | ReviewRule
        | Case
        | Dataset
        | Strategy,
        Field(discriminator="kind"),
    ]
)


def check_card(item: AssetRevision, body: dict[str, Any] | IndustrialCard) -> IndustrialCard:
    """核对规范摘要、类型、语义键和跨模块引用。

    资源依赖必须来自同一发布清单。策略的旧版回退目标由专业审核端复核，
    不把同名旧版和新版绑定为同一个生效资源。
    """
    try:
        # 端口可能返回通过复制更新的对象。重新校验来源等必填字段，并用完整
        # 修订核对摘要，避免替换来源或作用域后继续使用旧签核。
        item = AssetRevision.model_validate(item)
        expected = revision_digest(item.asset, item.version, item.content)
        card = _CARD.validate_python(body)
        checksum = digest(card.model_dump(mode="json"))
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "资产卡结构无效") from None
    if (
        item.digest != expected
        or item.content.card_digest != checksum
        or card.kind != item.kind
        or card.asset_key != item.asset.asset_key
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "资产卡版本不一致")
    if card.demonstration:
        raise DomainError(ErrorCode.APPROVAL_REQUIRED, "演示卡禁止正式使用")
    if isinstance(card, (SkillCard, ToolCard, Dataset)):
        required = {"I05": "skill", "I06": "tool", "I11": "dataset"}[card.kind]
        if card.ref.kind != required or card.ref not in item.content.resources:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "未绑定业务引用")
    if isinstance(card, Strategy) and (
        item.asset.scope_kind != "agent"
        or item.asset.scope_id != card.agent_id
        or any(r not in item.content.resources for r in card.changes)
    ):
        raise DomainError(ErrorCode.ACL_DENIED, "策略范围或发布不一致")
    return card


class ReviewProof(Data):
    """由真实审核端口读取的签核证明，不能由 HTTP 请求体声明。

    签核须绑定修订、来源和作用域完整摘要，当前仍未过期或被撤销。
    """

    tenant_id: UUID
    revision_id: UUID
    revision_digest: Digest
    decision_ref: UUID
    signer: UUID
    expires_at: AwareDatetime
    decision: Literal["approved", "rejected", "revoked"]


type ReadCard = Callable[[Connection, "PgAccess", UUID, str], dict[str, Any]]
type ReadProof = Callable[[Connection, "PgAccess", AssetRevision, IndustrialCard], ReviewProof]


def require_approval(item: AssetRevision, card: IndustrialCard, proof: ReviewProof) -> None:
    """拒绝跨资产复用旧批准或用单一身份替代专业签核。

    读取端另外负责验签、岗位、人审独立性、案例许可和所有外部依赖。
    """
    # 单独调用审批函数也必须绑定实卡。签核端口读取期间可能有可变嵌套字段
    # 被改动，不能把调用前的摘要检查沿用到当前判断。
    card = check_card(item, card)
    try:
        proof = ReviewProof.model_validate(proof)
    except ValueError:
        raise DomainError(ErrorCode.APPROVAL_REQUIRED, "资产签核凭证无效") from None
    if (
        proof.tenant_id != item.asset.tenant_id
        or proof.revision_id != item.revision_id
        or proof.revision_digest != item.digest
        or proof.decision != "approved"
        or proof.expires_at <= datetime.now(UTC)
        or (isinstance(card, Method) and card.approver != proof.signer)
    ):
        raise DomainError(ErrorCode.APPROVAL_REQUIRED, "无有效资产签核")


def reviewer(
    read: ReadCard, authority: ReadProof
) -> Callable[[Connection, "PgAccess", AssetRevision], bool]:
    """创建可供 AssetPorts.review 直接绑定的审批器。

    执行发布和每次回读都使用同一核验逻辑，不缓存审批结果。
    """

    def verify(conn: Connection, access: "PgAccess", item: AssetRevision) -> bool:
        """在当前事务读取真实内容，交由权威签核和依据端口确认。

        任一缺失都禁止生成可发布清单。
        """
        card = check_card(item, read(conn, access, item.content.card_ref, item.content.card_digest))
        require_approval(item, card, authority(conn, access, item, card))
        return True

    return verify


def load_card(
    conn: Connection, catalog: "AssetCatalog", revision_id: UUID, read: ReadCard
) -> IndustrialCard:
    """读取通过实时授权、清单及专业审查的固定业务卡。

    仅在调用方事务中使用。再次核对卡摘要以避免对象存储替换。
    """
    item = catalog.resolve(conn, revision_id)
    return check_card(
        item, read(conn, catalog.access, item.content.card_ref, item.content.card_digest)
    )
