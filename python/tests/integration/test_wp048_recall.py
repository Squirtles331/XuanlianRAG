"""WP-048 合成记忆与真实 PG 投影对账。

仅访问测试夹具的独立租户。使用固定的合成向量显式验证维度和匹配，
不通过外部服务执行推理，也不声明真实语义效果。
"""

from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import text

from industrial_ai.capabilities.memory.contracts import Decision
from industrial_ai.capabilities.memory.ranking import Embedding, RecallProfile
from industrial_ai.capabilities.memory.retrieval import MemoryRetrieval
from industrial_ai.capabilities.memory.service import scope_hash
from industrial_ai.contracts.errors import DomainError, ErrorCode
from tests.integration.test_wp047_memory import memory as memory

pytestmark = pytest.mark.integration


def _confirm(service, proposal, body):
    """在合成来源下为一个字段提取、审批和登记版本。

    由 M18 真实事务生成事件和待投递记录。
    """
    value = proposal.value.model_copy(update={"value_hash": sha256(body.encode()).hexdigest()})
    data = proposal.model_copy(update={"value": value, "field_id": uuid4()})
    offer = service.extract(data, uuid4().hex)
    return service.decide(
        offer.candidate_id, Decision(expected_revision=0, action="confirm"), uuid4().hex
    )


def _reader(svc, scope, body, *, dense=False):
    """同一范围使用独立的固定画像。

    测试向量仅验证投影和取回，词法测试不接入向量读取端。
    """
    profile = RecallProfile(
        agent_id=scope.agent_id,
        profile_id=uuid4(),
        revision=1,
        token_budget=100,
        space_id=uuid4() if dense else None,
        dimensions=2 if dense else None,
    )

    def vector(conn, access, selected, config, ref, expected):
        """返回已知的合成数据。

        不访问任何模型或网络。
        """
        return Embedding(space_id=config.space_id, input_hash=expected, vector=(0.6, 0.8))

    return MemoryRetrieval(
        svc,
        profile,
        lambda c, a, s, p, o: s == scope and p == profile,
        lambda c, a, s, v: (body, "D2_internal"),
        vector if dense else None,
    )


def _deliver(reader, scope, command):
    """查询本次提交产生的原始投递指纹。

    由消费者独立检查租户、范围和主记录版本。
    """
    with reader.service.engine.begin() as conn:
        checksum = conn.execute(
            text("SELECT payload_hash FROM outbox_event WHERE event_id=:evt"),
            {"evt": str(command.command_id)},
        ).scalar_one()
    return reader.consume(scope, command.command_id, checksum)


def test_semantic_scope_revoke_and_delete_without_waiting_for_projection(memory):
    """只有范围及版本匹配的授权数据可以进入语义模式。

    删除后立即停止召回，旧消息先于或晚于删除事件到达均不能复活。
    """
    fx, svc, p = memory
    body = "提要使用短句"
    reader = _reader(svc, p.scope, body, dense=True)
    saved = _confirm(svc, p, body)
    with pytest.raises(DomainError) as unavailable:
        reader.recall(p.scope, "简洁")
    assert unavailable.value.code == ErrorCode.INDEX_NOT_READY
    assert _deliver(reader, p.scope, saved)
    assert not _deliver(reader, p.scope, saved)
    assert reader.recall(p.scope, "简洁").slots[0].text == body
    with pytest.raises(DomainError) as invalid:
        reader.recall(p.scope.model_copy(update={"agent_id": uuid4()}), "简洁")
    assert invalid.value.code == ErrorCode.ACL_DENIED
    fx.remove(p.value.source_ref)
    with pytest.raises(DomainError) as revoked:
        reader.recall(p.scope, "简洁")
    assert revoked.value.code == ErrorCode.ACL_DENIED
    deleted = svc.delete(saved.memory_id, 1, "delete")
    assert not reader.recall(p.scope, "简洁").slots
    assert _deliver(reader, p.scope, deleted)
    assert not _deliver(reader, p.scope, saved)
    with fx.engine.begin() as conn:
        target = conn.execute(
            text("""
            SELECT state,revision,vector FROM memory_projection WHERE memory_id=:id
        """),
            {"id": saved.memory_id},
        ).one()
    assert tuple(target) == ("deleted", 2, None)


def test_unseen_event_after_delete_and_bad_checksum(memory):
    """删除前未投递的首版不能写入已撤销的投影。

    摘要异常不会提交幂等回执，后续正确事件仍可处理。
    """
    _fx, svc, p = memory
    body = "以表格展示"
    reader = _reader(svc, p.scope, body)
    saved = _confirm(svc, p, body)
    assert reader.recall(p.scope, "表格").reserved == len(body.encode())
    deleted = svc.delete(saved.memory_id, 1, "delete")
    assert not _deliver(reader, p.scope, saved)
    with pytest.raises(DomainError) as conflict:
        reader.consume(p.scope, deleted.command_id, "a" * 64)
    assert conflict.value.code == ErrorCode.VERSION_CONFLICT
    assert _deliver(reader, p.scope, deleted)
    assert not reader.recall(p.scope, "表格").slots


def test_checkpoint_reconciliation_across_pages_and_delayed_orphans(memory):
    """两端分别超过两页，恢复续扫须保留独立游标及同版冲突。

    不同的键顺序不能误删已确认项。首次只隔离，超过保留窗口后再次检查再删。
    """
    fx, svc, p = memory
    body = "周五交付"
    reader = _reader(svc, p.scope, body)
    receipts = [_confirm(svc, p, body) for _ in range(7)]
    for item in receipts[:6]:
        assert _deliver(reader, p.scope, item)
    bound = scope_hash(fx.tenant, fx.project, fx.actor, p.scope)
    with fx.engine.begin() as conn:
        conn.execute(
            text("""
            UPDATE memory_projection SET revision_hash=:hash WHERE memory_id=:memory
        """),
            {"hash": "0" * 64, "memory": receipts[0].memory_id},
        )
        for _ in range(3):
            conn.execute(
                text("""
                INSERT INTO memory_projection
                    (scope_hash,memory_id,revision,revision_hash,state,trace_id)
                VALUES (:scope,:key,1,:hash,'active',:trace)
            """),
                {"scope": bound, "key": uuid4(), "hash": "b" * 64, "trace": uuid4()},
            )

    def scan(scan_id):
        """每步只读写一页，采用固定扫描标识继续未完成的工作。

        重建对象模拟进程退出后仅依赖主库高水位和游标继续。
        """
        for _ in range(20):
            resumed = MemoryRetrieval(svc, reader.profile, reader.guard, reader.content)
            result = resumed.reconcile(
                p.scope, scan_id, orphan_delay=timedelta(days=1), page_size=2
            )
            if result.done:
                return result
        raise AssertionError("对账没有结束")

    first = uuid4()
    result = scan(first)
    assert result.sources == 7 and result.targets >= 9 and result.pages >= 9
    assert result.missing == 1 and result.conflicts == 1
    assert result.orphaned == 3 and result.purged == 0
    assert scan(first) == result
    with fx.engine.begin() as conn:
        conn.execute(
            text("""
            UPDATE memory_projection SET orphaned_at=clock_timestamp()-interval '2 days'
            WHERE scope_hash=:scope AND orphaned_at IS NOT NULL
        """),
            {"scope": bound},
        )
    retry = scan(uuid4())
    assert retry.purged == 3 and retry.conflicts == 1 and retry.missing == 0
    with fx.engine.begin() as conn:
        keys = conn.execute(
            text("""
            SELECT memory_id FROM memory_projection WHERE scope_hash=:scope
        """),
            {"scope": bound},
        ).scalars()
        assert set(keys) == {r.memory_id for r in receipts}


@pytest.mark.parametrize("path", ["recall", "projection"])
@pytest.mark.parametrize("revoked", ["profile", "source", "value", "project"])
def test_authority_changes_during_memory_io(memory, path, revoked):
    """正文或向量读取期间插入新策略时禁止交付或持久化。

    使用另一个真实事务升级 ACL。原有共享锁无法覆盖新版本记录。
    """
    fx, svc, proposal = memory
    body = "每周汇总"
    saved = _confirm(svc, proposal, body)
    reader = _reader(svc, proposal.scope, body, dense=path == "projection")
    active = [True]
    original = reader.content if path == "recall" else reader.vectors

    def read(*args):
        """读取成功后撤权，单独验证最后一步复核。

        画像和基础资源各自有独立的权限来源。
        """
        result = original(*args)
        if revoked == "profile":
            active.clear()
        else:
            resource = {
                "source": proposal.value.source_ref,
                "value": proposal.value.value_ref,
                "project": fx.project,
            }[revoked]
            with fx.engine.begin() as tx:
                tx.execute(
                    text("""
                    INSERT INTO resource_acl(id,tenant_id,project_id,resource_id,
                        subject_id,actions,policy_revision)
                    VALUES(:id,:tenant,:project,:resource,:actor,'[]',2)
                """),
                    dict(
                        id=uuid4(),
                        tenant=fx.tenant,
                        project=fx.project,
                        resource=resource,
                        actor=fx.actor,
                    ),
                )
        return result

    reader.guard = lambda *_: bool(active)
    if path == "recall":
        reader.content = read
    else:
        reader.vectors = read
    with pytest.raises(DomainError) as exc:
        if path == "recall":
            reader.recall(proposal.scope, "汇总")
        else:
            _deliver(reader, proposal.scope, saved)
    assert exc.value.code == ErrorCode.ACL_DENIED
    with fx.engine.begin() as tx:
        assert not tx.scalar(
            text("SELECT 1 FROM memory_projection WHERE memory_id=:id"), {"id": saved.memory_id}
        )
        assert not tx.scalar(
            text("SELECT 1 FROM inbox_receipt WHERE tenant_id=:t AND event_id=:id"),
            {"t": str(fx.tenant), "id": str(saved.command_id)},
        )
