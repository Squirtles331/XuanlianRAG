"""DS-0026 STEP-032 合并树复验：M02-FUNC / M02-EDGE 与 WP-016 治理端口真实交互。

独立验证已验收 WP-015（222fb11：platform/resources/**、迁移 0004）在合并树
（b3d1171：+ WP-014 已验收 M01 + WP-016 ff9d8eb 整改）上与 WP-016 的
StandardGovernancePort / ModelGateway 真实协同，覆盖：
- M02-FUNC：预占→成功结算（实际用量/价格 revision）、审计链、幂等回执；
- M02-EDGE：失败释放、取消未知费用 PENDING 与 usage_reconciliation 落账、
  价格未知/过期拒绝（零传输零预留）、父子划拨（request.reservation_id）、
  M03 RateLimiter 限流触发后预留释放与账本恢复；
- 真实 PostgreSQL（DS-0026 隔离库）+ 真实 M01 EgressPolicy（policy_revision=1）
  + 真实 WP-016 治理端口；传输为 httpx.MockTransport，无任何真实外发。

映射：M02-FUNC→test_m02_pg_success_settle_idempotent_and_audit_chain；
M02-EDGE→其余用例；合并协同（M01 外发门禁 + M02 账本）→全部用例。
"""
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.resources import Money, SettleOutcome

from ._wp016_m02_stack import (
    build_pg_stack,
    make_request,
    ok_response,
    receipt_count,
    reconciliation_rows,
    reservation_rows,
)

pytestmark = pytest.mark.integration

# 默认画像 worst = 8192/1000*0.002 + 4096/1000*0.004 = 0.032768 CNY。
WORST = Decimal("0.032768")
# 成功响应 10 in / 5 out = 0.00002 + 0.00002 = 0.00004 CNY（40 minor）。
ACTUAL = Decimal("0.00004")


def _ok_handler(request: httpx.Request) -> httpx.Response:
    """返回成功 chat 响应（供真实 PG 治理链路复验复用）。

    参数:
        request: 传输请求。

    返回:
        httpx.Response: 200 OpenAI 兼容响应。
    """
    return httpx.Response(200, json=ok_response())


def test_m02_pg_success_settle_idempotent_and_audit_chain() -> None:
    """M02-FUNC：真实 PG 预占→结算 + 价格版本/审计链 + DB 幂等回执不重复扣款。

    独立断言：账本恒等、usage_receipt 唯一、同幂等键重复结算不重复扣款。
    """
    stack = build_pg_stack(_ok_handler, max_retries=0)
    request = make_request(stack)
    response = stack.gateway.invoke(request)
    # 响应与用量/成本来自真实网关结算结果。
    assert response.content == "M02 合并树复验答复"
    assert response.input_tokens == 10 and response.output_tokens == 5
    assert response.cost is not None and response.cost[1] == "CNY"
    assert len(stack.calls) == 1
    assert stack.gateway.attempt_records() == ()
    # budget_reservation 权威行：单条、已结算、最坏预占/价格版本落库。
    rows = reservation_rows(stack)
    assert len(rows) == 1
    reservation = rows[0]
    assert reservation["status"] == "settled"
    assert reservation["reserved_minor"] == 32768
    assert reservation["price_revision"] == 1
    assert reservation["parent_reservation_id"] is None
    # 真实 PG 根账本：available + reserved + spent == root_budget 恒等。
    balance = stack.repo.balance(stack.tenant_id, stack.root_run_id)
    assert balance.available_minor == 999_960
    assert balance.reserved_minor == 0
    assert balance.spent_minor == 40
    assert (
        balance.available_minor + balance.reserved_minor + balance.spent_minor
        == 1_000_000
    )
    assert receipt_count(stack) == 1
    # M02 仓储层幂等：同 provider id + request_id 组成的治理幂等键重复结算不重复扣款。
    key = f"cmpl-ds0026-ok:{request.request_id}"
    outcome = stack.repo.settle(
        stack.tenant_id,
        stack.root_run_id,
        Money(amount=WORST, currency="CNY"),
        Money(amount=ACTUAL, currency="CNY"),
        key,
    )
    assert outcome == SettleOutcome.IDEMPOTENT
    after = stack.repo.balance(stack.tenant_id, stack.root_run_id)
    assert after.spent_minor == 40
    assert after.available_minor == 999_960
    assert after.reserved_minor == 0
    assert receipt_count(stack) == 1
    # M01/M03 审计链：放行外发、放行结算均落审计。
    actions = {event.action for event in stack.audit.events()}
    assert {"egress.evaluate", "egress.authorize", "model_gateway.invoke"} <= actions
    allowed = [
        e for e in stack.audit.events() if e.action == "model_gateway.invoke"
    ]
    assert allowed and allowed[-1].allowed is True


def test_m02_pg_failure_release_restores_ledger() -> None:
    """M02-EDGE：5xx 重试耗尽→预留释放、根账本完全恢复、零回执。

    独立断言：失败后权威预留 released、available 恢复、无 usage_receipt。
    """
    stack = build_pg_stack(
        lambda req: httpx.Response(500, json={"error": "boom"}), max_retries=1
    )
    with pytest.raises(DomainError) as exc:
        stack.gateway.invoke(make_request(stack))
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert len(stack.calls) == 2  # 初始 1 次 + 受限重试 1 次
    rows = reservation_rows(stack)
    assert len(rows) == 1
    assert rows[0]["status"] == "released"
    balance = stack.repo.balance(stack.tenant_id, stack.root_run_id)
    assert balance.available_minor == 1_000_000
    assert balance.reserved_minor == 0
    assert balance.spent_minor == 0
    assert receipt_count(stack) == 0
    assert any(
        e.action == "model_gateway.invoke" and e.allowed is False
        for e in stack.audit.events()
    )


def test_m02_pg_cancel_pending_writes_reconciliation_and_keeps_reserved() -> None:
    """M02-EDGE：取消→EFFECT_UNKNOWN→逐预留 PENDING + usage_reconciliation 落账。

    独立断言：未知费用不伪造零，reserved 保留且对账行可回查。
    """
    stack = build_pg_stack(_ok_handler, max_retries=0)
    with pytest.raises(DomainError) as exc:
        stack.gateway.invoke(make_request(stack), should_cancel=lambda: True)
    assert exc.value.code == ErrorCode.EFFECT_UNKNOWN
    assert len(stack.calls) == 0  # 取消发生在传输前
    rows = reservation_rows(stack)
    assert len(rows) == 1
    reservation = rows[0]
    assert reservation["status"] == "pending"
    # 未知费用不伪造零：reserved 保留、spent 仍为 0、available 已扣最坏预占。
    balance = stack.repo.balance(stack.tenant_id, stack.root_run_id)
    assert balance.available_minor == 967_232
    assert balance.reserved_minor == 32_768
    assert balance.spent_minor == 0
    assert receipt_count(stack) == 0
    recon = reconciliation_rows(stack, reservation["id"])
    assert len(recon) == 1
    assert recon[0]["status"] == "pending"
    assert recon[0]["repair_key"] == f"recon:{reservation['id']}"
    assert recon[0]["tenant_id"] == stack.tenant_id


@pytest.mark.parametrize("price_mode", ["missing", "expired"])
def test_m02_pg_price_unknown_fail_closed_zero_transport_zero_reservation(
    price_mode: str,
) -> None:
    """M02-EDGE：价格缺失/过期→PRICE_UNKNOWN，零传输、零预留、账本不变。

    独立断言：M02 价格版本 fail-closed 在传输与预占之前拒绝。
    """
    stack = build_pg_stack(_ok_handler, price_mode=price_mode, max_retries=0)
    with pytest.raises(DomainError) as exc:
        stack.gateway.invoke(make_request(stack))
    assert exc.value.code == ErrorCode.PRICE_UNKNOWN
    assert len(stack.calls) == 0
    assert reservation_rows(stack) == []
    balance = stack.repo.balance(stack.tenant_id, stack.root_run_id)
    assert balance.available_minor == 1_000_000
    assert balance.reserved_minor == 0
    assert balance.spent_minor == 0


def test_m02_pg_parent_child_carve_through_request_reservation_id() -> None:
    """M02-EDGE：网关将 request.reservation_id 作为父预留，划拨在真实 PG 平衡。

    独立断言：父预留缩减、子预留结算，父子合计与根账本恒等。
    """
    stack = build_pg_stack(_ok_handler, max_retries=0)
    parent = stack.budget.reserve(
        tenant_id=stack.tenant_id,
        root_run_id=stack.root_run_id,
        model_profile_id=stack.profile.profile_id,
        worst_input_tokens=8192,
        worst_output_tokens=4096,
    )
    before = stack.repo.balance(stack.tenant_id, stack.root_run_id)
    assert before.available_minor == 967_232
    assert before.reserved_minor == 32_768
    response = stack.gateway.invoke(
        make_request(stack, reservation_id=parent.reservation_id)
    )
    assert response.content == "M02 合并树复验答复"
    assert len(stack.calls) == 1
    rows = reservation_rows(stack)
    assert len(rows) == 2
    by_id = {row["id"]: row for row in rows}
    parent_row = by_id[parent.reservation_id]
    child_rows = [r for r in rows if r["id"] != parent.reservation_id]
    assert len(child_rows) == 1
    child = child_rows[0]
    assert child["parent_reservation_id"] == parent.reservation_id
    assert child["status"] == "settled"
    assert child["reserved_minor"] == 32_768
    # 父预留按子需求缩减至 0（父 32768 - 子 32768），父子合计未超根预算。
    assert parent_row["reserved_minor"] == 0
    assert parent_row["status"] == "reserved"
    after = stack.repo.balance(stack.tenant_id, stack.root_run_id)
    assert after.available_minor == 999_960
    assert after.reserved_minor == 0
    assert after.spent_minor == 40
    assert (
        after.available_minor + after.reserved_minor + after.spent_minor == 1_000_000
    )


def test_m03_rate_limit_via_governance_port_releases_reservation_balance() -> None:
    """M02-EDGE/M03：速率超限发生在传输前，已预占金额释放、账本恢复。

    独立断言：第二次调用零新增传输，新增的预留被释放且账本回到首次结算后。
    """
    stack = build_pg_stack(
        _ok_handler, rate_limit_per_minute=1, max_retries=0
    )
    first = stack.gateway.invoke(make_request(stack))
    assert first.content == "M02 合并树复验答复"
    assert len(stack.calls) == 1
    with pytest.raises(DomainError) as exc:
        stack.gateway.invoke(make_request(stack))
    assert exc.value.code == ErrorCode.RATE_LIMIT
    assert len(stack.calls) == 1  # 第二次被限流，未发起传输
    rows = reservation_rows(stack)
    assert sorted(r["status"] for r in rows) == ["released", "settled"]
    balance = stack.repo.balance(stack.tenant_id, stack.root_run_id)
    assert balance.available_minor == 999_960
    assert balance.reserved_minor == 0
    assert balance.spent_minor == 40
    assert receipt_count(stack) == 1


def test_m01_egress_denied_zero_transport_zero_m02_reservation() -> None:
    """M01 协同 EDGE：无有效 grant → EGRESS_DENIED，零传输且不产生 M02 预留。

    独立断言：真实 M01 EgressPolicy 门禁先于 M02 预占，拒绝时账本不变。
    """
    stack = build_pg_stack(_ok_handler, max_retries=0)
    with pytest.raises(DomainError) as exc:
        stack.gateway.invoke(make_request(stack, principal_id=uuid4()))
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert len(stack.calls) == 0
    assert reservation_rows(stack) == []
    balance = stack.repo.balance(stack.tenant_id, stack.root_run_id)
    assert balance.available_minor == 1_000_000
    assert balance.reserved_minor == 0
    assert balance.spent_minor == 0
