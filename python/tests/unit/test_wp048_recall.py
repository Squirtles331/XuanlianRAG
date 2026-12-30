"""WP-048 记忆画像、融合和词法预算的离线断言。

本文件使用显式给定的有限向量，未调用任何真实模型。
"""

from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.capabilities.memory.contracts import MemoryScope
from industrial_ai.capabilities.memory.ranking import Embedding, Match, RecallProfile, rank
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.context.contracts import ContextSlot


def _profile(**options) -> RecallProfile:
    """生成独立的授权画像标识。

    所有测试使用合成业务范围。
    """
    return RecallProfile(agent_id=uuid4(), profile_id=uuid4(), revision=1, **options)


def _match(index: int, body: str, vec: tuple[float, ...] | None = None) -> Match:
    """只创建来源摘要匹配的私有槽位。

    稳定编号用于比较相同得分时的排序。
    """
    slot = ContextSlot(
        slot_id=UUID(int=index),
        kind="memory",
        priority="relevant",
        classification="D2_internal",
        text=body,
        source_version=sha256(body.encode()).hexdigest(),
    )
    return Match(UUID(int=index), slot, vec)


def test_scope_and_space_are_mandatory() -> None:
    """仅允许当前智能体自己的画像和原始向量输入。

    维度、摘要、空间和范数缺一不可。
    """
    profile = _profile(space_id=uuid4(), dimensions=2, token_budget=15)
    profile.bind(MemoryScope(agent_id=profile.agent_id, kind="project", purpose="qa"))
    with pytest.raises(DomainError):
        profile.bind(MemoryScope(agent_id=uuid4(), kind="project", purpose="qa"))
    with pytest.raises(ValidationError):
        _profile(space_id=uuid4(), token_budget=15)
    for data in ((1.0,), (0.0, 0.0), (float("nan"), 0.0)):
        with pytest.raises(DomainError):
            Embedding(space_id=profile.space_id, input_hash="a" * 64, vector=data).require(
                profile, "a" * 64
            )
    with pytest.raises(DomainError):
        Embedding(space_id=uuid4(), input_hash="a" * 64, vector=(1.0, 0.0)).require(
            profile, "a" * 64
        )
    with pytest.raises(DomainError):
        Embedding(space_id=profile.space_id, input_hash="a" * 64, vector=(1.0, 0.0)).require(
            profile, "b" * 64
        )


def test_memory_whole_slot_budget_and_stable_order() -> None:
    """预算不足时跳过整条而非截断，中英文及编号仍可按字面命中。

    来源为非证据，不能成为已确认事实的引文。
    """
    p = _profile(token_budget=6)
    a, b, c = _match(3, "交付计划"), _match(2, "交付"), _match(1, "交付")
    result = rank(p, "交付", None, (a, b, c))
    assert result.slots == (c.slot,) and result.reserved == 6
    assert result.warnings == ("MEMORY_BUDGET_LIMIT",)
    assert rank(p, "交付", None, (c, b, a)) == result
    serial = _match(4, "KM-20")
    assert rank(p, "km-20", None, (serial,)).slots == (serial.slot,)
    assert not rank(p, "其他", None, (a, b, c)).slots


def test_hybrid_fuses_semantics_and_lexical_fallback() -> None:
    """同一条目同时命中两条通道时优先返回。

    缺失向量只能在发布明确允许时按词法降级。
    """
    p = _profile(space_id=uuid4(), dimensions=2, token_budget=100)
    a, b, c = (
        _match(1, "交付", (-1.0, 0.0)),
        _match(2, "发货", (1.0, 0.0)),
        _match(3, "交付日期", (0.8, 0.2)),
    )
    result = rank(p, "交付", (1.0, 0.0), (a, b, c))
    assert result.slots[0] == c.slot and b.slot in result.slots
    with pytest.raises(DomainError) as missing:
        rank(p, "交付", None, (a, b, c))
    assert missing.value.code == ErrorCode.INDEX_NOT_READY
    fallback = p.model_copy(update={"allow_lexical_fallback": True})
    result = rank(fallback, "交付", None, (a, b, c))
    assert result.warnings == ("MEMORY_LEXICAL_FALLBACK",)
    assert b.slot not in result.slots


@pytest.mark.parametrize("query", ["km-20", "ＫＭ－２０", "Km-20"])
def test_equipment_code_matches_across_keyboard_widths(query):
    """设备编号兼容中英文输入法宽度，保留原文和完整型号边界。

    输入短型号不能直接召回另一型号或附带版本后缀的偏好。
    """
    profile = _profile(token_budget=160)
    expected = _match(1, "优先选择ＫＭ－２０号机")
    other = (_match(2, "可选 KM-200"), _match(3, "备用 KM-20-A"), _match(4, "型号 XKM-20"))
    result = rank(profile, query, None, (*other, expected))
    assert result.slots == (expected.slot,)
    assert result.reserved == len(expected.slot.text.encode())


def test_invalid_text_and_changed_payload_cannot_be_reused() -> None:
    """空问题和同一对象的变更内容不得通过。

    保护排序阶段使用的数据与授权读回值一致。
    """
    p = _profile(token_budget=100)
    with pytest.raises(DomainError):
        rank(p, " ", None, ())
    a, b = _match(1, "交付计划"), _match(1, "交付方案")
    with pytest.raises(DomainError):
        rank(p, "交付", None, (a, b))
    with pytest.raises(DomainError):
        rank(
            p, "交付", None, (Match(a.memory_id, a.slot.model_copy(update={"text": "变更"}), None),)
        )


@pytest.mark.parametrize("other", ["交付更改", "无关内容"])
def test_version_collision_precedes_ranking_cutoff(other):
    """同一业务引用的不同版本不能被排名窗口或词法过滤隐藏。

    合法重复引用只交付一次，冲突内容必须整批拒绝。
    """
    profile = _profile(top_k=1, token_budget=120)
    first = _match(1, "交付")
    duplicate = Match(uuid4(), first.slot, None)
    assert rank(profile, "交付", None, (first, duplicate)).slots == (first.slot,)
    conflict = Match(uuid4(), _match(1, other).slot, None)
    with pytest.raises(DomainError) as exc:
        rank(profile, "交付", None, (first, conflict))
    assert exc.value.code == ErrorCode.VERSION_CONFLICT


@pytest.mark.parametrize("invalid", [(0.0, 0.0), (1.0,), (float("nan"), 1.0)])
def test_bad_embedding_never_counts_as_fallback(invalid):
    """缺失向量允许降级时，另一个已返回的异常向量仍属错误。

    不能在词法降级过程中掩盖错误空间或损坏的回执。
    """
    profile = _profile(space_id=uuid4(), dimensions=2, token_budget=40, allow_lexical_fallback=True)
    with pytest.raises(DomainError) as exc:
        rank(profile, "交付", None, (_match(1, "交付", invalid),))
    assert exc.value.code == ErrorCode.EMBED_SPACE_MISMATCH
