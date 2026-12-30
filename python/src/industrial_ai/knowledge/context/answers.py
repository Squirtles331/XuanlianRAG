"""M17 对实际入模的证据做逐条引用核对。

只检查证据身份、引文字面、字符区间及数字单位。原件必须经实时读取端口核对，
语义蕴含由后续评测或人工判断。相同正文不能替代另一个版本的授权。
"""

import re
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.context.contracts import Citation, ContextBatch, ContextSlot
from industrial_ai.knowledge.context.quantities import require_quantities, require_quote_boundaries

# 网关对结构做本地校验。格式指令必须在 M17 预算核算之前加入，禁止发送前拼接。
QA_INSTRUCTIONS = (
    '只输出 JSON 对象，格式为 {"outcome":"ANSWER","claims":[{"text":"单条断言",'
    '"citations":[{"evidence_id":"原样复制资料给出的编号","quote":"该条资料的连续原文"}]}]}。'
    "每条断言都要有引文，数字保留符号、精度和单位。不要在断言中自编引文编号或链接。"
    "同一资料内引文重复时加 start 和 end，按资料 text 的字符从零开始，左闭右开。"
    "来源冲突用 CONFLICT，分别列出不同版本及其引文。"
    '证据不足只输出 {"outcome":"NO_ANSWER","claims":[]}。'
)

# 编号只能由服务端按合法引文生成，不能借用正文中另写的脚注或超链接。
_INLINE = re.compile(
    r"(?:\[|【|［)\s*(?:\^?\d+|来源|引用|证据)|\]\s*\(|(?:https?|file)://"
    r"|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}",
    re.IGNORECASE,
)


class _Draft(BaseModel):
    """只接收模型协议声明的字段，禁止从异常或对象展示中泄漏原文。

    严格保留 JSON 类型，不把布尔值或字符串偏移转换成数字。
    """

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class _Reference(_Draft):
    """模型只能标出已提供的编号和字面。

    可不提供偏移，但不能传空偏移或在多处重复时让服务猜测。
    """

    evidence_id: str = Field(min_length=36, max_length=36)
    quote: str = Field(min_length=1, max_length=8192, repr=False)
    start: int | None = Field(default=None, ge=0, le=8191)
    end: int | None = Field(default=None, ge=1, le=8192)


class _Claim(_Draft):
    """一条断言只能从其本身所列的引文取得数字。

    不使用同一回答中其他断言的出处补齐缺失信息。
    """

    text: str = Field(min_length=1, max_length=4096, repr=False)
    citations: list[_Reference] = Field(min_length=1, max_length=10, repr=False)


class _Answer(_Draft):
    """模型返回的候选尚无原文定位和事实确认权。

    所有展示内容均由核对后的断言重新生成。
    """

    outcome: Literal["ANSWER", "CONFLICT", "NO_ANSWER"]
    claims: list[_Claim] = Field(max_length=32, repr=False)


@dataclass(frozen=True, slots=True, repr=False)
class EvidenceSet:
    """由受信规划器封存的单批入选证据，不提供从客户端反序列化的入口。

    旧会话证据、未选中的命中及其他批次的合法编号都不能加入此集合。
    """

    request_digest: str
    slots: tuple[ContextSlot, ...]

    @classmethod
    def from_batch(cls, batch: ContextBatch, slots: tuple[ContextSlot, ...]) -> "EvidenceSet":
        """按实际发送次序选取证据并逐项比对批次注册表。

        输入来自同一轮受信规划，重验槽位时同时核对文字摘要和引用编号。
        """
        available = {slot.slot_id: slot for slot in slots}
        if (
            len(available) != len(slots)
            or len(set(batch.slot_ids)) != len(batch.slot_ids)
            or not set(batch.slot_ids) <= available.keys()
        ):
            raise _invalid()
        selected = tuple(
            ContextSlot.model_validate(available[key])
            for key in batch.slot_ids
            if available[key].kind == "evidence"
        )
        references = tuple(ref for slot in selected for ref in slot.citations)
        if references != batch.citations or len({r.evidence_id for r in references}) != len(
            references
        ):
            raise _invalid()
        if not references:
            raise DomainError(ErrorCode.NO_EVIDENCE, "缺少本次回答的证据")
        return cls(batch.usage.request_digest, selected)


@dataclass(frozen=True, slots=True, repr=False)
class SelectedQuote:
    """已经在本批登记项上确认的连续引文。

    片内位置使用 Python 字符索引，原件坐标交给来源读取端单独核实。
    """

    citation: Citation
    text: str
    start: int
    end: int
    claim_index: int


@dataclass(frozen=True, slots=True, repr=False)
class CheckedDraft:
    """仅完成入选片段和字面核验的候选。

    在回查原始版本和当前权限之前，不得对外展示或当作已确认事实。
    """

    answer: str
    payload: dict[str, Any]
    quotes: tuple[SelectedQuote, ...]
    warnings: tuple[str, ...]


def _invalid() -> DomainError:
    """统一拒绝未入选、伪造或模糊的来源。

    不向调用者暴露对应编号在其他库或其他租户中是否存在。
    """
    return DomainError(ErrorCode.CITATION_INVALID, "回答引用无法由本次证据核实", retryable=False)


def _locate(entry: _Reference, ref: Citation, text: str, index: int) -> SelectedQuote:
    """逐字符核对引文，不忽略空白差异、负号或单位，也不自动选择重复项。

    搜索下一处时只前进一个字符，覆盖首尾重叠的重复引文。
    """
    if not entry.quote.strip() or sha256(text.encode()).hexdigest() != ref.content_hash:
        raise _invalid()
    if {"start", "end"}.isdisjoint(entry.model_fields_set):
        start = text.find(entry.quote)
        if start < 0 or text.find(entry.quote, start + 1) != -1:
            raise _invalid()
        end = start + len(entry.quote)
    elif entry.start is not None and entry.end is not None:
        start, end = entry.start, entry.end
    else:
        raise _invalid()
    if not 0 <= start < end <= len(text) or text[start:end] != entry.quote:
        raise _invalid()
    require_quote_boundaries(text, start, end)
    return SelectedQuote(ref, text, start, end, index)


def check_answer(evidence: EvidenceSet, payload: dict[str, Any]) -> CheckedDraft:
    """按断言核对出处并重新生成展示文案，不转发模型的自由文本。

    冲突必须在同一回答里标出全部已知冲突来源。数字对齐和引文存在仍不足以
    证明因果或语义支持，返回固定警告并保留后续人工复核所需的位置。
    """
    try:
        answer = _Answer.model_validate(payload)
        if answer.outcome == "NO_ANSWER":
            if answer.claims:
                raise _invalid()
            return CheckedDraft(
                "现有证据不足，无法回答。",
                {"outcome": "NO_ANSWER", "claims": []},
                (),
                ("NO_EVIDENCE",),
            )
        if not answer.claims:
            raise _invalid()
        sources = {
            str(ref.evidence_id): (ref, slot.text)
            for slot in evidence.slots
            for ref in slot.citations
        }
        disputed = {
            ref.evidence_id
            for slot in evidence.slots
            if "EVIDENCE_CONFLICT" in slot.warnings
            for ref in slot.citations
        }
        selected: list[SelectedQuote] = []
        claims = []
        lines = []
        for index, claim in enumerate(answer.claims):
            if not claim.text.strip() or _INLINE.search(claim.text):
                raise _invalid()
            positions: set[tuple[UUID, int, int]] = set()
            labels = []
            citations = []
            for entry in claim.citations:
                if entry.evidence_id not in sources or len(selected) >= 128:
                    raise _invalid()
                ref, text = sources[entry.evidence_id]
                quote = _locate(entry, ref, text, index)
                key = (ref.evidence_id, quote.start, quote.end)
                if key in positions:
                    raise _invalid()
                positions.add(key)
                selected.append(quote)
                labels.append(f"[{len(selected)}]")
                citations.append(
                    {
                        "evidence_id": entry.evidence_id,
                        "quote": entry.quote,
                        "start": quote.start,
                        "end": quote.end,
                    }
                )
            require_quantities(claim.text, tuple(c.quote for c in claim.citations))
            lines.append(claim.text + " " + "".join(labels))
            claims.append({"text": claim.text, "citations": citations})
        used = {q.citation.evidence_id for q in selected}
        if disputed and (answer.outcome != "CONFLICT" or not disputed <= used):
            raise _invalid()
        warnings = ["SEMANTIC_SUPPORT_UNVERIFIED"]
        if answer.outcome == "CONFLICT":
            if len(used) < 2:
                raise _invalid()
            warnings.append("EVIDENCE_CONFLICT")
            lines.insert(0, "来源存在冲突，请逐项核对所引版本。")
        lines.append("引文字面已核对，语义支持待确认。")
        return CheckedDraft(
            "\n".join(lines),
            {"outcome": answer.outcome, "claims": claims},
            tuple(selected),
            tuple(warnings),
        )
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise _invalid() from None
