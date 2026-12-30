"""DS-0027 第 1 轮整改：内存 BudgetService 被放弃尝试账本（离线 unit）。

测试理由：F6-DS0026-01 的 M02 对账缺口不仅影响 PG 实现，内存实现也必须提供
与治理钩子兼容的 record_attempt。本文件离线验证：每次被放弃尝试按
(reservation_id, ordinal) 追加 ordinal/outcome/时间；重复登记幂等且不覆写首值；
登记不修改预留状态或 available/committed/spent；未知预留、跨租户与非法入参
fail-closed，且拒绝路径不产生任何账本记录。
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.resources import (
    BudgetService,
    Money,
    PriceRegistry,
    PriceRevision,
    QuotaLevel,
    QuotaPolicy,
    ReservationStatus,
)
from industrial_ai.platform.resources.quota import QuotaGovernor

pytestmark = pytest.mark.unit

TENANT = uuid4()
OTHER_TENANT = uuid4()
ROOT_RUN = uuid4()
PROFILE = uuid4()
NOW = datetime(2026, 12, 25, 0, 0, tzinfo=UTC)


def _build_service() -> tuple[BudgetService, FrozenClock]:
    """构建带根预算与冻结时钟的内存预算服务（便于核对账本不变式）。"""
    clock = FrozenClock(NOW)
    prices = PriceRegistry(clock)
    prices.register(
        PriceRevision(
            revision=1,
            model_profile_id=PROFILE,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=NOW,
        )
    )
    quotas = QuotaGovernor(clock)
    quotas.register(
        QuotaPolicy(
            tenant_id=TENANT,
            level=QuotaLevel.TENANT,
            max_root_budget=Money(amount=Decimal("1.00"), currency="CNY"),
            max_calls_per_minute=1000,
            max_concurrency=100,
            price_revision=1,
        )
    )
    return BudgetService(prices, quotas, clock), clock


def _reserve(service: BudgetService):
    """为当前租户预留一次模型调用（最坏费用 0.002 CNY）。"""
    return service.reserve(TENANT, ROOT_RUN, PROFILE, 1000, 0)


def test_memory_record_attempt_is_append_only_idempotent_and_keeps_budget() -> None:
    """POS/幂等：登记 attempt 只追加明细，重复同 ordinal 不覆写且不改预算。

    测试理由：直接断言账本明细的 ordinal/outcome/时间可查，并证明记录钩子是
    纯对账事实，不把未知费用伪造为零，也不把预留提前标记为 settled/released。
    """
    service, clock = _build_service()
    reservation = _reserve(service)
    reservation_id = reservation.reservation_id
    before = service.ledger(TENANT, ROOT_RUN)
    assert before is not None

    assert service.record_attempt(reservation_id, 1, "server_error") is True
    # 同一 ordinal 的迟到/重放调用（即使 outcome 不同、时钟已前进）必须幂等。
    clock.advance(5)
    assert service.record_attempt(reservation_id, 1, "timeout") is False
    clock.advance(7)
    assert service.record_attempt(reservation_id, 2, "timeout") is True

    records = service.list_attempts(reservation_id)
    assert [record.ordinal for record in records] == [1, 2]
    assert [record.outcome for record in records] == ["server_error", "timeout"]
    assert [record.recorded_at for record in records] == [
        NOW,
        NOW + timedelta(seconds=12),
    ]
    assert all(
        record.tenant_id == TENANT
        and record.reservation_id == reservation_id
        and record.reconciliation_id is not None
        for record in records
    )
    assert len({record.id for record in records}) == 2
    assert service.list_attempts(reservation_id, tenant_id=TENANT) == records

    # 纯账本追加：预留仍 reserved、根账本 available/committed/spent 完全不变。
    after = service.ledger(TENANT, ROOT_RUN)
    assert after == before
    assert service.get(reservation_id).status is ReservationStatus.RESERVED


def test_memory_record_attempt_fails_closed_without_side_effects() -> None:
    """NEG：非法序号/结果、未知预留、跨租户均拒绝且不留 attempt 明细。

    测试理由：登记钩子不得吞入坏输入或凭猜测的预留 ID 写入；拒绝必须显式且
    保持账本无副作用，随后合法调用仍可成功。
    """
    service, _ = _build_service()
    reservation = _reserve(service)
    reservation_id = reservation.reservation_id

    for attempt_no, outcome in (
        (0, "timeout"),
        (-1, "timeout"),
        (True, "timeout"),
        (1, ""),
        (1, "   "),
        (1, "x" * 65),
    ):
        with pytest.raises(ValueError):
            service.record_attempt(reservation_id, attempt_no, outcome)

    with pytest.raises(DomainError) as missing:
        service.record_attempt(uuid4(), 1, "network")
    assert missing.value.code is ErrorCode.QUOTA_EXCEEDED

    with pytest.raises(DomainError) as cross_tenant:
        service.record_attempt(reservation_id, 1, "timeout", tenant_id=OTHER_TENANT)
    assert cross_tenant.value.code is ErrorCode.QUOTA_EXCEEDED
    assert service.list_attempts(reservation_id) == ()
    with pytest.raises(DomainError) as foreign_read:
        service.list_attempts(reservation_id, tenant_id=OTHER_TENANT)
    assert foreign_read.value.code is ErrorCode.QUOTA_EXCEEDED

    assert service.record_attempt(reservation_id, 1, "network", tenant_id=TENANT) is True
    records = service.list_attempts(reservation_id, tenant_id=TENANT)
    assert len(records) == 1
    assert records[0].ordinal == 1
    assert records[0].outcome == "network"
