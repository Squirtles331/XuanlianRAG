"""审核记录、独立决定和过期复核的事务边界。

全部读取端只引用本次虚构租户与临时数据。
"""

from uuid import uuid4

import pytest
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.review.gate import ReviewGate, ReviewRule
from industrial_ai.engines.writing.material import Reference
from industrial_ai.engines.writing.store import MaterialStore
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp059_review import approved_input, assessment_for, decision_for

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("field", ["reviewer", "action", "proof"])
def test_signature_record_fields_must_match_live_proof(fx, field):
    """保留原摘要但改变登记字段，重放与发布均须拒绝。

    只修改本次虚构租户新建的记录，外部审批端仍返回原决定。
    """
    doc = approved_input(fx.actor)
    ref = Reference(ref=uuid4(), digest_hex=doc.digest())
    fx.grant(doc.material_id)
    fx.grant(ref.ref)
    MaterialStore(fx.engine, fx.access, lambda *a: True, lambda *a: doc).create(ref, uuid4())
    rule = ReviewRule(revision=ref)
    assessment = assessment_for(doc, rule)
    fx.actor = uuid4()
    access = fx.authenticate(fx.engine, fx.jti, uuid4())
    for obj in (fx.project, doc.material_id, ref.ref):
        fx.grant(obj)
    gate = ReviewGate(fx.engine, access, lambda *a: (rule, assessment), lambda *a: decision)
    report = gate.record(doc, uuid4())
    decision = decision_for(report, fx.actor)
    command = uuid4()
    gate.decide(doc, report.report_id, decision.proof, command=command)
    with fx.engine.begin() as conn:
        assert gate.require(conn, doc, report.report_id, decision.proof) == decision.digest()
        conn.execute(
            text("""
            UPDATE review_decision SET reviewer=:a, action=:action, proof_ref=:proof
            WHERE report_id=:r
        """),
            dict(
                a=uuid4() if field == "reviewer" else decision.reviewer,
                action="reject" if field == "action" else decision.action,
                proof=uuid4() if field == "proof" else decision.proof.ref,
                r=report.report_id,
            ),
        )
    with pytest.raises(DomainError) as exc, fx.engine.begin() as conn:
        gate.require(conn, doc, report.report_id, decision.proof)
    assert exc.value.code == ErrorCode.REVIEW_BLOCKED
    with pytest.raises(DomainError) as exc:
        gate.decide(doc, report.report_id, decision.proof, command=command)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT


def test_author_cannot_publish_by_removing_review_node(fx):
    """即使生成者拥有审批动作权限也不能自行签核。

    脱离工作流直接请求交付同样缺少有效的批准记录。
    """
    doc = approved_input(fx.actor)
    ref = Reference(ref=uuid4(), digest_hex=doc.digest())
    fx.grant(doc.material_id)
    fx.grant(ref.ref)
    store = MaterialStore(fx.engine, fx.access, lambda *a: True, lambda a, r: doc)
    store.create(ref, uuid4())
    rule = ReviewRule(revision=ref)
    assessment = assessment_for(doc, rule)
    gate = ReviewGate(fx.engine, fx.access, lambda *a: (rule, assessment), lambda *a: decision)
    report = gate.record(doc, uuid4())
    decision = decision_for(report, fx.actor)
    with pytest.raises(DomainError) as self_signed:
        gate.decide(doc, report.report_id, decision.proof)
    assert self_signed.value.code == ErrorCode.REVIEW_BLOCKED
    with fx.engine.begin() as conn, pytest.raises(DomainError):
        gate.require(conn, doc, report.report_id, decision.proof)
    decision = decision_for(report, uuid4())
    with pytest.raises(DomainError) as impersonation:
        gate.decide(doc, report.report_id, decision.proof)
    assert impersonation.value.code == ErrorCode.ACL_DENIED
    with fx.engine.begin() as conn, pytest.raises(DomainError):
        gate.require(conn, doc, report.report_id, decision.proof)


def test_dependency_expires_during_signature_lookup(fx):
    """签核回读期间语义审核依据撤销，决定不得登记。

    重新授权后仍需显式登记，证明前次失败没有残留可用批准。
    """
    doc = approved_input(fx.actor)
    ref = Reference(ref=uuid4(), digest_hex=doc.digest())
    fx.grant(doc.material_id)
    fx.grant(ref.ref)
    MaterialStore(fx.engine, fx.access, lambda *a: True, lambda *a: doc).create(ref, uuid4())
    rule = ReviewRule(revision=ref)
    assessment = assessment_for(doc, rule)
    active = assessment
    fx.actor = uuid4()
    access = fx.authenticate(fx.engine, fx.jti, uuid4())
    for obj in (fx.project, doc.material_id, ref.ref):
        fx.grant(obj)

    def signed(conn, current, proof):
        """回读真实事务中的固定签核对象。

        仅在夹具的依赖端口撤销语义依据。
        """
        nonlocal active
        assert conn.in_transaction() and current is access and proof == decision.proof
        active = None
        return decision

    gate = ReviewGate(fx.engine, access, lambda *a: (rule, active), signed)
    report = gate.record(doc, uuid4())
    decision = decision_for(report, fx.actor)
    with pytest.raises(DomainError) as exc:
        gate.decide(doc, report.report_id, decision.proof)
    assert exc.value.code == ErrorCode.REVIEW_BLOCKED
    gate = ReviewGate(fx.engine, access, lambda *a: (rule, assessment), lambda *a: decision)
    with pytest.raises(DomainError) as exc, fx.engine.begin() as conn:
        gate.require(conn, doc, report.report_id, decision.proof)
    assert exc.value.code == ErrorCode.REVIEW_BLOCKED
    assert gate.decide(doc, report.report_id, decision.proof) == decision
