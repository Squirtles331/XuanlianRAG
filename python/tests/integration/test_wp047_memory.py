"""WP-047 合成授权与真实 PG 事务测试。

通过已迁移的专用测试库验证候选、冲突、版本、ACL 和同事务投影。
"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from industrial_ai.capabilities.memory.contracts import (
    Correction,
    Decision,
    MemoryScope,
    MemoryValue,
    Proposal,
)
from industrial_ai.capabilities.memory.service import MemoryService
from industrial_ai.contracts.errors import DomainError, ErrorCode
from sqlalchemy import create_engine, text

from tests.integration.test_wp019_registry import _RegistryFixture

pytestmark = pytest.mark.integration


@pytest.fixture()
def memory():
    """只使用显式指定的测试数据库，每次生成独立虚构租户。

    真实签名、项目 ACL 和内容访问检查由既有夹具及 M01 完成。
    """
    dsn = os.getenv("INDUSTRIAL_TEST_PG_URL")
    if not dsn:
        pytest.skip("缺少显式测试数据库")
    engine = create_engine(dsn)
    try:
        fx = _RegistryFixture(engine)
        scope = MemoryScope(agent_id=uuid4(), purpose="qa", kind="preference")
        value = MemoryValue(
            source_ref=uuid4(),
            source_hash="a" * 64,
            value_ref=uuid4(),
            value_hash="b" * 64,
            rule="preference",
            confidence="0.8",
            valid_to=datetime.now(UTC) + timedelta(minutes=5),
        )
        fx.grant(value.source_ref)
        fx.grant(value.value_ref)

        def policy(conn, access, selected, operation, field, binding):
            """仅允许本测试租户选定的智能体范围。

            内容仍需通过资源 ACL 检查。
            """
            return access.principal.tenant_id == fx.tenant and selected == scope

        service = MemoryService(engine, fx.access, policy)
        yield fx, service, Proposal(field_id=uuid4(), scope=scope, value=value)
    finally:
        engine.dispose()


def test_memory_lifecycle_and_tombstone(memory):
    """确认、修订和删除均递增版本，重复命令不重复写入或投影。

    删除时未审完的旧候选不得在删除后被采纳。
    """
    fx, svc, proposal = memory
    with ThreadPoolExecutor(3) as pool:
        receipts = list(pool.map(lambda _: svc.extract(proposal, "offer"), range(3)))
    offer = receipts[0]
    assert receipts.count(offer) == 3
    assert svc.records(proposal.scope).items == ()
    assert not svc.candidates(proposal.scope).items[0].conflict
    approve = Decision(expected_revision=0, action="confirm")
    receipt = svc.decide(offer.candidate_id, approve, "decide")
    assert svc.decide(offer.candidate_id, approve, "decide") == receipt
    assert svc.records(proposal.scope).items[0].revision == 1
    assert svc.candidates(proposal.scope).items == ()
    changed = proposal.value.model_copy(update={"value_ref": uuid4(), "value_hash": "c" * 64})
    fx.grant(changed.value_ref)
    edit = Correction(expected_revision=1, action="correct", value=changed)
    assert svc.change(offer.memory_id, edit, "update").revision == 2
    with pytest.raises(DomainError) as stale:
        svc.change(offer.memory_id, edit, "update-again")
    assert stale.value.code == ErrorCode.VERSION_CONFLICT
    pending = svc.extract(proposal, "second")
    assert svc.candidates(proposal.scope).items[0].conflict
    receipt = svc.delete(offer.memory_id, 2, "delete")
    assert receipt.revision == 3 and svc.delete(offer.memory_id, 2, "delete") == receipt
    assert not svc.records(proposal.scope).items
    assert not svc.candidates(proposal.scope).items
    with pytest.raises(DomainError):
        svc.decide(pending.candidate_id, Decision(expected_revision=3, action="merge"), "stale")
    with fx.engine.begin() as conn:
        events = conn.execute(
            text("""
            SELECT aggregate_version,operation FROM outbox_event
            WHERE tenant_id=:tenant AND aggregate_id=:id ORDER BY aggregate_version
        """),
            {"tenant": fx.tenant, "id": offer.memory_id},
        ).all()
    assert events == [(1, "memory.active"), (2, "memory.active"), (3, "memory.deleted")]


def test_conflict_scope_and_current_permissions(memory):
    """同键竞争只能显式解决，分页不重复项目，撤权后不能继续交付。

    失去原件读取权时，已确认的偏好仍允许按策略停用。
    """
    fx, svc, proposal = memory
    a = svc.extract(proposal, "a")
    b = svc.extract(proposal, "b")
    page = svc.candidates(proposal.scope, limit=1)
    assert page.items[0].conflict and page.next_cursor
    other = svc.candidates(proposal.scope, cursor=page.next_cursor, limit=1)
    assert other.items[0].conflict and not other.next_cursor
    with pytest.raises(DomainError):
        svc.decide(a.candidate_id, Decision(expected_revision=0, action="confirm"), "conflict")
    svc.decide(a.candidate_id, Decision(expected_revision=0, action="merge"), "select")
    svc.decide(b.candidate_id, Decision(expected_revision=1, action="reject"), "reject")
    with pytest.raises(DomainError) as denied:
        svc.records(proposal.scope.model_copy(update={"agent_id": uuid4()}))
    assert denied.value.code == ErrorCode.ACL_DENIED
    fx.remove(proposal.value.source_ref)
    with pytest.raises(DomainError) as revoked:
        svc.records(proposal.scope)
    assert revoked.value.code == ErrorCode.ACL_DENIED
    svc.change(a.memory_id, Correction(expected_revision=1, action="disable"), "disable")
    assert not svc.records(proposal.scope).items
