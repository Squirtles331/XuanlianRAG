"""M06 单独调用、工作流调用与子任务共用的智能体运行契约。

可信上下文由服务端组装，业务数据不能声明权限或结果状态。会话和明细只保留
归属、版本与引用，运行状态一律由 M09 投影。
"""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.platform.security.contracts import Principal
from industrial_ai.runtime.agent_runtime.schema import check_text, checked_schema, snapshot


def _time(value: object) -> datetime:
    """接受明确标注时区的截止或失效时刻，转换为数据库使用的 UTC。

    不接受秒和毫秒容易混淆的整数时间戳，也不假定运行主机的默认时区。
    """
    if type(value) is str:
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("智能体运行时间必须包含时区")
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("运行时间超出有效范围") from exc


def _unique(values: tuple[UUID, ...]) -> tuple[UUID, ...]:
    """同类引用逐项唯一，保持输入证据顺序。

    拒绝重复计费回执或引用重复造成的证据数量误判，不在运行时静默去重。
    """
    if len(set(values)) != len(values):
        raise ValueError("业务引用重复")
    return values


_Instant = Annotated[AwareDatetime, BeforeValidator(_time)]
_Refs = Annotated[tuple[UUID, ...], Field(max_length=128), AfterValidator(_unique)]
_Warning = Annotated[
    str, Field(strict=True, min_length=1, max_length=512), AfterValidator(check_text)
]
_Answer = Annotated[
    str, Field(strict=True, min_length=1, max_length=262144), AfterValidator(check_text)
]


class _RuntimeData(BaseModel):
    """运行边界只接受明示字段，拒绝反序列化时附带的身份或状态覆盖。

    在跨端口重新验证时也要检查已构造的对象，防止绕过验证的复制操作。
    """

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True, revalidate_instances="always"
    )


class AgentInput(_RuntimeData):
    """业务载荷、附件与上下文引用及预期的输出结构。

    预期输出与输入结构分离，实际调用还要按发布版本核对两者。引用仅提供
    资源标识，读取前仍须重新授权。
    """

    payload: dict[str, Any] = Field(repr=False)
    attachments: _Refs = ()
    context_refs: _Refs = ()
    expected_schema: dict[str, Any] = Field(repr=False)
    invocation_mode: Literal["standalone", "workflow", "child"]

    @field_validator("payload", mode="before")
    @classmethod
    def validate_data(cls, value: Any) -> dict[str, Any]:
        """在类型自动转换之前检查业务数据和嵌套保留字段。

        独立复制输入，外部对原始请求的后续变更不影响当前调用。
        """
        return snapshot(value)

    @field_validator("expected_schema", mode="before")
    @classmethod
    def validate_expectation(cls, value: Any) -> dict[str, Any]:
        """沿用 M05 的受限输出结构，避免接收运行时无法执行的约束。

        客户端提供的结构不授予覆盖实际发布定义的权限。
        """
        return checked_schema(value)


class RunContext(_RuntimeData):
    """服务端构造的可信运行上下文，不作为外部请求体接收。

    保留根、父和当前运行关系。主体有效性、委派范围和预算余额必须在每次执行前
    由相应的权威端口重新检查，不从业务载荷中补充。
    """

    principal: Principal = Field(repr=False)
    project_id: UUID
    agent_id: UUID
    root_run_id: UUID
    parent_run_id: UUID | None
    run_id: UUID
    release_id: UUID
    trace_id: UUID
    budget_ref: UUID
    deadline: _Instant
    purpose: str = Field(strict=True, min_length=1, max_length=64)
    session_id: UUID | None = None

    @field_validator("principal", mode="before")
    @classmethod
    def verified_principal(cls, value: object) -> Principal:
        """只允许由身份端口传入的主体对象，拒绝请求中的原始声明字典。

        此处仅检查结构，不能替代实际的身份与实时权限核验。
        """
        if not isinstance(value, Principal):
            raise ValueError("必须使用服务端已验证的主体")
        # Principal 自身默认信任已构造实例，直接传入无法发现 model_copy
        # 绕过的版本或身份类型错误。展开字段重验，不把输入值写入消息。
        principal = Principal.model_validate(dict(value), strict=True)
        if principal.expires_at is not None:
            _time(principal.expires_at)
        return principal

    @model_validator(mode="after")
    def verify_scope(self) -> Self:
        """拒绝根运行带父标识、无父的嵌套调用及立即自指。

        不在模型中推断跨层许可或任务状态，完整祖先关系由任务端口核对。
        """
        if (self.parent_run_id is None) != (
            self.root_run_id == self.run_id
        ) or self.parent_run_id == self.run_id:
            raise ValueError("根、父及当前运行关系不一致")
        if not self.purpose.isprintable() or self.purpose.strip() != self.purpose:
            raise ValueError("运行用途无效")
        check_text(self.purpose)
        return self


class CitationDetail(_RuntimeData):
    """一处已核对的答案引用，展示编号等于该条在结果中的一基序号。

    断言序号与字符偏移从零开始。坐标来自受权原件，模型不能自报版本、
    切片、原文摘要、页码和单元格。相同文档可有多处不同的引用。
    """

    claim_index: int = Field(strict=True, ge=0, lt=32)
    evidence_id: UUID
    document_id: UUID
    version_id: UUID
    generation_id: UUID
    chunk_set_id: UUID
    chunk_id: UUID
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    start: int = Field(strict=True, ge=0, lt=8192)
    end: int = Field(strict=True, ge=1, le=8192)
    locations: tuple[dict[str, Any], ...] = Field(min_length=1, max_length=4096, repr=False)

    @model_validator(mode="after")
    def located(self) -> Self:
        """只允许片内的有序非空范围，避免原文定位超出实际引文。

        表格分隔符可能没有原文坐标，不在此补造连续位置。
        """
        previous = self.start
        for location in self.locations:
            left, right = location.get("start"), location.get("end")
            if (
                type(left) is not int
                or type(right) is not int
                or not previous <= left < right <= self.end
            ):
                raise ValueError("引用定位范围无效")
            previous = right
        return self


class AgentResult(_RuntimeData):
    """返回智能体结果及可追溯的证据、产物和用量回执引用。

    置信度不代表事实已经确认。部分结果和错误仅描述此次输出，不能直接指定
    运行成功、取消或失败，最终状态由 M09 决定。
    """

    answer: _Answer | None = Field(default=None, repr=False)
    structured_output: dict[str, Any] | None = Field(default=None, repr=False)
    citations: _Refs = ()
    citation_details: tuple[CitationDetail, ...] = Field(
        default=(), max_length=128, repr=False, exclude_if=lambda entries: not entries
    )
    fact_candidates: _Refs = ()
    artifact_refs: _Refs = ()
    warnings: tuple[_Warning, ...] = Field(default=(), max_length=128, repr=False)
    confidence: float | None = Field(default=None, strict=True, ge=0, le=1, allow_inf_nan=False)
    usage_receipt_refs: _Refs = ()
    error: ErrorCode | None = None
    partial: bool = Field(default=False, strict=True)

    @field_validator("structured_output", mode="before")
    @classmethod
    def validate_output(cls, value: Any) -> dict[str, Any] | None:
        """阻止模型输出以业务字段覆盖可信执行信息。

        结果仍须由运行服务依据本次修订的输出结构及当前资源授权完成复核。
        """
        return None if value is None else snapshot(value)

    @model_validator(mode="after")
    def cited(self) -> Self:
        """定位列表只能解释本次返回的引用，编号按实际使用顺序去重。

        旧的不含定位的结果不新增序列化字段，保留已登记的历史内容摘要。
        """
        if self.citation_details:
            if tuple(dict.fromkeys(d.evidence_id for d in self.citation_details)) != self.citations:
                raise ValueError("引用编号与定位不一致")
            snapshot(
                {
                    "claims": self.structured_output,
                    "locations": [d.model_dump(mode="json") for d in self.citation_details],
                }
            )
        return self


class QuestionTurn(_RuntimeData):
    """当前授权主体可读取的一轮已完成问答。

    只返回原问、核验后答案和可追溯引文，不返回系统指令、运行凭据或内部账本。
    """

    run_id: UUID
    result_id: UUID
    expected_revision: int = Field(strict=True, ge=1, lt=2**63)
    created_at: AwareDatetime
    question: str = Field(repr=False, min_length=1, max_length=2048)
    answer: _Answer = Field(repr=False)
    outcome: Literal["ANSWER", "CONFLICT", "NO_ANSWER"]
    citations: tuple[CitationDetail, ...] = Field(max_length=128, repr=False)
    quotes: tuple[str, ...] = Field(max_length=128, repr=False)
    warnings: tuple[_Warning, ...] = Field(max_length=128, repr=False)


class QuestionHistory(_RuntimeData):
    """按完成的会话轮次提供受限分页视图。

    游标仅用于定位，不能替代新请求对会话及所有引用的重新授权。
    """

    items: tuple[QuestionTurn, ...] = Field(max_length=50, repr=False)
    next_cursor: UUID | None


class AgentSession(_RuntimeData):
    """会话限定到租户、项目、用户和智能体，并携带版本及明确的失效时刻。

    读取时必须与当前运行上下文逐项核对，过期或撤权后禁止继续复用。
    """

    session_id: UUID
    tenant_id: UUID
    project_id: UUID
    principal_id: UUID
    agent_id: UUID
    version: int = Field(strict=True, ge=1, le=2**63 - 1)
    expires_at: _Instant


class AgentRunDetail(_RuntimeData):
    """将单次运行与其固定发布、会话及输入输出引用关联。

    未产出结果时引用为空。不保存副本状态、原始业务内容和外部密钥。
    """

    run_id: UUID
    release_id: UUID
    input_ref: UUID
    session_id: UUID | None = None
    result_ref: UUID | None = None
