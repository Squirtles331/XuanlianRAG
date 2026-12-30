"""WP-047 合成授权与真实 PG 事务测试。

通过已迁移的专用测试库验证候选、冲突、版本、ACL 和同事务投影。
"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.capabilities.memory.contracts import (
    Correction,
    Decision,
    MemoryScope,
    MemoryValue,
    Proposal,
)
from industrial_ai.capabilities.memory.service import MemoryService
from industrial_ai.contracts.errors import DomainError, ErrorCode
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


def test_application_reauthorizes_each_memory_command(memory):
    """实际应用工厂经 M01、M18 完成候选确认、幂等重放和删除。

    请求仅携带作用域。撤权后相同凭据和查询不能再次读取记忆。
    """
    fx, svc, proposal = memory
    settings = Settings(
        _env_file=None, environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]
    )
    with pytest.raises(ValueError, match="认证"):
        create_app(settings, memory_policy=svc.policy)
    app = create_app(settings, agent_access=fx.authenticate, memory_policy=svc.policy)
    candidate = svc.extract(proposal, "from-service")
    params = proposal.scope.model_dump(mode="json", exclude_none=True)
    uri = "/api/v1/memories"
    review = f"/api/v1/memory-candidates/{candidate.candidate_id}/decisions"
    with TestClient(app, headers={"Authorization": "Bearer " + fx.jti}) as client:
        assert client.get(uri, params=params).json()["items"] == []
        listed = client.get("/api/v1/memory-candidates", params=params)
        assert listed.status_code == 200 and len(listed.json()["items"]) == 1
        data = {"expected_revision": 0, "action": "confirm"}
        assert client.post(review, json=data).status_code == 400
        headers = {"Idempotency-Key": "confirm-once"}
        receipt = client.post(review, headers=headers, json=data)
        assert receipt.status_code == 200 and receipt.json()["revision"] == 1
        assert client.post(review, headers=headers, json=data).json() == receipt.json()
        assert len(client.get(uri, params=params).json()["items"]) == 1
        removed = client.delete(
            uri + "/" + str(candidate.memory_id),
            params={"expected_revision": 1},
            headers={"Idempotency-Key": "delete-once"},
        )
        assert removed.status_code == 200 and removed.json()["revision"] == 2
        assert client.get(uri, params=params).json()["items"] == []
        fx.remove(fx.project)
        assert client.get(uri, params=params).status_code == 403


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


@pytest.mark.security
@pytest.mark.parametrize("dimension", ["tenant", "project", "owner"])
def test_private_key_cannot_be_borrowed_with_source_permissions(memory, dimension):
    """即使显式开放相同的原件、字段和项目，主体边界也不允许复用他人记录。

    两个已验签请求只改变一个范围字段，分别构造候选和生效版。
    """
    fx, service, proposal = memory
    offer = service.extract(proposal, "original")
    confirm = Decision(expected_revision=0, action="confirm")
    service.decide(offer.candidate_id, confirm, "adopt")
    pending = service.extract(proposal, "compete")
    other = _RegistryFixture(fx.engine)
    other.tenant = uuid4() if dimension == "tenant" else fx.tenant
    other.project = uuid4() if dimension == "project" else fx.project
    other.actor = uuid4() if dimension == "owner" else fx.actor
    for resource in (other.project, proposal.value.source_ref, proposal.value.value_ref):
        other.grant(resource)
    access = other.authenticate(fx.engine, other.jti, uuid4())
    independent = MemoryService(fx.engine, access, lambda *args: True)
    assert independent.records(proposal.scope).items == ()
    assert independent.candidates(proposal.scope).items == ()
    own = independent.extract(proposal, "original")
    assert own.memory_id != offer.memory_id and own.candidate_id != offer.candidate_id
    with pytest.raises(DomainError) as stolen:
        independent.decide(
            pending.candidate_id, Decision(expected_revision=1, action="merge"), "steal"
        )
    assert stolen.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(DomainError) as removed:
        independent.delete(offer.memory_id, 1, "remove")
    assert removed.value.code == ErrorCode.ACL_DENIED
    assert service.records(proposal.scope).items[0].revision == 1
    assert service.candidates(proposal.scope).items[0].candidate_id == pending.candidate_id


@pytest.mark.security
@pytest.mark.parametrize("dimension", ["agent_id", "session_id", "purpose"])
def test_session_scope_never_adopts_a_neighbor(memory, dimension):
    """同一用户同时有两个会话的权限，也不能跨会话合并候选。

    在全域可用和单域授权两种策略下，分别核对返回页及直接命令。
    """
    fx, _, proposal = memory
    left = MemoryScope(kind="session", purpose="qa", session_id=uuid4(), agent_id=uuid4())
    right = left.model_copy(update={dimension: "analysis" if dimension == "purpose" else uuid4()})
    shared = MemoryService(fx.engine, fx.access, lambda *args: True)
    original = shared.extract(proposal.model_copy(update={"scope": left}), "left")
    neighbor = shared.extract(proposal.model_copy(update={"scope": right}), "right")
    assert original.memory_id != neighbor.memory_id
    assert [c.memory_id for c in shared.candidates(right).items] == [neighbor.memory_id]
    assert not shared.records(left).items and not shared.records(right).items
    limited = MemoryService(fx.engine, fx.access, lambda conn, access, scope, *a: scope == right)
    adopt = Decision(expected_revision=0, action="confirm")
    with pytest.raises(DomainError) as denied:
        limited.decide(original.candidate_id, adopt, "forbidden")
    assert denied.value.code == ErrorCode.ACL_DENIED
    limited.decide(neighbor.candidate_id, adopt, "right-adopt")
    assert shared.records(left).items == ()
    assert shared.records(right).items[0].memory_id == neighbor.memory_id


@pytest.mark.security
@pytest.mark.parametrize(
    "operation,resource",
    [
        ("extract", "source"),
        ("confirm", "value"),
        ("confirm", "project"),
        ("correct", "source"),
        ("records", "project"),
        ("records", "value"),
        ("candidates", "source"),
    ],
)
def test_policy_upgrade_blocks_current_transaction(memory, operation, resource):
    """策略端口执行中另一连接追加更高版本的撤权。

    先前取得的授权行锁不足以阻断新版本。禁止交付本页、保留新候选
    或提交带失效数据的版本，已提交事件也不能额外增长。
    """
    fx, original, proposal = memory
    targets = {
        "source": proposal.value.source_ref,
        "value": proposal.value.value_ref,
        "project": fx.project,
    }
    revoked = []

    def policy(conn, access, scope, action, field, value):
        """在已读取当前来源后撤销，模拟独立安全策略流。

        授权端口仍返回允许，迫使服务独立复核资源权。
        """
        if value is not None and not revoked:
            with fx.engine.begin() as external:
                external.execute(
                    text("""
                    INSERT INTO resource_acl(id,tenant_id,project_id,resource_id,
                        subject_id,actions,policy_revision)
                    VALUES(:id,:t,:p,:r,:a,'[]',2)
                """),
                    dict(id=uuid4(), t=fx.tenant, p=fx.project, r=targets[resource], a=fx.actor),
                )
            revoked.append(action)
        return True

    checked = MemoryService(fx.engine, fx.access, policy)
    approve = Decision(expected_revision=0, action="confirm")
    if operation != "extract":
        offer = original.extract(proposal, "extract")
    if operation in ("records", "correct"):
        original.decide(offer.candidate_id, approve, "approve")
    with pytest.raises(DomainError) as denial:
        if operation == "extract":
            checked.extract(proposal, "extract")
        elif operation == "confirm":
            checked.decide(offer.candidate_id, approve, "approve")
        elif operation == "correct":
            checked.change(
                offer.memory_id,
                Correction(expected_revision=1, action="correct", value=proposal.value),
                "edit",
            )
        elif operation == "records":
            checked.records(proposal.scope)
        else:
            checked.candidates(proposal.scope)
    assert revoked == [operation] and denial.value.code == ErrorCode.ACL_DENIED
    with fx.engine.begin() as conn:
        before = {"extract": 0, "confirm": 1, "candidates": 1, "correct": 2, "records": 2}[
            operation
        ]
        assert (
            conn.scalar(
                text("SELECT count(*) FROM memory_command WHERE tenant_id=:t"), dict(t=fx.tenant)
            )
            == before
        )
        assert conn.scalar(
            text("""
            SELECT count(*) FROM outbox_event WHERE tenant_id=:t AND aggregate_type='memory'
        """),
            dict(t=fx.tenant),
        ) == max(0, before - 1)


@pytest.mark.security
def test_expired_candidate_and_active_version_cannot_be_reused(memory):
    """以数据库时钟跨过同一截止点，未处理和已确认的版本同时离开可见页。

    确认、更正及提取重放都不能使原值重新出现。清理仍允许追加墓碑。
    """
    fx, service, proposal = memory
    with fx.engine.begin() as conn:
        expires = conn.scalar(text("SELECT clock_timestamp()+interval '3 seconds'"))
    value = proposal.value.model_copy(update={"valid_to": expires})
    limited = proposal.model_copy(update={"value": value})
    active = service.extract(limited, "short")
    service.decide(active.candidate_id, Decision(expected_revision=0, action="confirm"), "adopt")
    pending = service.extract(limited, "next")
    assert service.candidates(limited.scope).items[0].conflict
    assert len(service.records(limited.scope).items) == 1
    with fx.engine.begin() as conn:
        conn.execute(
            text("""
            SELECT pg_sleep(greatest(0, extract(epoch FROM (:until-clock_timestamp()))))
        """),
            dict(until=expires),
        )
    assert not service.records(limited.scope).items
    assert not service.candidates(limited.scope).items
    with pytest.raises(DomainError) as late:
        service.decide(pending.candidate_id, Decision(expected_revision=1, action="merge"), "late")
    assert late.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(DomainError) as expired:
        service.extract(limited, "short")
    assert expired.value.code == ErrorCode.REVOKED
    with pytest.raises(DomainError) as changed:
        service.change(
            active.memory_id,
            Correction(expected_revision=1, action="correct", value=proposal.value),
            "restore",
        )
    assert changed.value.code == ErrorCode.REVOKED
    assert service.delete(active.memory_id, 1, "delete").revision == 2
