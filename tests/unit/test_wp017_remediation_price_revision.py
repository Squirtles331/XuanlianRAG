"""DS-0036 D-034-02 整改回归：预占必须使用画像声明的 price_revision。

背景（A16 DS-0034 D-034-02）：画像钉住 price_revision=1 且 rev1/rev2 同时
生效时，响应 cost 与 usage_receipt 已按 rev1，但 M02 预占曾按 prices.current()
（rev2）计价并写 price_revision=2。修复后治理端口把画像 price_revision 显式
传入 M02，预占金额/预留行版本与响应/回执同口径；未传时维持 current() 兼容语义。

本文件只覆盖 D-034-02 的域内单元回归；真实 PG 路径由 A16 原失败 integration
用例（tests/integration/test_wp017_verify_integration.py，只读）验收。
"""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    ModelKind,
    ModelProfile,
    ModelRequest,
    StandardGovernancePort,
)
from industrial_ai.platform.resources import (
    BudgetService,
    PriceRegistry,
    PriceRevision,
)

pytestmark = pytest.mark.unit

TENANT = uuid4()
ROOT_RUN = uuid4()
PROFILE = uuid4()
NOW = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)


def _registry(*, expire_rev1: bool = False) -> PriceRegistry:
    """注册同时生效的 rev1(0.002)/rev2(0.004)，用于区分钉住版本与 current()。

    参数: expire_rev1: 为 True 时把 rev1 设为已过期（钉住它必须 fail-closed）。
    """
    registry = PriceRegistry(FrozenClock(NOW))
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=PROFILE,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0"),
            effective_at=NOW - timedelta(days=2),
            expires_at=(NOW - timedelta(hours=1)) if expire_rev1 else None,
        )
    )
    registry.register(
        PriceRevision(
            revision=2,
            model_profile_id=PROFILE,
            currency="CNY",
            input_per_1k=Decimal("0.004"),
            output_per_1k=Decimal("0"),
            effective_at=NOW - timedelta(hours=1),
        )
    )
    return registry


def test_inmemory_reserve_pins_profile_price_revision_when_multiple_effective() -> None:
    """D-034-02：传入 price_revision=1 时预占按 rev1 计价并记录 rev1。

    100 输入 token × 0.002/千 = 0.0002 CNY（rev1）；按 rev2 会是 0.0004。
    """
    service = BudgetService(_registry())
    reservation = service.reserve(
        TENANT, ROOT_RUN, PROFILE, 100, 0, price_revision=1
    )
    assert reservation.price_revision == 1
    assert reservation.reserved.amount == Decimal("0.0002")
    assert reservation.reserved.currency == "CNY"


def test_inmemory_reserve_without_pinned_revision_keeps_current_semantics() -> None:
    """兼容：未传 price_revision 的直接 M02 调用仍按 current()（rev2）预占。

    直接调用 M02 的既有调用方不回归；只有治理端口传入钉住版本才改变口径。
    """
    service = BudgetService(_registry())
    reservation = service.reserve(TENANT, ROOT_RUN, PROFILE, 100, 0)
    assert reservation.price_revision == 2
    assert reservation.reserved.amount == Decimal("0.0004")


def test_inmemory_reserve_unknown_or_expired_pinned_revision_fail_closed() -> None:
    """D-034-02：钉住未知/已过期版本必须 PRICE_UNKNOWN，不产生零成本预留。

    未知 revision 与已过期 revision 两条路径都必须 fail-closed 且不留预留。
    """
    service = BudgetService(_registry())
    with pytest.raises(DomainError) as unknown:
        service.reserve(TENANT, ROOT_RUN, PROFILE, 100, 0, price_revision=9)
    assert unknown.value.code == ErrorCode.PRICE_UNKNOWN
    assert service._reservations == {}

    expired_service = BudgetService(_registry(expire_rev1=True))
    with pytest.raises(DomainError) as expired:
        expired_service.reserve(
            TENANT, ROOT_RUN, PROFILE, 100, 0, price_revision=1
        )
    assert expired.value.code == ErrorCode.PRICE_UNKNOWN
    assert expired_service._reservations == {}


class _RecordingBudget:
    """记录治理端口 reserve 调用的最小预算替身（只测参数传递，不涉账本）。"""

    def __init__(self) -> None:
        """初始化调用记录。"""
        self.kwargs: dict | None = None

    def reserve(self, **kwargs):
        """记录治理端口传入的预占参数并返回占位对象。

        参数: kwargs: 治理端口的全部关键字参数。返回: object。
        """
        self.kwargs = kwargs
        return object()


def test_governance_reserve_passes_profile_price_revision_to_budget() -> None:
    """D-034-02：StandardGovernancePort._reserve 必须把画像 price_revision 传给 M02。

    用记录型预算替身断言 keyword 参数（price_revision 及最坏 token 上界）。
    """
    recording = _RecordingBudget()
    port = StandardGovernancePort(
        egress_policy=object(),
        grants_loader=lambda tenant, subject, purpose: [],
        budget_service=recording,
        prices=object(),
        audit_writer=object(),
        rate_limiter=object(),
        catalog=object(),
    ).build()
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider="p",
        model="m",
        api_endpoint="https://llm.test/v1",
        price_revision=7,
    )
    request = ModelRequest(
        tenant_id=TENANT,
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "x"}]},
    )
    port.reserve(request, profile)
    assert recording.kwargs is not None
    assert recording.kwargs["price_revision"] == 7
    assert recording.kwargs["worst_input_tokens"] == profile.effective_max_input()
    assert recording.kwargs["worst_output_tokens"] == profile.effective_max_output()
