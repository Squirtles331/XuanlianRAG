"""M22 原版授权、同源聚合、冲突决策和撤销的真实 PG 断言。

审批只核对合成记录。使用显式指定的已迁移专用数据库。
"""

import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.fact.contracts import DictionaryEntry, FactDecision
from industrial_ai.engines.fact.service import FactService
from tests.integration.test_wp019_registry import _RegistryFixture
from tests.unit.test_wp055_facts import sample

pytestmark = pytest.mark.integration


@pytest.fixture()
def facts():
    """提供独立项目、虚构字典和登记材料。

    人工签核端仅通过这一轮登记的显式决定号。
    """
    dsn = os.getenv("INDUSTRIAL_TEST_PG_URL")
    if not dsn:
        pytest.skip("缺少显式测试数据库")
    engine = create_engine(dsn)
    try:
        fx = _RegistryFixture(engine)
        item = sample()
        for resource in (
            item.key.subject_id,
            item.key.scope_id,
            item.dictionary_id,
            item.evidence[0].document_id,
        ):
            fx.grant(resource)
        entry = DictionaryEntry(
            dictionary_id=item.dictionary_id,
            dictionary_revision=1,
            attribute_key=item.key.attribute_key,
            subject_type=item.key.subject_type,
            value_type="decimal",
            unit="kg",
            allowed=("observed",),
        )
        approvals = set()
        bodies = {item.evidence[0].evidence_id: "12.50kg"}
        service = FactService(
            engine,
            fx.access,
            lambda c, a, i: entry,
            lambda c, a, i, e: bodies[e.evidence_id],
            lambda c, a, f, k, i, d: d.decision_id in approvals,
        )
        yield fx, service, item, approvals, bodies
    finally:
        engine.dispose()


def test_same_key_does_not_hide_conflict(facts):
    """来源相同不重复登记，来源不同的异值不得隐式覆盖。

    同一审批回放不产生新版本。撤销后立即停止交付。
    """
    fx, svc, item, approvals, bodies = facts
    first = svc.propose(item, "a")
    assert svc.propose(item, "b") == first and first.revision == 0
    decision = FactDecision(action="confirm", expected_generation=1, decision_id=uuid4())
    with pytest.raises(DomainError) as denied:
        svc.decide(first.candidate_id, decision, "confirm")
    assert denied.value.code == ErrorCode.APPROVAL_REQUIRED
    approvals.add(decision.decision_id)
    saved = svc.decide(first.candidate_id, decision, "confirm")
    assert svc.decide(first.candidate_id, decision, "confirm") == saved
    with fx.engine.begin() as conn:
        assert svc.current(conn, first.fact_id, 1).data.value == "12.50"
    new = sample("13.50")
    fx.grant(new.evidence[0].document_id)
    bodies[new.evidence[0].evidence_id] = "13.50kg"
    updated = new.model_copy(update={"key": item.key, "dictionary_id": item.dictionary_id})
    other = svc.propose(updated, "other")
    assert len(svc.candidates(conflicts=True)) == 2
    with pytest.raises(DomainError), fx.engine.begin() as conn:
        svc.current(conn, first.fact_id, 1)
    choice = FactDecision(
        action="confirm", expected_generation=other.generation, decision_id=uuid4()
    )
    approvals.add(choice.decision_id)
    with pytest.raises(DomainError) as conflict:
        svc.decide(other.candidate_id, choice, "change")
    assert conflict.value.code == ErrorCode.VERSION_CONFLICT
    chosen = svc.decide(
        other.candidate_id, choice.model_copy(update={"resolve": (first.candidate_id,)}), "change"
    )
    assert chosen.revision == 2 and not svc.candidates(conflicts=True)
    revoke = FactDecision(
        action="revoke", expected_generation=chosen.generation, decision_id=uuid4()
    )
    approvals.add(revoke.decision_id)
    assert svc.decide(other.candidate_id, revoke, "revoke").revision == 3
    with pytest.raises(DomainError), fx.engine.begin() as conn:
        svc.current(conn, first.fact_id, 3)


def test_recheck_source_before_delivery(facts):
    """撤销文档后拒绝候选列表和同一提取请求的重放。

    未授权者不能恢复之前可见的内容。
    """
    fx, svc, item, _, _ = facts
    svc.propose(item, "a")
    fx.remove(item.evidence[0].document_id)
    with pytest.raises(DomainError):
        svc.candidates()
    with pytest.raises(DomainError):
        svc.propose(item, "a")
