"""候选、确认和生效记忆的类型边界。

业务正文只使用版本化对象引用。标签、规则、主体与可见范围不可由模型自由构造。
"""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from industrial_ai.contracts.errors import DomainError, ErrorCode

type MemoryKind = Literal["session", "project", "preference", "long_term"]
type MemoryState = Literal["active", "disabled", "deleted"]
Purpose = Annotated[
    str, Field(strict=True, min_length=1, max_length=64, pattern=r"^[\p{L}\p{N}_.-]+$")
]
Digest = Annotated[str, Field(strict=True, pattern=r"^[a-f0-9]{64}$")]
Number = Annotated[int, Field(strict=True, ge=0, le=9223372036854775807)]


class _Data(BaseModel):
    """只接受固定字段，拒绝请求携带身份、脚本、原文和审批状态。

    服务边界再次验证数据对象，避免直接构造或替换字段绕开约束。
    """

    model_config = ConfigDict(
        frozen=True, extra="forbid", revalidate_instances="always", hide_input_in_errors=True
    )


class MemoryScope(_Data):
    """选择当前主体、项目内一个私有智能体的用途。

    会话记忆必须有真实会话标识，其他种类不能借会话参数改变隔离键。
    """

    agent_id: UUID
    purpose: Purpose
    kind: MemoryKind
    session_id: UUID | None = None

    @model_validator(mode="after")
    def bind_session(self) -> Self:
        """短期记忆的作用域须精确到会话。

        其余类型不共享会话空间。
        """
        if (self.kind == "session") != (self.session_id is not None):
            raise ValueError("记忆种类和会话不匹配")
        return self


class MemoryValue(_Data):
    """记录已登记字段的来源和内容对象，禁止在 PG 保存客户原文。

    置信度按十进制字符串传输，未知不等于零。时间为不可续期的绝对截止点。
    """

    rule: Literal["fact", "preference", "experience"]
    source_ref: UUID
    source_hash: Digest
    value_ref: UUID
    value_hash: Digest
    confidence: Annotated[str, Field(pattern=r"^(?:0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?)$")]
    valid_to: AwareDatetime

    def require_live(self, scope: MemoryScope, now: datetime) -> None:
        """按主库时间拒绝过期及与用途不符的提取。

        偏好和长期经验不得用一条事实描述自动推断。
        """
        if now >= self.valid_to:
            raise DomainError(ErrorCode.REVOKED, "记忆已过期")
        required = {"preference": "preference", "long_term": "experience"}.get(scope.kind)
        if required is not None and required != self.rule:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "来源规则与记忆用途不匹配")


class SourceField(_Data):
    """经来源端完成字段分离和受控登记后的可提取项。

    只有用户明示偏好、事实字段和经验条目可映射为候选。调试数据和自由回答
    没有对应类型，不能直接写入记忆。
    """

    field_id: UUID
    origin: Literal["explicit_preference", "fact_field", "experience_entry"]
    value_ref: UUID
    value_hash: Digest
    confidence: Annotated[str, Field(pattern=r"^(?:0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?)$")]


class SourceFields(_Data):
    """来源修订、保留上限与可提取字段绑定。

    上游只提供经批准的结构化引用，不要求 M18 获取整份正文。
    """

    source_ref: UUID
    source_hash: Digest
    retain_until: AwareDatetime
    fields: tuple[SourceField, ...] = Field(min_length=1, max_length=256)


class Proposal(_Data):
    """受信处理进程提供已按业务规则提取的单个字段。

    来源端口须逐字段核对已注册的语义键和绑定，不接收模型的确认指令。
    """

    scope: MemoryScope
    field_id: UUID
    value: MemoryValue

    @classmethod
    def from_source(
        cls, source: SourceFields, scope: MemoryScope, field_id: UUID, requested_until: datetime
    ) -> Self:
        """按字段标识唯一提取，并取来源保留上限和请求有效期中的较短者。

        同一修订内的重复字段须回到来源端消歧，禁止采用第一条覆盖其他值。
        接下来的服务事务仍需核实真实来源、可记忆性与当前授权。
        """
        source = SourceFields.model_validate(source)
        selected = [item for item in source.fields if item.field_id == field_id]
        if len(selected) != 1 or requested_until.utcoffset() is None:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "提取字段不唯一或有效期不明确")
        item = selected[0]
        rules: dict[str, Literal["fact", "preference", "experience"]] = {
            "explicit_preference": "preference",
            "fact_field": "fact",
            "experience_entry": "experience",
        }
        value = MemoryValue(
            rule=rules[item.origin],
            source_ref=source.source_ref,
            source_hash=source.source_hash,
            value_ref=item.value_ref,
            value_hash=item.value_hash,
            confidence=item.confidence,
            valid_to=min(source.retain_until, requested_until),
        )
        return cls(scope=scope, field_id=field_id, value=value)


class Decision(_Data):
    """审查人明确选择采纳候选、合并到现有版本或结束候选。

    合并表示选择这条候选替代指定版的值。不会拼接正文，也不会自动驳回同键其他值。
    """

    expected_revision: Number
    action: Literal["confirm", "merge", "reject", "withdraw"]

    def require_current(self, current: int, conflict: bool) -> None:
        """复核用户看到的版本与竞争情况。

        首次写入也可能有竞争候选，出现竞争时必须显式选择合并。
        """
        if self.expected_revision != current:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "请重新读取记忆版本")
        if self.action in {"confirm", "merge"} and (self.action == "merge") != conflict:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "请重新核对竞争版本和候选")


class Correction(_Data):
    """更正必须重新提供可验证的来源与内容，停用不接收新正文。

    旧版本保留，更正不得借停用命令静默替换内容。
    """

    expected_revision: Number
    action: Literal["correct", "disable"]
    value: MemoryValue | None = None

    @model_validator(mode="after")
    def require_value(self) -> Self:
        """确认动作与内容引用严格对应。

        删除由单独的带版本命令处理。
        """
        if self.expected_revision == 0 or (self.action == "correct") != (self.value is not None):
            raise ValueError("更正动作与内容或版本不匹配")
        return self


class MemoryReceipt(_Data):
    """已提交命令的最小回执。

    幂等重放只返回历史操作标识，不能凭此回执重新获得内容访问权。
    """

    command_id: UUID
    memory_id: UUID
    revision: Number
    candidate_id: UUID | None = None
    action: Literal[
        "extract", "confirm", "merge", "reject", "withdraw", "correct", "disable", "delete"
    ]


class MemoryCandidate(_Data):
    """待决定的候选，明确返回本次审查所针对的当前版本。

    过期和已处理候选不出现在列表中。冲突只提供提示，不透露未授权的其他值。
    """

    candidate_id: UUID
    memory_id: UUID
    field_id: UUID
    base_revision: Number
    current_revision: Number
    conflict: bool
    extracted_at: AwareDatetime
    value: MemoryValue


class MemoryRevision(_Data):
    """不可变历史版本，删除和停用以无内容版本表达。

    决定引用只指向当时的命令，不承诺目前仍可访问。
    """

    memory_id: UUID
    revision: Number
    state: MemoryState
    valid_from: AwareDatetime
    value: MemoryValue | None
    decision_id: UUID
    candidate_id: UUID | None

    @model_validator(mode="after")
    def require_version(self) -> Self:
        """阻止不完整的活动版本或带内容的墓碑。

        零版本只可用作待审主记录的并发条件。
        """
        if not self.revision or (self.state == "active") != (self.value is not None):
            raise ValueError("记忆版本状态不完整")
        if self.value and self.value.valid_to <= self.valid_from:
            raise ValueError("有效期限不正确")
        return self


class MemoryRecord(_Data):
    """只返回当前活跃且已授权的版本。

    确认记忆不能作为正式业务事实的证明。
    """

    memory_id: UUID
    field_id: UUID
    revision: Number
    valid_from: AwareDatetime
    value: MemoryValue


class Page[T: _Data](_Data):
    """按唯一对象标识分页，游标只用于定位。

    每页按当前身份重新检查权限和有效期。
    """

    items: tuple[T, ...]
    next_cursor: UUID | None = None
