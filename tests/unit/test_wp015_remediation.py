"""DS-0014｜STEP-030 WP-015 整改回归（A13 自测，OFFLINE）。

针对 DEF-004（跨租户子划拨拒绝）与 DEF-005（分层限额接入）的补充回归：
覆盖 A16 保留失败断言未覆盖的 scope 精确层级解析（项目/模型层按维度过滤），
以及跨租户划拨被拒后父预留不被缩减。本文件为 A13 新增，不修改 A16 的
4 个测试/证据文件；全部离线运行（禁公网），固定时钟显式注入。
"""

from datetime import UTC, datetime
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
    QuotaGovernor,
    QuotaLevel,
    QuotaPolicy,
)

pytestmark = pytest.mark.unit

_NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _registry(clock: FrozenClock | None = None) -> tuple[PriceRegistry, object]:
    """构建 CNY 价格注册表（input 0.002 / output 0.004 每千 token）。"""
    profile = uuid4()
    registry = PriceRegistry(clock)
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0.004"),
            effective_at=_NOW,
        )
    )
    return registry, profile


def _policy(
    tenant,
    level,
    budget: str,
    **scope,
) -> QuotaPolicy:
    """构造一条指定层级/预算的配额策略（缺省限流/并发宽松）。"""
    return QuotaPolicy(
        tenant_id=tenant,
        level=level,
        max_root_budget=Money(amount=Decimal(budget), currency="CNY"),
        max_calls_per_minute=1000,
        max_concurrency=100,
        price_revision=1,
        **scope,
    )


def test_defect004_cross_tenant_child_carve_rejected_code() -> None:
    """DEF-004：跨租户子划拨以 QUOTA_EXCEEDED 拒绝，且父预留不被缩减。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    registry, profile = _registry()
    service = BudgetService(registry)
    parent_tenant, child_tenant = uuid4(), uuid4()
    parent = service.reserve(parent_tenant, uuid4(), profile, 1_000, 0)  # 0.002
    with pytest.raises(DomainError) as exc:
        service.reserve(
            child_tenant, uuid4(), profile, 400, 0, parent_reservation_id=parent.reservation_id
        )
    assert exc.value.code == ErrorCode.QUOTA_EXCEEDED
    # 父预留金额必须保持不变（划拨被拒，未缩减）。
    assert service.get(parent.reservation_id).reserved.amount == Decimal("0.002")


def test_defect005_multi_level_min_no_scope_agent_node() -> None:
    """DEF-005：无 scope 时按该租户各层（含 Agent/节点）min 解析（fail-closed）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(_NOW)
    tenant = uuid4()
    governor = QuotaGovernor(clock)
    governor.register(_policy(tenant, QuotaLevel.TENANT, "1.00"))
    governor.register(_policy(tenant, QuotaLevel.AGENT, "0.050", agent_id=uuid4()))
    governor.register(_policy(tenant, QuotaLevel.NODE, "0.002", node_id="node-x"))
    # 无 scope → 取各层 min = 0.002（最严），不因缺 scope 放宽。
    assert governor.root_budget(tenant).amount == Decimal("0.002")


def test_defect005_precise_project_scope_resolution() -> None:
    """DEF-005：提供 project_id 时仅匹配项目层策略（精确层级解析）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(_NOW)
    tenant, project_a, project_b = uuid4(), uuid4(), uuid4()
    governor = QuotaGovernor(clock)
    governor.register(_policy(tenant, QuotaLevel.TENANT, "1.00"))
    governor.register(_policy(tenant, QuotaLevel.PROJECT, "0.010", project_id=project_a))
    governor.register(_policy(tenant, QuotaLevel.PROJECT, "0.030", project_id=project_b))
    # project_a → min(1.00, 0.010) = 0.010；project_b → min(1.00, 0.030) = 0.030。
    assert governor.root_budget(tenant, project_id=project_a).amount == Decimal("0.010")
    assert governor.root_budget(tenant, project_id=project_b).amount == Decimal("0.030")
    # 无 scope → 各项目层均纳入 → min = 0.010（fail-closed）。
    assert governor.root_budget(tenant).amount == Decimal("0.010")


def test_defect005_model_level_scope_filter() -> None:
    """DEF-005：MODEL 层按 model_profile_id 精确过滤（模型 A 限额不约束模型 B）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    clock = FrozenClock(_NOW)
    tenant, profile_a, profile_b = uuid4(), uuid4(), uuid4()
    governor = QuotaGovernor(clock)
    governor.register(_policy(tenant, QuotaLevel.TENANT, "1.00"))
    governor.register(_policy(tenant, QuotaLevel.MODEL, "0.005", model_profile_id=profile_a))
    # 模型 A 命中其 MODEL 层限额；模型 B 无 MODEL 层策略 → 仅租户层。
    assert governor.root_budget(tenant, model_profile_id=profile_a).amount == Decimal("0.005")
    assert governor.root_budget(tenant, model_profile_id=profile_b).amount == Decimal("1.00")
