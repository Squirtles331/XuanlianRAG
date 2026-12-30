"""上下文规划、逐槽计量和证据注册合同。

指令、任务与资料分别进入受限字段，正文和定位只能交付给已授权的运行。
公开计量记录仅包含类别、计数、摘要和受控警告。
"""

from hashlib import sha256
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

type Level = Literal["D1_public", "D2_internal", "D3_restricted"]
type Priority = Literal["required", "relevant", "optional"]
type Kind = Literal["fact", "evidence", "memory", "session", "tool_output", "example"]
type Digest = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
type Positive = Annotated[int, Field(strict=True, ge=1)]
type Count = Annotated[int, Field(strict=True, ge=0)]
type SourceWarning = Literal[
    "LEXICAL_FALLBACK",
    "RERANK_RRF_FALLBACK",
    "EVIDENCE_CONFLICT",
    "EVIDENCE_BUDGET_LIMIT",
    "PARENT_BUDGET_LIMIT",
    "PARENT_NOT_AUTHORIZED",
]
type WarningCode = (
    SourceWarning
    | Literal[
        "RELEVANT_OMITTED",
        "OPTIONAL_OMITTED",
        "CONTEXT_SPLIT",
        "FIXED_INPUT_TOO_LARGE",
        "REQUIRED_INPUT_TOO_LARGE",
        "BATCH_LIMIT",
        "EVIDENCE_REQUIRED",
    ]
)


class _Contract(BaseModel):
    """所有跨端口输入均不可变并复验，禁止额外字段和非有限值。

    校验错误隐藏输入，避免异常信息带出原文。
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        hide_input_in_errors=True,
        revalidate_instances="always",
        allow_inf_nan=False,
    )


class ContextProfile(_Contract):
    """由发布清单固定的输出、余量及超限策略。

    不允许策略扩大模型本身的输入、输出或窗口限制。默认要求事实证据，
    超限时需要调用者明确允许拆分才生成多批计划。
    """

    expected_output: Positive
    safety_margin: Positive
    require_evidence: bool = Field(default=True, strict=True)
    overflow: Literal["clarify", "split"] = "clarify"
    max_batches: int = Field(default=8, ge=1, le=16, strict=True)


class ModelWindow(_Contract):
    """当前批准模型的实际有效上限和调用名称。

    限额来自受信画像，调用者不能从问题或来源内容自报模型容量。
    """

    model: str = Field(min_length=1, max_length=512, repr=False)
    context_window: Positive
    max_input: Positive
    max_output: Positive


class Citation(_Contract):
    """本次证据登记项，保留可再次回查原文的版本和完整位置。

    source_json 由受信适配器封装原始位置与匹配名次，仅供后续授权核验。
    模型只接收本轮入选的 evidence_id，不接收内部存储标识和完整定位。
    """

    evidence_id: UUID
    document_id: UUID
    version_id: UUID
    chunk_set_id: UUID
    generation_id: UUID
    chunk_id: UUID
    content_hash: Digest
    rank: int = Field(strict=True, ge=1, le=10)
    source_json: str = Field(min_length=1, max_length=16 * 1024 * 1024, repr=False)

    @model_validator(mode="after")
    def identified(self) -> Self:
        """所有引用都必须给出明确身份，零编号不能作为占位授权。

        不通过正文相似性为缺失来源补号。
        """
        if not all(
            v.int
            for v in (
                self.evidence_id,
                self.document_id,
                self.version_id,
                self.chunk_set_id,
                self.generation_id,
                self.chunk_id,
            )
        ):
            raise ValueError("证据来源缺少有效标识")
        return self


class ContextSlot(_Contract):
    """一条可独立选入或整条舍弃的来源，不能扮演系统指令。

    证据与事实默认必需。会话、记忆、案例和工具输出由受信加载器确定
    相关性顺序，输入中的优先级声明只按普通数据处理。
    """

    slot_id: UUID
    source_version: str = Field(min_length=1, max_length=256, repr=False)
    kind: Kind
    priority: Priority
    text: str = Field(min_length=1, max_length=262144, strict=True, repr=False)
    classification: Level
    citations: tuple[Citation, ...] = Field(default=(), max_length=128, repr=False)
    warnings: tuple[SourceWarning, ...] = Field(default=(), max_length=6)

    @model_validator(mode="after")
    def provenance(self) -> Self:
        """可引用资料必须绑定原文字面，未核实内容不允许附带引用。

        冲突项和关键事实不可降为可选。空白、无效编码和重复引用拒绝进入预算。
        """
        if (
            not self.slot_id.int
            or not self.source_version.strip()
            or not self.text.strip()
            or "\x00" in self.text
            or bool(self.citations) != (self.kind == "evidence")
            or (self.warnings and self.kind != "evidence")
        ):
            raise ValueError("来源身份、内容或证据类别无效")
        if (
            self.kind == "fact" or "EVIDENCE_CONFLICT" in self.warnings
        ) and self.priority != "required":
            raise ValueError("关键事实或冲突证据不能丢弃")
        digest = sha256(self.text.encode()).hexdigest()
        if any(c.content_hash != digest for c in self.citations) or len(
            {c.evidence_id for c in self.citations}
        ) != len(self.citations):
            raise ValueError("证据摘要或编号不一致")
        return self


class ContextInput(_Contract):
    """一次受信调用的固定输入，合同内只使用不可变字符串保存 JSON。

    请求的任务载荷只会编码一次。工具模式是已发布的能力说明，禁止将
    工具输出、文档或会话历史拼入受信指令。
    """

    profile: ContextProfile
    window: ModelWindow
    instructions: str = Field(min_length=1, max_length=262144, strict=True, repr=False)
    task_json: str = Field(min_length=2, max_length=1048576, repr=False)
    output_schema_json: str = Field(min_length=2, max_length=1048576, repr=False)
    tools_json: str = Field(default="[]", min_length=2, max_length=1048576, repr=False)
    classification: Level
    slots: tuple[ContextSlot, ...] = Field(default=(), max_length=512, repr=False)

    @field_validator("instructions")
    @classmethod
    def has_prompt(cls, value: str) -> str:
        """禁止用空白提示词作为可信分区。

        原样保留批准的空白与标点，不替换其中的文本模板。
        """
        if not value.strip() or "\x00" in value:
            raise ValueError("可信指令缺失")
        return value

    @model_validator(mode="after")
    def bounded(self) -> Self:
        """限制来源总量和引用数量，拒绝相互覆盖的槽位或证据号。

        引用上限与当前运行端口相同，不能静默截短传给工作进程的注册表。
        """
        ids = [c.evidence_id for s in self.slots for c in s.citations]
        if (
            len(set(ids)) != len(ids)
            or len(ids) > 128
            or len({s.slot_id for s in self.slots}) != len(self.slots)
            or sum(len(s.text.encode()) for s in self.slots) > 16 * 1024 * 1024
            or sum(len(c.source_json.encode()) for s in self.slots for c in s.citations)
            > 16 * 1024 * 1024
        ):
            raise ValueError("来源重复或总量超出限制")
        return self


class SlotUsage(_Contract):
    """单个材料槽的实际增量，包含二次转义及必要的分隔符。

    只登记摘要和预算，不记录标题、原文或来源位置。
    """

    kind: Kind
    priority: Priority
    digest: Digest
    tokens: Positive


class ContextUsage(_Contract):
    """按 UTF-8 字节保守估算的请求用量，不能代替模型账单。

    固定开销包括消息结构、系统指令、任务、工具定义及输出约束。
    所有材料增量与固定项之和必须等于最终重算的输入上界。
    """

    method: Literal["utf8_bytes"] = "utf8_bytes"
    window: Positive
    input_limit: Positive
    input_tokens: Positive
    fixed_tokens: Positive
    instruction_tokens: Positive
    task_tokens: Count
    tool_tokens: Count
    schema_tokens: Count
    envelope_tokens: Positive
    output_reserved: Positive
    safety_margin: Positive
    remaining: Count
    slots: tuple[SlotUsage, ...]
    request_digest: Digest
    warnings: tuple[WarningCode, ...]

    @model_validator(mode="after")
    def balanced(self) -> Self:
        """复核输入上限和整窗等式，两者都必须满足。

        不能仅核实裸正文长度而遗漏输出、余量或封装。
        """
        if (
            self.fixed_tokens + sum(s.tokens for s in self.slots) != self.input_tokens
            or self.input_tokens + self.remaining != self.input_limit
            or self.input_limit + self.output_reserved + self.safety_margin > self.window
            or self.instruction_tokens
            + self.task_tokens
            + self.tool_tokens
            + self.schema_tokens
            + self.envelope_tokens
            != self.fixed_tokens
        ):
            raise ValueError("上下文用量不守恒")
        return self


class ContextBatch(_Contract):
    """一次实际可交付的完整消息和本批独立证据集合。

    仅在所属运行内使用。引用清单不得从其他批次补齐或跨批复用权限。
    """

    instructions: str = Field(repr=False)
    content: str = Field(repr=False)
    classification: Level
    slot_ids: tuple[UUID, ...] = Field(repr=False)
    citations: tuple[Citation, ...] = Field(max_length=128, repr=False)
    usage: ContextUsage


class ContextPlan(_Contract):
    """可直接执行的一批、需要调度的多批，或需要明确补充条件的计划。

    拆分不代表已获准增加收费次数。没有可用批次时不能下发模型请求。
    """

    status: Literal["READY", "SPLIT", "CLARIFY"]
    batches: tuple[ContextBatch, ...] = Field(max_length=16, repr=False)
    warnings: tuple[WarningCode, ...]
    input_limit: Count
    fixed_tokens: Positive
    required_tokens: Positive
    omitted_count: Count

    @model_validator(mode="after")
    def complete(self) -> Self:
        """保证计划状态和可执行批次数一致。

        需要澄清时不能偷带截断后的内容或未核实的发送计划。
        """
        n = len(self.batches)
        if (
            (self.status == "READY" and n != 1)
            or (self.status == "SPLIT" and n < 2)
            or (self.status == "CLARIFY" and n != 0)
            or any(b.usage.input_limit != self.input_limit for b in self.batches)
        ):
            raise ValueError("计划状态与可用批次不一致")
        return self
