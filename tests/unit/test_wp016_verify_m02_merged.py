"""DS-0026 STEP-032 合并树复验：M02 配额治理器与 WP-016 治理端口协同（unit）。

已验收 M02 的分层配额/限流（QuotaGovernor + BudgetService）经 WP-016 的
StandardGovernancePort 注入验证（固定时钟、MockTransport 零真实外发）：
- 分层根预算取各适用层级最严值，超额在传输前 QUOTA_EXCEEDED；
- 速率配额超限在传输前 RATE_LIMIT，不产生额外预留或传输。

真实 PG 版本的预占/结算/释放/PENDING/幂等/价格/父子划拨/M01 协同见
tests/integration/test_wp016_verify_m02_merged.py。
"""
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from _wp016_verify_helpers import (
    FIXED_NOW,
    build_stack,
    make_grant,
    make_profile,
)

from industrial_ai.contracts.clock import FrozenClock as UtcFrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import ModelKind, ModelRequest
from industrial_ai.platform.resources import (
    Money,
    QuotaGovernor,
    QuotaLevel,
    QuotaPolicy,
)
from industrial_ai.platform.security import DataLevel

pytestmark = pytest.mark.unit

TENANT = uuid4()
PRINCIPAL = uuid4()


def _chat_request(profile_id) -> ModelRequest:
    """构造复验用 chat 请求（主体/用途/分级齐全）。

    参数:
        profile_id: 画像 ID。

    返回:
        ModelRequest: 复验请求。
    """
    return ModelRequest(
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        profile_id=profile_id,
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "配额复验"}]},
        data_level=DataLevel.D2_INTERNAL,
        purpose="qa",
    )


def _ok_handler(request: httpx.Request) -> httpx.Response:
    """返回成功 chat 响应（配额复验用）。

    参数:
        request: 传输请求。

    返回:
        httpx.Response: 200 OpenAI 兼容响应。
    """
    return httpx.Response(
        200,
        json={
            "id": "cmpl-quota",
            "model": "model-a",
            "choices": [
                {"message": {"role": "assistant", "content": "配额复验答复"}}
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
    )


def test_m02_quota_governor_layered_budget_blocks_before_http() -> None:
    """M02-EDGE：租户预算 1.0 与项目层预算 0.02 取最严 → 最坏预占超额拒绝。

    独立断言：分层限额取最严值在传输前 QUOTA_EXCEEDED，零传输、零预留。
    """
    governor = QuotaGovernor(UtcFrozenClock(FIXED_NOW))
    governor.register(
        QuotaPolicy(
            tenant_id=TENANT,
            level=QuotaLevel.TENANT,
            max_root_budget=Money(amount=Decimal("1"), currency="CNY"),
            max_calls_per_minute=10,
            max_concurrency=2,
            price_revision=1,
        )
    )
    governor.register(
        QuotaPolicy(
            tenant_id=TENANT,
            level=QuotaLevel.PROJECT,
            project_id=uuid4(),
            max_root_budget=Money(amount=Decimal("0.02"), currency="CNY"),
            max_calls_per_minute=10,
            max_concurrency=2,
            price_revision=1,
        )
    )
    profile = make_profile()
    gateway, budget, _, _, _, calls = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        _ok_handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        quotas=governor,
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.QUOTA_EXCEEDED
    assert len(calls) == 0  # 超额在传输前拒绝
    assert budget._reservations == {}  # 未产生任何 M02 预留


def test_m02_quota_governor_rate_limit_through_governance_port() -> None:
    """M02-EDGE：QuotaGovernor 速率上限 1 次/分钟 → 第二次在传输前 RATE_LIMIT。

    独立断言：首次成功结算，第二次被 M02 配额拒绝且无额外传输/预留。
    """
    governor = QuotaGovernor(UtcFrozenClock(FIXED_NOW))
    governor.register(
        QuotaPolicy(
            tenant_id=TENANT,
            level=QuotaLevel.TENANT,
            max_root_budget=Money(amount=Decimal("1"), currency="CNY"),
            max_calls_per_minute=1,
            max_concurrency=2,
            price_revision=1,
        )
    )
    profile = make_profile()
    gateway, budget, _, _, _, calls = build_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        _ok_handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        quotas=governor,
    )
    first = gateway.invoke(_chat_request(profile.profile_id))
    assert first.content == "配额复验答复"
    assert len(calls) == 1
    assert [str(i.status.value) for i in budget._reservations.values()] == [
        "settled"
    ]
    with pytest.raises(DomainError) as exc:
        gateway.invoke(_chat_request(profile.profile_id))
    assert exc.value.code == ErrorCode.RATE_LIMIT
    assert len(calls) == 1  # 第二次被 M02 配额拒绝，未发起传输
    assert [str(i.status.value) for i in budget._reservations.values()] == [
        "settled"
    ]
