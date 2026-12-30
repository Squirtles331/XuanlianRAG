"""纠错案例的受权范围、审批和上游 API 合同。

合成数据用于验证控制分支，不代表外部客户、业务方法或实际签核。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError
from industrial_ai.industry.assets.experience import (
    Assessment,
    Candidate,
    Decide,
    Decision,
    Evaluate,
    Propose,
    Source,
    approve,
    check_source,
    evaluate,
)
from industrial_ai.interfaces.experience import upstream_router

pytestmark = pytest.mark.unit


def proposal() -> Candidate:
    """构建已脱敏的单智能体测试案例。

    仅使用随机生成的测试编号和固定摘要。
    """
    agent = uuid4()
    request = Propose(feedback_id=uuid4(), asset_id=uuid4(), asset_revision=1)
    source = Source(
        tenant_id=uuid4(),
        project_id=uuid4(),
        author_id=uuid4(),
        request=request,
        run_id=uuid4(),
        result_id=uuid4(),
        expected_revision=7,
        correction_ref=uuid4(),
        correction_digest="1" * 64,
        category="wrong",
        redacted_ref=uuid4(),
        redacted_digest="2" * 64,
        permission_ref=uuid4(),
        origin_agent=agent,
        consumers=(agent,),
        asset_kind="I10",
    )
    return Candidate(candidate_id=uuid4(), creator=uuid4(), source=source)


def score(item: Candidate) -> Assessment:
    """模拟受权端口投影的固定测试字段。

    不调用实际评测系统。
    """
    return Assessment(
        evaluation_id=uuid4(),
        candidate_digest=item.fingerprint(),
        evidence_digest="3" * 64,
        covered_agents=item.source.consumers,
        samples=1,
        status="pass",
        safety="pass",
        synthetic=False,
    )


def test_isolation_and_coverage() -> None:
    """跨智能体未授权、评价覆盖不足和原文直接采纳全部拒绝。

    正确授权后仍需覆盖所有指定消费者。
    """
    candidate = proposal()
    src = candidate.source
    agents = (*src.consumers, uuid4())
    check_source(src, src.request, src.tenant_id, src.project_id)
    for change in (
        {"project_id": uuid4()},
        {"consumers": agents},
        {"redacted_ref": src.correction_ref},
        {"redacted_digest": src.correction_digest},
    ):
        with pytest.raises(DomainError):
            check_source(src.model_copy(update=change), src.request, src.tenant_id, src.project_id)
    shared = src.model_copy(update={"consumers": agents, "share_grant": uuid4()})
    check_source(shared, src.request, src.tenant_id, src.project_id)
    item = candidate.model_copy(update={"source": shared})
    outcome = score(item)
    command = Evaluate(expected_revision=1, evaluation_id=outcome.evaluation_id)
    for change in (
        {"covered_agents": src.consumers},
        {"candidate_digest": candidate.fingerprint()},
    ):
        with pytest.raises(DomainError):
            evaluate(item, command, outcome.model_copy(update=change))
    assert evaluate(item, command, outcome).summary().state == "evaluated"


@pytest.mark.parametrize("malformed", [{"samples": True}, {"samples": -1}, {"synthetic": 0}])
def test_corrupt_evaluation_is_not_a_candidate(malformed):
    """绑定正确的评价编号和摘要，也不能接受不符合合同的评价记录。

    内部服务复制更新会绕过严格整数与布尔校验，保存前必须重新验证。
    """
    candidate = proposal()
    outcome = score(candidate).model_copy(update=malformed)
    command = Evaluate(expected_revision=1, evaluation_id=outcome.evaluation_id)
    with pytest.raises(ValidationError):
        evaluate(candidate, command, outcome)


@pytest.mark.parametrize(
    "change",
    [
        {"samples": 0},
        {"synthetic": True},
        {"safety": "fail"},
        {"status": "blocked"},
        {"status": "fail"},
        {"status": "not_run"},
        {},
    ],
)
def test_approval(change: dict[str, object]) -> None:
    """只有精确版本、独立有效签名和完整评价可采纳。

    评价未通过时可以拒绝，不能批准。
    """
    candidate = proposal()
    outcome = score(candidate).model_copy(update=change)
    result = evaluate(
        candidate, Evaluate(expected_revision=1, evaluation_id=outcome.evaluation_id), outcome
    )
    reviewer = uuid4()
    now = datetime.now(UTC)
    proof = Decision(
        proof_id=uuid4(),
        reviewer=reviewer,
        subject_digest=result.fingerprint(),
        verdict="approve",
        signed_at=now,
        expires_at=now + timedelta(minutes=5),
    )
    cmd = Decide(expected_revision=2, proof_id=proof.proof_id)
    assert not approve(result, cmd, proof.model_copy(update={"verdict": "reject"}), reviewer, now)
    if change:
        with pytest.raises(DomainError):
            approve(result, cmd, proof, reviewer, now)
        return
    assert approve(result, cmd, proof, reviewer, now)
    for actor in (result.creator, result.source.author_id):
        with pytest.raises(DomainError):
            approve(result, cmd, proof.model_copy(update={"reviewer": actor}), actor, now)
    with pytest.raises(DomainError):
        approve(result, cmd, proof, reviewer, proof.expires_at)
    with pytest.raises(DomainError):
        approve(
            result,
            cmd,
            proof.model_copy(update={"subject_digest": candidate.fingerprint()}),
            reviewer,
            now,
        )


def test_upstream_schema() -> None:
    """检查受保护的写入合同及复用的 M09 事件流元数据。

    生成 OpenAPI 不得连接真实运行端。
    """
    app = FastAPI()
    app.include_router(upstream_router(lambda *_: pytest.fail(), lambda *_: pytest.fail()))
    paths = app.openapi()["paths"]
    for suffix in ("", "/{candidate_id}/evaluations", "/{candidate_id}/decisions"):
        operation = paths[f"/api/v1/experience-candidates{suffix}"]["post"]
        assert {"AgentBearer": []} in operation["security"]
        assert any(
            p["name"] == "Idempotency-Key" and p["required"] for p in operation["parameters"]
        )
    stream = paths["/api/v1/runs/{run_id}/events"]["get"]
    assert "text/event-stream" in stream["responses"]["200"]["content"]
    assert any(p["name"] == "Last-Event-ID" for p in stream["parameters"])
    with pytest.raises(ValidationError):
        Decide.model_validate({"proof_id": uuid4(), "expected_revision": 2, "approved": True})
