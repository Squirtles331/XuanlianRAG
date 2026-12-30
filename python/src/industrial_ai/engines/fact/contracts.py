"""M22 语义键、字典定义与证据提取合同。

所有来源保留原始精度与单位。系统不会根据缺项补零、补否或推断未提供的值。
"""

import json
import re
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.context.quantities import require_quote_boundaries

type Nature = Literal["observed", "declared", "computed", "estimate", "unknown"]
type Kind = Literal["decimal", "date", "text", "boolean"]
type Status = Literal["pending", "confirmed", "rejected", "superseded", "revoked"]
Tag = Annotated[str, Field(strict=True, pattern=r"^[\p{L}\p{N}_.-]{1,64}$")]
Unit = Annotated[str, Field(strict=True, pattern=r"^[^\s\p{C}]{1,32}$")]
Digest = Annotated[str, Field(strict=True, pattern="^[0-9a-f]{64}$")]
Positive = Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]


def digest(payload: dict[str, Any]) -> str:
    """按固定键序生成内容身份。

    所有业务类型由合同先转换为可逆 JSON，禁止依赖对象展示字符串。
    """
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(encoded.encode()).hexdigest()


class Data(BaseModel):
    """冻结业务合同，拒绝附加身份与流程控制参数。

    信任边界重复验证，异常不显示用户原文。
    """

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        hide_input_in_errors=True,
        revalidate_instances="always",
        allow_inf_nan=False,
    )


class SemanticKey(Data):
    """主体、属性、统计范围和闭区间日期定义一项业务事实。

    字典修订和计量单位不用于逃避同键冲突检查。
    """

    subject_id: UUID
    subject_type: Tag
    attribute_key: Tag
    scope_id: UUID
    period_start: date
    period_end: date

    @model_validator(mode="after")
    def bounds(self) -> Self:
        """拒绝倒置区间。

        单日记录允许起止日相同。
        """
        if self.period_start > self.period_end:
            raise ValueError("事实期间倒置")
        return self


class DictionaryEntry(Data):
    """由受信 I02 资产按精确修订返回的字典项。

    实际批准状态与企业口径由读取端在当前事务检查。
    """

    dictionary_id: UUID
    dictionary_revision: Positive
    attribute_key: Tag
    subject_type: Tag
    value_type: Kind
    unit: Unit | None = None
    allowed: tuple[Nature, ...] = Field(min_length=1)
    minimum_evidence: int = Field(default=1, ge=1, le=16, strict=True)


class Evidence(Data):
    """只接受已经核准的片段身份和连续字符范围。

    真实页、字段和单元格通过原始登记号解析，模型不能填入新的原始坐标。
    """

    evidence_id: UUID
    document_id: UUID
    version_id: UUID
    chunk_id: UUID
    content_hash: Digest
    start: int = Field(ge=0, lt=8192, strict=True)
    end: int = Field(gt=0, le=8192, strict=True)

    def quote(self, body: str) -> str:
        """核对已回查原版的完整片段和字符区间。

        先在完整原文中校验量值边界，再提取字面，避免截取局部后失去上下文。
        """
        if (
            type(body) is not str
            or not self.start < self.end <= len(body) <= 8192
            or not body[self.start : self.end].strip()
            or sha256(body.encode()).hexdigest() != self.content_hash
        ):
            raise DomainError(ErrorCode.CITATION_INVALID, "事实证据与原版不符")
        require_quote_boundaries(body, self.start, self.end)
        return body[self.start : self.end]


class Claim(Data):
    """待提取的结构化建议，只引用上游本次实际入选的证据。

    数值使用普通十进制字面，日期使用完整公历日期。未知值只能用 null。
    """

    key: SemanticKey
    dictionary_id: UUID
    dictionary_revision: Positive
    value_type: Kind
    nature: Nature
    value: str | None = Field(default=None, strict=True, min_length=1, max_length=2048, repr=False)
    unit: Unit | None = None
    source_time: AwareDatetime
    valid_to: AwareDatetime

    @model_validator(mode="after")
    def typed(self) -> Self:
        """禁止布尔、空文本、非有限数和丢失精度的隐式类型转换。

        空缺与未知必须显式区分。估计值即使被确认也保留估计属性。
        """
        if self.source_time >= self.valid_to or (self.nature == "unknown") != (self.value is None):
            raise ValueError("事实值或有效期不合法")
        if self.value_type != "decimal" and self.unit is not None:
            raise ValueError("单位只适用于数值事实")
        v = self.value
        if v is not None:
            if not v.strip() or not v.isprintable() or v != v.strip():
                raise ValueError("事实字面无效")
            if self.value_type == "decimal" and not re.fullmatch(
                r"-?(?:0|[1-9][0-9]{0,31})(?:\.[0-9]{1,18})?", v
            ):
                raise ValueError("数值字面无效")
            if self.value_type == "date" and date.fromisoformat(v).isoformat() != v:
                raise ValueError("日期无效")
            if self.value_type == "boolean" and v not in ("true", "false"):
                raise ValueError("布尔字面无效")
        return self


class FactCandidate(Claim):
    """证据绑定的候选，身份及作者由当前事务分配。

    只有人工决定命令可生成确认版本，候选本身不能携带确认字段。
    """

    evidence: tuple[Evidence, ...] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def unique_sources(self) -> Self:
        """同一来源不能靠重复证据编号或位置虚增支持数量。

        固定排序避免同源不同次序形成新的候选。
        """
        keys = tuple(e.evidence_id for e in self.evidence)
        locations = {
            (e.document_id, e.version_id, e.chunk_id, e.start, e.end) for e in self.evidence
        }
        if (
            tuple(sorted(set(keys))) != keys
            or len(locations) != len(keys)
            or any(e.start >= e.end for e in self.evidence)
        ):
            raise ValueError("事实证据未唯一登记或位置无效")
        return self

    @classmethod
    def extract(
        cls, claim: Claim, references: tuple[UUID, ...], registered: dict[UUID, Evidence]
    ) -> Self:
        """从受权批次解析模型提供的编号，禁止模型自建原件标识。

        字典、原始位置和实际字面在提交及审批时还须复核。
        """
        if (
            not references
            or len(references) > 16
            or any(
                key not in registered or registered[key].evidence_id != key for key in references
            )
        ):
            raise DomainError(ErrorCode.CITATION_INVALID, "未登记的候选来源")
        return cls.model_validate(
            {
                **Claim.model_validate(claim).model_dump(),
                "evidence": tuple(registered[key] for key in sorted(references)),
            }
        )

    def require_dictionary(self, definition: DictionaryEntry, now: datetime) -> None:
        """当前字典、单位和证据数量必须与业务声明一致。

        版本更换后必须按对应旧版的实际批准状态复核，不能静默改用新版。
        """
        if not self.source_time <= now < self.valid_to:
            raise DomainError(ErrorCode.REVOKED, "事实不在有效期")
        if (
            definition.dictionary_id != self.dictionary_id
            or definition.dictionary_revision != self.dictionary_revision
            or definition.attribute_key != self.key.attribute_key
            or definition.subject_type != self.key.subject_type
            or definition.value_type != self.value_type
            or self.unit != definition.unit
            or self.nature not in definition.allowed
            or len(self.evidence) < definition.minimum_evidence
        ):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "事实与已批准字典不一致")

    def conflicts(self, other: "FactCandidate") -> bool:
        """按同一语义键判断值、单位、性质或字典口径差异。

        保留原始精度和所有来源，比较时只消除十进制末尾零的影响。
        """
        if self.key != other.key:
            return False

        def normalized(c: FactCandidate) -> tuple[Any, ...]:
            """保留未知和估算性质，不做未经授权的单位换算。

            仅在数值类型且非空时转换十进制。
            """
            numeric = c.value_type == "decimal" and c.value is not None
            return (
                c.dictionary_id,
                c.dictionary_revision,
                c.nature,
                c.unit,
                c.value_type,
                Decimal(c.value) if numeric and c.value is not None else c.value,
            )

        return normalized(self) != normalized(other)

    @property
    def fingerprint(self) -> str:
        """按字典、事实及来源定位做同源去重。

        不同证据 ID 指向完全相同的原版坐标时仍属于同一来源。
        """
        payload = self.model_dump(mode="json")
        payload["evidence"] = sorted(
            digest(e.model_dump(mode="json", exclude={"evidence_id"})) for e in self.evidence
        )
        return digest(payload)


class FactDecision(Data):
    """人工决策只针对用户看到的并发序号和明确竞争集合。

    决定号必须与批准端记录的主体、内容及完整冲突集合一致。
    """

    action: Literal["confirm", "reject", "revoke"]
    expected_generation: Positive
    decision_id: UUID
    resolve: tuple[UUID, ...] = Field(default=(), max_length=100)

    def require_resolution(self, actual: set[UUID]) -> None:
        """禁止省略冲突或把其他事实的竞争方带入命令。

        驳回和撤销不会自动确认或替换其他值。
        """
        required = actual if self.action == "confirm" else set()
        if set(self.resolve) != required or len(self.resolve) != len(required):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "冲突集合已变化")


class FactRevision(Data):
    """主库已确认且复核通过的稳定版本。

    快照消费必须重新确认它还是当前版本。
    """

    fact_id: UUID
    revision: Positive
    candidate_id: UUID
    data: FactCandidate
    confirmed_by: UUID
    confirmed_at: AwareDatetime
    decision_id: UUID


class ConflictSet(Data):
    """一条候选与其尚未解决的对手。

    仅交付同一项目内已取得读取权的来源。
    """

    fact_id: UUID
    candidate_id: UUID
    generation: Positive
    competing: tuple[UUID, ...]


class CandidateView(ConflictSet):
    """列表中的候选详情和业务性质。

    候选状态与事实版本分别展示。
    """

    status: Status
    data: FactCandidate
    author: UUID


class Receipt(Data):
    """命令产生的最小历史标识。

    读取实时内容须另行授权。
    """

    fact_id: UUID
    candidate_id: UUID
    generation: Positive
    revision: int = Field(ge=0, strict=True)
    status: Status
