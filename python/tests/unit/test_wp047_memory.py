"""WP-047 记忆命令及范围的离线边界。

只标识合同覆盖点，PG 锁和权限必须在独立集成用例验证。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from industrial_ai.capabilities.memory.contracts import (
    Correction,
    Decision,
    MemoryRevision,
    MemoryScope,
    MemoryValue,
    Proposal,
    SourceField,
    SourceFields,
)
from industrial_ai.capabilities.memory.service import scope_hash
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.memory import memory_router


def _value() -> MemoryValue:
    """使用固定日期和随机引用构造不含正文的偏好。

    由用例显式传入时钟，避免依赖执行日期。
    """
    return MemoryValue(
        source_ref=uuid4(),
        source_hash="a" * 64,
        value_ref=uuid4(),
        value_hash="b" * 64,
        rule="preference",
        confidence="0.87",
        valid_to=datetime(2030, 1, 1, tzinfo=UTC),
    )


def test_scope_separates_every_identity_dimension() -> None:
    """同一来源不得跨租户、用户、项目、智能体、会话或用途复用。

    保持其他字段相同，逐一改变隔离维度。
    """
    t, p, u = uuid4(), uuid4(), uuid4()
    s = MemoryScope(kind="session", agent_id=uuid4(), purpose="qa", session_id=uuid4())
    hashes = {
        scope_hash(t, p, u, s),
        scope_hash(uuid4(), p, u, s),
        scope_hash(t, uuid4(), u, s),
        scope_hash(t, p, uuid4(), s),
        *(
            scope_hash(t, p, u, s.model_copy(update={name: value}))
            for name, value in (
                ("agent_id", uuid4()),
                ("session_id", uuid4()),
                ("purpose", "other"),
            )
        ),
    }
    assert len(hashes) == 7
    with pytest.raises(ValidationError):
        MemoryScope.model_validate({**s.model_dump(), "kind": "project"})
    with pytest.raises(ValidationError):
        MemoryScope.model_validate({**s.model_dump(), "session_id": None})


def test_candidate_rules_expiration_and_immutable_tombstone() -> None:
    """有效期边界和业务类型都必须匹配，墓碑不能携带正文。

    模拟用户不能追加身份标识、秘密原文或异常置信度字段。
    """
    v = _value()
    s = MemoryScope(agent_id=uuid4(), purpose="qa", kind="preference")
    prior = v.valid_to - timedelta(seconds=1)
    v.require_live(s, prior)
    with pytest.raises(DomainError) as expired:
        v.require_live(s, v.valid_to)
    assert expired.value.code == ErrorCode.REVOKED
    with pytest.raises(DomainError):
        v.require_live(s.model_copy(update={"kind": "long_term"}), prior)
    for extra in ({"confidence": "1.2"}, {"owner_id": uuid4()}, {"text": "未批准文本"}):
        with pytest.raises(ValidationError):
            MemoryValue.model_validate({**v.model_dump(), **extra})
    with pytest.raises(ValidationError):
        MemoryRevision(
            memory_id=uuid4(),
            revision=2,
            state="deleted",
            value=v,
            valid_from=prior,
            decision_id=uuid4(),
            candidate_id=None,
        )
    with pytest.raises(ValidationError):
        Correction(expected_revision=1, action="disable", value=v)


def test_extract_exact_field_and_cap_retention() -> None:
    """只提取精确登记的字段，偏好保留上限不可由业务参数延长。

    重复字段与不存在的字段都不产生候选。
    """
    v = _value()
    scope = MemoryScope(agent_id=uuid4(), purpose="qa", kind="preference")
    item = SourceField(
        field_id=uuid4(),
        origin="explicit_preference",
        value_ref=v.value_ref,
        value_hash=v.value_hash,
        confidence=v.confidence,
    )
    source = SourceFields(
        source_ref=v.source_ref, source_hash=v.source_hash, retain_until=v.valid_to, fields=(item,)
    )
    assert (
        Proposal.from_source(source, scope, item.field_id, v.valid_to + timedelta(days=1)).value
        == v
    )
    with pytest.raises(DomainError):
        Proposal.from_source(source, scope, uuid4(), v.valid_to)
    with pytest.raises(DomainError):
        Proposal.from_source(
            source.model_copy(update={"fields": (item, item)}), scope, item.field_id, v.valid_to
        )


def test_explicit_resolution_and_revision_required() -> None:
    """出现竞争时必须明确合并，旧版不能覆盖新版。

    撤回和拒绝也需遵从最新的版本条件。
    """
    d = Decision(action="confirm", expected_revision=0)
    d.require_current(0, False)
    with pytest.raises(DomainError):
        d.require_current(0, True)
    Decision(action="merge", expected_revision=2).require_current(2, True)
    for action in ("merge", "confirm", "reject", "withdraw"):
        with pytest.raises(DomainError) as stale:
            Decision.model_validate({"action": action, "expected_revision": 1}).require_current(
                2, True
            )
        assert stale.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ValidationError):
        Decision.model_validate({"action": "merge", "expected_revision": True})


@pytest.mark.parametrize(
    "kind,origin,rule",
    [
        ("session", "fact_field", "fact"),
        ("project", "fact_field", "fact"),
        ("preference", "explicit_preference", "preference"),
        ("long_term", "experience_entry", "experience"),
    ],
)
def test_registered_extraction_stays_a_candidate(kind, origin, rule):
    """各类来源只生成待审核对象，不接受调用方自报操作者或自动确认。

    即使请求更长的保留期，也要遵从原件期限。
    """
    v = _value()
    scope = MemoryScope(
        kind=kind, agent_id=uuid4(), purpose="qa", session_id=uuid4() if kind == "session" else None
    )
    field = SourceField(
        field_id=uuid4(),
        origin=origin,
        value_ref=v.value_ref,
        value_hash=v.value_hash,
        confidence=v.confidence,
    )
    source = SourceFields(
        source_ref=v.source_ref, source_hash=v.source_hash, retain_until=v.valid_to, fields=(field,)
    )
    candidate = Proposal.from_source(source, scope, field.field_id, v.valid_to + timedelta(days=1))
    assert candidate.field_id == field.field_id and candidate.scope == scope
    assert candidate.value.valid_to == v.valid_to and candidate.value.rule == rule
    candidate.value.require_live(scope, v.valid_to - timedelta(seconds=1))
    for key in ("owner_id", "tenant_id", "project_id", "approved", "decision", "state"):
        with pytest.raises(ValidationError):
            Proposal.model_validate({**candidate.model_dump(), key: True})
    with pytest.raises(ValidationError):
        SourceField.model_validate({**field.model_dump(), "origin": "model_answer"})


def test_routes_reject_untrusted_scope_and_missing_authorization() -> None:
    """检查路由是否拒绝未授权读取和隐式提供的主体字段。

    被拒绝的无效请求不能进入服务工厂。
    """
    app = FastAPI()
    calls = []

    def factory(*args):
        """只记录被错误放行的工厂调用。

        正常情况下此处不应执行。
        """
        calls.append(True)
        raise AssertionError

    app.include_router(memory_router(factory))
    with TestClient(app) as client:
        assert len(client.get("/openapi.json").json()["paths"]) == 4
        assert client.get("/api/v1/memories").status_code == 401
        headers = {"Authorization": "Bearer synthetic"}
        assert client.get("/api/v1/memories?owner_id=1", headers=headers).status_code == 400
        assert (
            client.post(
                f"/api/v1/memory-candidates/{uuid4()}/decisions",
                headers=headers,
                json={"action": "confirm", "expected_revision": 0},
            ).status_code
            == 400
        )
    assert not calls
