"""记忆召回的受限画像、预计算向量和确定性排序。

只比较已经过授权的业务数据。无模型依赖，不接收会触发隐式推理的原文查询对象。
"""

import math
import re
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from typing import Self
from uuid import UUID

from pydantic import Field, model_validator

from industrial_ai.capabilities.memory.contracts import Digest, MemoryScope, _Data
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.context.contracts import ContextSlot
from industrial_ai.knowledge.indexing.contracts import Vector


class RecallProfile(_Data):
    """任务发布锁定的单智能体召回参数。

    画像只能从受信装配器取得。语义空间由已批准的记忆向量产品指定，
    禁止把文档子片的输入协议冒充记忆协议。
    """

    agent_id: UUID
    profile_id: UUID
    revision: int = Field(strict=True, ge=1)
    top_k: int = Field(default=5, strict=True, ge=1, le=50)
    token_budget: int = Field(strict=True, ge=1, le=262144)
    max_candidates: int = Field(default=100, strict=True, ge=1, le=500)
    space_id: UUID | None = None
    dimensions: int | None = Field(default=None, strict=True, ge=1, le=65536)
    min_cosine: float = Field(default=0.0, strict=True, ge=0.0, lt=1)
    allow_lexical_fallback: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def bounded(self) -> Self:
        """没有精确空间时仅运行词法匹配。

        拒绝无空间的向量配置及候选容量小于返回数的配置。
        """
        if (
            (self.space_id is None) != (self.dimensions is None)
            or (self.space_id is None and (self.allow_lexical_fallback or self.min_cosine))
            or self.max_candidates < self.top_k
        ):
            raise ValueError("召回画像配置不一致")
        return self

    def bind(self, scope: MemoryScope) -> None:
        """禁止同一用户的不同智能体互换画像。

        具体发布状态和画像版本另由运行端口核验。
        """
        if scope.agent_id != self.agent_id:
            raise DomainError(ErrorCode.ACL_DENIED, "记忆画像与智能体不匹配")


def _require_vector(vector: Vector, dimensions: int | None) -> None:
    """统一校验回执和直接传给排序器的稠密向量。

    维度错误、非有限值和零范数都不是可降级的缺失投影。
    """
    if (
        type(vector) is not tuple
        or len(vector) != dimensions
        or any(type(value) not in (int, float) for value in vector)
    ):
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "记忆向量类型或维度不符")
    try:
        norm = math.hypot(*vector)
    except OverflowError as exc:
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "记忆向量数值溢出") from exc
    if not math.isfinite(norm) or norm == 0:
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "记忆向量范数无效")


class Embedding(_Data):
    """仅接收已结算并绑定输入摘要的稠密向量。

    计费与外发审批由 M03、M09 负责，调用端不能从用户请求直接反序列化此对象。
    """

    space_id: UUID
    input_hash: Digest
    vector: Vector = Field(min_length=1, max_length=65536, repr=False, strict=True)

    def require(self, profile: RecallProfile, expected: str) -> Vector:
        """比较输入、维度、空间和范数，拦截错用其他记忆的向量。

        零向量及非有限分量没有可用的余弦定义。
        """
        if self.input_hash != expected or self.space_id != profile.space_id:
            raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "记忆向量身份或空间不符")
        _require_vector(self.vector, profile.dimensions)
        return self.vector


@dataclass(frozen=True, slots=True, repr=False)
class Match:
    """授权通过后交给排序器的单条记忆。

    文本仅保留在本次调用内，槽位不具备证据引用权。
    """

    memory_id: UUID
    slot: ContextSlot
    vector: Vector | None


@dataclass(frozen=True, slots=True, repr=False)
class Recall:
    """供 M17 消费的完整记忆槽和受控诊断。

    只对正文按 UTF-8 字节预留，最终请求开销须由 M17 重新核算。
    """

    slots: tuple[ContextSlot, ...]
    reserved: int
    warnings: tuple[str, ...]


_WIDTH = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)} | {0x3000: 0x20}


def _terms(text: str) -> set[str]:
    """保留完整拉丁词、型号和连续中文双字词，不将整句当作一个词。

    单个汉字单独查询时使用原文包含关系。
    """
    terms: set[str] = set()
    for token in re.findall(r"[一-鿿]+|[a-z0-9]+(?:[-._/][a-z0-9]+)*", text):
        if "一" <= token[0] <= "鿿" and len(token) > 1:
            terms.update(token[i : i + 2] for i in range(len(token) - 1))
        else:
            terms.add(token)
    return terms


def _cosine(left: Vector, right: Vector) -> float:
    """先归一化，再求点积，避免大数乘积溢出。

    两侧向量均已通过空间与输入核对。
    """
    a, b = math.hypot(*left), math.hypot(*right)
    return math.fsum((x / a) * (y / b) for x, y in zip(left, right, strict=True))


def rank(
    profile: RecallProfile, query: str, query_vector: Vector | None, matches: tuple[Match, ...]
) -> Recall:
    """词法与语义按各自名次融合，舍弃超预算整条，不裁剪偏好或数值。

    语义投影缺失时仅按显式画像降级。某条记忆缺失即整路降级，
    避免只给新鲜投影加权，所有相同分数使用记忆编号稳定定序。
    """
    if not query.strip() or len(query) > 2048 or "\x00" in query:
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "记忆检索问题无效")
    if len(matches) > profile.max_candidates:
        raise DomainError(ErrorCode.PLAN_LIMIT, "授权记忆超过召回画像容量")
    if not matches:
        return Recall((), 0, ())
    warnings = []
    semantic = profile.space_id is not None
    if semantic:
        # 有一个投影尚未就绪时，仍须先检查其余回执，避免掩盖损坏的投影。
        if query_vector is not None:
            _require_vector(query_vector, profile.dimensions)
        for item in matches:
            if item.vector is not None:
                _require_vector(item.vector, profile.dimensions)
    if semantic and (query_vector is None or any(m.vector is None for m in matches)):
        if not profile.allow_lexical_fallback:
            raise DomainError(ErrorCode.INDEX_NOT_READY, "记忆投影未就绪")
        semantic = False
        warnings.append("MEMORY_LEXICAL_FALLBACK")
    # 仅为词法比较统一输入法宽度。原始文本、向量输入摘要和预算保持不变，
    # 不使用会合并上下标单位或其他兼容字符的全局 Unicode 归一化。
    phrase = query.strip().translate(_WIDTH).casefold()
    terms = _terms(phrase)
    code_query = phrase in terms and any(char.isdigit() for char in phrase)
    lexical: dict[UUID, int] = {}
    dense: dict[UUID, float] = {}
    slots: dict[UUID, ContextSlot] = {}
    by_source: dict[UUID, ContextSlot] = {}
    for item in matches:
        slot = item.slot
        if (
            slot.kind != "memory"
            or slot.priority != "relevant"
            or item.memory_id in slots
            or sha256(slot.text.encode()).hexdigest() != slot.source_version
            or (slot.slot_id in by_source and by_source[slot.slot_id] != slot)
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "记忆候选与版本不符")
        # 在过滤、排序和预算截断之前检查所有来源，防止低分候选隐藏版本冲突。
        by_source[slot.slot_id] = slot
        slots[item.memory_id] = slot
        normalized = slot.text.translate(_WIDTH).casefold()
        overlap = len(terms & _terms(normalized))
        if phrase in normalized and (overlap or not code_query):
            overlap += len(terms) + 1
        if overlap:
            lexical[item.memory_id] = overlap
        if semantic and query_vector is not None and item.vector is not None:
            score = _cosine(query_vector, item.vector)
            if score > profile.min_cosine:
                dense[item.memory_id] = score
    # 排序只对有限已授权集合执行。两条通道使用相同的倒数排名权重。
    totals: dict[UUID, Fraction] = {}
    for channel in (lexical, dense):
        for position, key in enumerate(sorted(channel, key=lambda k: (-channel[k], k)), 1):
            totals[key] = totals.get(key, Fraction()) + Fraction(1, 60 + position)
    selected: dict[UUID, ContextSlot] = {}
    reserved = 0
    for key in sorted(totals, key=lambda k: (-totals[k], k)):
        slot = slots[key]
        if slot.slot_id in selected:
            continue
        cost = len(slot.text.encode())
        if reserved + cost > profile.token_budget:
            if "MEMORY_BUDGET_LIMIT" not in warnings:
                warnings.append("MEMORY_BUDGET_LIMIT")
            continue
        selected[slot.slot_id] = slot
        reserved += cost
        if len(selected) == profile.top_k:
            break
    return Recall(tuple(selected.values()), reserved, tuple(warnings))
