"""DS-0026 STEP-032：F6 账本级 attempt 对账复验（预期 FAIL，保留失败断言）。

A01 裁定 F6 代码侧闭环，但「中间尝试是否真实进入已验收 M02 的账本/对账」
并入 STEP-032 合并树复验。本文件不把网关内存 AttemptRecord 或审计事件当作
账本位对账，只把已验收 M02 的权威表（usage_reconciliation / budget_reservation）
中的可追溯记录作为 PASS 依据。

当前合并树事实（b3d1171）：
- WP-016 治理端口 StandardGovernancePort._record_attempt 写入审计，并通过
  getattr(self._budget, "record_attempt", None) 调 M02 扩展钩子；
- 已验收 M02（budget.py / ledger.py / 迁移 0004）没有 record_attempt 方法、
  没有 attempt/ordinal 口径，getattr 返回 None → 静默 no-op；
- 因此中间尝试只在网关内存 attempt_records() 与审计事件中可见，M02 的
  usage_reconciliation 无对应行（0 行）。

这两个用例是缺陷复现断言：在实现补齐前应真实 FAIL，不得 xfail/skip。
"""
from uuid import UUID

import httpx
import pytest
import sqlalchemy as sa

from industrial_ai.contracts.errors import DomainError, ErrorCode

from ._wp016_m02_stack import (
    PgStack,
    build_pg_stack,
    make_request,
    ok_response,
    reconciliation_rows,
    reservation_rows,
)

pytestmark = pytest.mark.integration


def _attempt_diagnostics(stack: PgStack, reservation_id: UUID) -> str:
    """汇总 F6 可诊断证据：内存/审计有记录，M02 账本无口径。

    参数:
        stack: 已装配真实 PG 复验栈。
        reservation_id: 本次被复验的预算预留 ID。

    返回:
        str: 供断言消息使用的诊断文本。
    """
    memory = [a.attempt_no for a in stack.gateway.attempt_records()]
    audit_attempts = [
        e for e in stack.audit.events() if e.action == "model_gateway.attempt"
    ]
    recon = reconciliation_rows(stack, reservation_id)
    hook = getattr(stack.budget, "record_attempt", None)
    with stack.engine.connect() as conn:
        attempt_columns = conn.execute(
            sa.text(
                "SELECT table_name, column_name FROM information_schema.columns"
                " WHERE table_schema = 'public' AND table_name IN"
                " ('usage_reconciliation', 'budget_reservation')"
                " AND (column_name LIKE '%attempt%' OR column_name LIKE '%ordinal%')"
                " ORDER BY table_name, column_name"
            )
        ).all()
    return (
        f"reservation_id={reservation_id}; "
        f"gateway.attempt_records() attempt_no={memory}; "
        f"audit action=model_gateway.attempt count={len(audit_attempts)}; "
        f"PgBudgetService.record_attempt callable={callable(hook)}; "
        f"M02 attempt/ordinal columns={[tuple(r) for r in attempt_columns]}; "
        f"usage_reconciliation rows={len(recon)}"
    )


def test_f6_retry_then_success_attempts_persisted_in_m02_reconciliation() -> None:
    """F6（预期 FAIL）：重试两次后成功，两次被放弃尝试须进入 M02 账本/对账。

    独立断言：只以 usage_reconciliation 权威行为账本位依据；
    网关内存 AttemptRecord 与审计事件仅作对照证据，不当作对账。
    """
    counter = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        """前两次 5xx（被放弃尝试），第三次成功。"""
        counter["n"] += 1
        if counter["n"] < 3:
            return httpx.Response(500, json={"error": "transient"})
        return httpx.Response(200, json=ok_response())

    stack = build_pg_stack(handler, max_retries=2)
    response = stack.gateway.invoke(make_request(stack))
    assert response.content == "M02 合并树复验答复"
    assert counter["n"] == 3
    # 内存/审计侧确实记录了两次中间尝试（但这不能替代账本位对账）。
    assert [a.attempt_no for a in stack.gateway.attempt_records()] == [1, 2]
    assert len(
        [e for e in stack.audit.events() if e.action == "model_gateway.attempt"]
    ) == 2
    rows = reservation_rows(stack)
    assert len(rows) == 1
    reservation = rows[0]
    assert reservation["status"] == "settled"
    recon = reconciliation_rows(stack, reservation["id"])
    diagnostics = _attempt_diagnostics(stack, reservation["id"])
    # 缺陷断言（保留 FAIL）：账本/对账须含中间尝试（每次被放弃尝试一条可追记录）。
    assert len(recon) >= 2, (
        "F6 缺陷：中间尝试未进入已验收 M02 的账本/对账（usage_reconciliation），"
        "仅内存 AttemptRecord 与审计可见。诊断：" + diagnostics
    )


def test_f6_exhausted_retries_attempts_persisted_in_m02_reconciliation() -> None:
    """F6（预期 FAIL）：重试耗尽最终失败（预留已释放），中间尝试仍须账本可追。

    独立断言：失败释放后仍应能从 M02 权威对账表追溯两次被放弃尝试。
    """
    stack = build_pg_stack(
        lambda req: httpx.Response(500, json={"error": "boom"}), max_retries=2
    )
    with pytest.raises(DomainError) as exc:
        stack.gateway.invoke(make_request(stack))
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    assert len(stack.calls) == 3  # 初始 + 2 次重试 = 3 次被计费风险尝试
    assert [a.attempt_no for a in stack.gateway.attempt_records()] == [1, 2]
    assert len(
        [e for e in stack.audit.events() if e.action == "model_gateway.attempt"]
    ) == 2
    rows = reservation_rows(stack)
    assert len(rows) == 1
    reservation = rows[0]
    assert reservation["status"] == "released"
    recon = reconciliation_rows(stack, reservation["id"])
    diagnostics = _attempt_diagnostics(stack, reservation["id"])
    assert len(recon) >= 2, (
        "F6 缺陷：重试耗尽失败路径的中间尝试未进入已验收 M02 的账本/对账"
        "（usage_reconciliation），仅内存 AttemptRecord 与审计可见。诊断："
        + diagnostics
    )
