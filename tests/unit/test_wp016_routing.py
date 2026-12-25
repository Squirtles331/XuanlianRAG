"""S02/WP-016 路由与回退链测试（TC-016-POS/NEG 路由分支，05 契约 AgentProfile 路由）。

覆盖路由优先级与回退兼容性：
- 显式画像白名单（非白名单显式路由 ACL_DENIED）；
- Agent 默认 → 企业默认 → 同能力唯一画像兜底；
- 平台硬限制封顶（hard_max_* 生效于 effective_max_*）；
- Embedding 仅同已验证向量空间回退（跨空间绝不隐式替换）；
- 非 Embedding 同能力同授权等级回退（等级不同不回退）；
- fallback_refs 显式回退优先；未知 fallback_ref 忽略。
"""
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    ModelKind,
    ModelProfile,
    ModelRequest,
    RoutePolicy,
)
from industrial_ai.platform.security import DataLevel

pytestmark = pytest.mark.unit

TENANT = uuid4()
CHAT_A = uuid4()
CHAT_B = uuid4()
CHAT_C = uuid4()
EMBED_A = uuid4()
EMBED_B = uuid4()
EMBED_C = uuid4()


def _profile(profile_id, kind, *, priority=100, embedding_space=None,
             dims=None, ceiling=DataLevel.D2_INTERNAL, fallback_refs=()):
    """构造路由测试画像（能力/空间/等级可配置）。

    参数: profile_id/kind/priority/embedding_space/dims/ceiling/fallback_refs: 画像属性。
    """
    return ModelProfile(
        profile_id=profile_id, kind=kind, provider="openai", model=f"m-{profile_id}",
        api_endpoint="https://llm.test/v1", price_revision=1, priority=priority,
        embedding_space=embedding_space, embedding_dimensions=dims,
        data_level_ceiling=ceiling, fallback_refs=fallback_refs,
    )


def _chat_profiles():
    """构造 chat 画像集（A/B 同等级，C 更高等级）。"""
    return [
        _profile(CHAT_A, ModelKind.CHAT, priority=50),
        _profile(CHAT_B, ModelKind.CHAT, priority=90),
        _profile(CHAT_C, ModelKind.CHAT, priority=80, ceiling=DataLevel.D1_PUBLIC),
    ]


def _request(profile_id=None, kind=ModelKind.CHAT, agent_ref=None, **overrides):
    """构造路由测试请求。

    参数: profile_id/kind/agent_ref/overrides: 请求字段。
    """
    base = dict(
        tenant_id=TENANT, kind=kind,
        payload={"messages": [{"role": "user", "content": "x"}]},
    )
    if profile_id is not None:
        base["profile_id"] = profile_id
    if agent_ref is not None:
        base["agent_ref"] = agent_ref
    base.update(overrides)
    return ModelRequest(**base)


def test_explicit_profile_not_in_whitelist_denied() -> None:
    """NEG：显式画像不在 Agent 白名单 → ACL_DENIED（白名单外禁止显式路由）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    policy = RoutePolicy(
        _chat_profiles(), explicit_whitelist={"agent-1": {CHAT_A}}
    )
    with pytest.raises(DomainError) as exc:
        policy.route(_request(profile_id=CHAT_B, agent_ref="agent-1"))
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_explicit_route_unknown_agent_fail_closed() -> None:
    """NEG（F4 整改）：白名单已配置但 agent 未登记 → 显式路由 ACL_DENIED。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    policy = RoutePolicy(
        _chat_profiles(), explicit_whitelist={"agent-1": {CHAT_A}}
    )
    with pytest.raises(DomainError) as exc:
        policy.route(_request(profile_id=CHAT_A, agent_ref="unknown-agent"))
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_explicit_route_missing_agent_fail_closed() -> None:
    """NEG（F4 整改）：显式路由无 agent 主体 → ACL_DENIED（不可匿名显式路由）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    policy = RoutePolicy(
        _chat_profiles(), explicit_whitelist={"agent-1": {CHAT_A}}
    )
    with pytest.raises(DomainError) as exc:
        policy.route(_request(profile_id=CHAT_A))
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_explicit_route_without_whitelist_baseline_allowed() -> None:
    """POS（F4 口径）：白名单未配置（空）时显式路由保持单机基线兼容。

    白名单一旦配置即强制登记（见 unknown/missing agent 用例）；未配置
    时无「登记」概念，保持既有单机基线语义（S02 冻结集成测试依赖）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    policy = RoutePolicy(_chat_profiles())
    chain, _reason = policy.route(_request(profile_id=CHAT_A, agent_ref="agent-x"))
    assert chain[0].profile_id == CHAT_A


def test_explicit_profile_in_whitelist_ok() -> None:
    """POS：显式画像在白名单内 → 路由成功且主画像为显式画像。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    policy = RoutePolicy(
        _chat_profiles(), explicit_whitelist={"agent-1": {CHAT_B}}
    )
    chain, _reason = policy.route(_request(profile_id=CHAT_B, agent_ref="agent-1"))
    assert chain[0].profile_id == CHAT_B


def test_agent_default_then_enterprise_default() -> None:
    """POS：无显式画像 → Agent 默认；无 Agent 默认 → 企业默认。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    policy = RoutePolicy(
        _chat_profiles(), agent_defaults={"agent-1": CHAT_B},
        enterprise_default=CHAT_A,
    )
    chain, _ = policy.route(_request(agent_ref="agent-1"))
    assert chain[0].profile_id == CHAT_B
    chain, _ = policy.route(_request(agent_ref="agent-2"))
    assert chain[0].profile_id == CHAT_A


def test_no_profile_no_default_fail_closed() -> None:
    """NEG：无显式/无默认且同能力画像不唯一 → PROVIDER_UNAVAILABLE。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    policy = RoutePolicy(_chat_profiles())
    with pytest.raises(DomainError) as exc:
        policy.route(_request(agent_ref="agent-x"))
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE


def test_single_candidate_fallback_default() -> None:
    """POS：同能力画像唯一时自动兜底（单画像基线可无显式路由）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    policy = RoutePolicy([_profile(EMBED_A, ModelKind.EMBEDDING)])
    chain, _ = policy.route(_request(kind=ModelKind.EMBEDDING,
                                     payload={"input": ["x"]}))
    assert chain[0].profile_id == EMBED_A


def test_embedding_fallback_same_space_only() -> None:
    """POS/NEG：Embedding 仅同向量空间回退；跨空间画像不进入回退链。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profiles = [
        _profile(EMBED_A, ModelKind.EMBEDDING, priority=50,
                 embedding_space="space-v3", dims=4),
        _profile(EMBED_B, ModelKind.EMBEDDING, priority=90,
                 embedding_space="space-v3", dims=4),
        _profile(EMBED_C, ModelKind.EMBEDDING, priority=10,
                 embedding_space="space-v9", dims=8),
    ]
    policy = RoutePolicy(
        profiles,
        explicit_whitelist={"agent-1": {EMBED_A, EMBED_B, EMBED_C}},
    )
    chain, _ = policy.route(
        _request(profile_id=EMBED_A, kind=ModelKind.EMBEDDING,
                 agent_ref="agent-1", payload={"input": ["x"]})
    )
    assert [p.profile_id for p in chain] == [EMBED_A, EMBED_B]
    # 跨空间画像绝不进入回退链（不同空间不可隐式替换）。
    assert EMBED_C not in [p.profile_id for p in chain]


def test_chat_fallback_same_auth_domain_only() -> None:
    """POS/NEG：chat 回退仅同授权等级（C 等级不同 → 不入回退链）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    policy = RoutePolicy(
        _chat_profiles(),
        explicit_whitelist={"agent-1": {CHAT_A, CHAT_B, CHAT_C}},
    )
    chain, _ = policy.route(_request(profile_id=CHAT_A, agent_ref="agent-1"))
    assert [p.profile_id for p in chain] == [CHAT_A, CHAT_B]
    assert CHAT_C not in [p.profile_id for p in chain]


def test_explicit_fallback_refs_prioritized() -> None:
    """POS：fallback_refs 显式回退优先于隐式候选（顺序按声明）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    primary = _profile(CHAT_A, ModelKind.CHAT, priority=50,
                       fallback_refs=(CHAT_C,))
    profiles = [primary, _profile(CHAT_B, ModelKind.CHAT, priority=90)]
    # 显式回退引用 C（等级不同）但 C 不在画像集 → 忽略，落到 B。
    policy = RoutePolicy(
        profiles, explicit_whitelist={"agent-1": {CHAT_A, CHAT_B}}
    )
    chain, _ = policy.route(_request(profile_id=CHAT_A, agent_ref="agent-1"))
    assert [p.profile_id for p in chain] == [CHAT_A, CHAT_B]
    # 显式回退引用存在且兼容时优先。
    profiles2 = [
        primary,
        _profile(CHAT_B, ModelKind.CHAT, priority=90),
        _profile(CHAT_C, ModelKind.CHAT, priority=10, ceiling=DataLevel.D2_INTERNAL),
    ]
    policy2 = RoutePolicy(
        profiles2, explicit_whitelist={"agent-1": {CHAT_A, CHAT_B, CHAT_C}}
    )
    chain2, _ = policy2.route(_request(profile_id=CHAT_A, agent_ref="agent-1"))
    assert chain2[1].profile_id == CHAT_C


def test_hard_limits_cap_profile_declaration() -> None:
    """POS：平台硬限制封顶画像声明值（effective_max_* 取最小值）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = _profile(CHAT_A, ModelKind.CHAT).model_copy(
        update={"max_input_tokens": 8192, "max_output_tokens": 4096,
                "hard_max_input_tokens": 1024, "hard_max_output_tokens": 512},
    )
    assert profile.effective_max_input() == 1024
    assert profile.effective_max_output() == 512
