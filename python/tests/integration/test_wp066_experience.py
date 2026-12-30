"""纠错候选的 PG 事务、一致性与撤权测试。

测试使用临时主体和合成来源，独立审批与资产端只验证合同，不代表业务签核。
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.experience import (
    Adoption,
    Decide,
    Decision,
    Evaluate,
    Experiences,
    Ports,
)
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.service import WorkflowRegistry
from tests.integration.test_wp019_registry import _RegistryFixture
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp066_experience import proposal, score

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "change",
    [
        "source",
        "evaluation",
        "revoked",
        "expired",
        "rollback",
        "receipt_state",
        "receipt_digest",
        "receipt_candidate",
    ],
)
def test_experience_atomicity(fx: _RegistryFixture, change: str) -> None:
    """验证重放、独立审批、错绑回滚、重新提交和撤销反馈来源。

    临时覆盖授权来源可见性后，历史幂等回执也不能被读取。
    """
    seed = proposal()
    source = seed.source.model_copy(update={"tenant_id": fx.tenant, "project_id": fx.project})
    registry = WorkflowRegistry(fx.engine, fx.access, NodeCatalog())
    outcome = score(seed)
    now = datetime.now(UTC)
    proof = Decision(
        proof_id=uuid4(),
        reviewer=fx.actor,
        subject_digest=seed.fingerprint(),
        verdict="approve",
        signed_at=now,
        expires_at=now + timedelta(minutes=3),
    )
    adopted = Adoption(
        asset_id=source.request.asset_id,
        revision_id=uuid4(),
        card_ref=source.redacted_ref,
        card_digest=source.redacted_digest,
        decision_digest=proof.fingerprint(),
        asset_kind="I10",
    )
    ports = Ports(
        transaction=registry.transaction,
        source=lambda *_: source,
        assessment=lambda *_: outcome,
        proof=lambda *_: proof,
        adopt=lambda *_: adopted,
    )
    svc = Experiences(fx.access, ports)
    created = svc.apply(None, source.request, "propose")
    identifier = created.candidate_id
    assert svc.apply(None, source.request, "propose") == created
    with pytest.raises(DomainError):
        svc.apply(None, source.request, "duplicate")
    outcome = outcome.model_copy(update={"candidate_digest": created.subject_digest})
    evaluation = Evaluate(expected_revision=1, evaluation_id=outcome.evaluation_id)
    evaluated = svc.apply(identifier, evaluation, "score")
    assert evaluated == svc.get(identifier)
    if change.startswith("receipt_"):
        # 评价完成后，合法重放提案应获得原始第一版，不是当前第二版。
        assert svc.apply(None, source.request, "propose") == created
        mismatch = {
            "receipt_state": {"state": "accepted", "asset_revision_id": uuid4()},
            "receipt_digest": {"subject_digest": "f" * 64},
            "receipt_candidate": {"candidate_id": uuid4()},
        }[change]
        altered = created.model_copy(update=mismatch)
        with fx.engine.begin() as conn:
            altered_id = conn.scalar(
                text("""
                UPDATE experience_command SET receipt=CAST(:receipt AS jsonb)
                WHERE tenant_id=:tenant AND candidate_id=:candidate
                  AND operation='experience.propose'
                RETURNING candidate_id
            """),
                dict(receipt=altered.model_dump_json(), tenant=fx.tenant, candidate=identifier),
            )
            assert altered_id == identifier
        with pytest.raises(DomainError) as exc:
            svc.apply(None, source.request, "propose")
        assert exc.value.code == ErrorCode.VERSION_CONFLICT
        assert svc.get(identifier) == evaluated
        return
    with pytest.raises(DomainError):
        svc.apply(identifier, evaluation, "stale")
    proof = proof.model_copy(update={"subject_digest": evaluated.subject_digest})
    cmd = Decide(expected_revision=2, proof_id=proof.proof_id)
    with pytest.raises(DomainError):
        svc.apply(identifier, cmd, "approve")
    fx.actor = uuid4()
    fx.jti = uuid4().hex
    fx.grant(fx.project)
    access = fx.authenticate(fx.engine, fx.jti, uuid4())
    second = WorkflowRegistry(fx.engine, access, NodeCatalog())
    proof = proof.model_copy(update={"reviewer": fx.actor})
    review = Experiences(
        access,
        Ports(
            transaction=second.transaction,
            source=ports.source,
            assessment=ports.assessment,
            proof=ports.proof,
            adopt=ports.adopt,
        ),
    )
    with pytest.raises(DomainError):
        review.apply(identifier, cmd, "approve")
    assert review.get(identifier) == evaluated
    adopted = adopted.model_copy(update={"decision_digest": proof.fingerprint()})
    if change == "rollback":
        original = outcome

        def revoke_during_adoption(*_):
            """模拟 I10 登记结束时另一个事务撤销评测依据。

            登记返回的引用没有变化，必须通过实时复查发现撤回。
            """
            nonlocal outcome
            outcome = outcome.model_copy(update={"safety": "fail"})
            return adopted

        blocked = Experiences(
            access, replace(ports, transaction=second.transaction, adopt=revoke_during_adoption)
        )
        with pytest.raises(DomainError) as denied:
            blocked.apply(identifier, cmd, "approve")
        assert denied.value.code == ErrorCode.EVIDENCE_REVOKED
        outcome = original
        assert review.get(identifier) == evaluated
    accepted = review.apply(identifier, cmd, "approve")
    assert accepted.state == "accepted" and accepted.asset_revision_id == adopted.revision_id
    assert review.apply(identifier, cmd, "approve") == accepted
    # 同一个已通过的审核命令不得在签核、来源或安全评测撤回后继续返回成功。
    if change == "source":
        source = source.model_copy(update={"permission_ref": uuid4()})
    elif change == "evaluation":
        outcome = outcome.model_copy(update={"safety": "fail"})
    elif change == "revoked":
        proof = proof.model_copy(update={"verdict": "reject"})
    else:
        proof = proof.model_copy(update={"expires_at": now})
    with pytest.raises(DomainError) as replay:
        review.apply(identifier, cmd, "approve")
    assert replay.value.code == ErrorCode.EVIDENCE_REVOKED
    with pytest.raises(DomainError) as stale:
        review.get(identifier)
    assert stale.value.code == ErrorCode.EVIDENCE_REVOKED
