"""审核记录、独立决定和过期复核的事务边界。

全部读取端只引用本次虚构租户与临时数据。
"""

from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.review.gate import ReviewGate, ReviewRule
from industrial_ai.engines.writing.material import Reference
from industrial_ai.engines.writing.store import MaterialStore
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp059_review import approved_input, assessment_for, decision_for

pytestmark = pytest.mark.integration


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
