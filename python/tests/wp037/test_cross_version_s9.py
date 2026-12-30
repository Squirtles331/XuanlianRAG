"""S9 在连续版本恢复轨迹上检查授权重放、事件和第二项目隔离。

约束：复用 S8 轨迹与已有合成端口；不新增业务状态或只撤单版接口。
边界：域事件检查不代替 M01 拒绝审计或 PG outbox 持久化。
"""

from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import State
from tests.wp037.cross_version_support import evolve_versions


@pytest.mark.security
def test_s9_replay_authority_audit_other_project_and_document_tombstone(tmp_path: Path) -> None:
    """S9：恢复后的请求重放仍受当前授权，第二项目不可见，墓碑不因重新授权复活。

    约束：失败不产生成功事件；跨项目无正文/绑定/分页；同键重放不多写版本。
    边界：只使用已有整文档 invalidate，不裁定单版本领域撤销或跨项目共享。
    """
    flow = evolve_versions(tmp_path)
    h, trail = flow.h, flow.trail
    old, second, third = flow.versions
    context_b = h.context.model_copy(update={"project_id": uuid4(), "trace_id": uuid4()})
    space_b = h.space.model_copy(update={"id": uuid4(), "project_id": context_b.project_id})
    h.authority.allow(context_b, space_b)
    h.service.create_space(context_b, space_b)
    command_b = h.command()
    own_b = h.service.upload(context_b, space_b.id, command_b, b"version one")
    own_b = h.service.scan(context_b, own_b.id)
    h.index.build(own_b, b"version one")
    own_b = h.service.publish(context_b, own_b.id, own_b.row_version)
    assert own_b.sha256 == old.sha256 and own_b.blob_id != old.blob_id
    page = h.service.page_versions(h.context, h.space.id, document_id=old.document_id, limit=1)
    assert page.next_cursor is not None
    before = list(h.repository.state.events)
    for operation in [
        lambda: h.service.read(context_b, old.id, retrieval=True),
        lambda: h.service.read(context_b, third.id, retrieval=True),
        lambda: h.service.read_binding(context_b, flow.binding.id),
        lambda: h.service.bind(context_b, old.id, space_b.id),
        lambda: h.service.page_versions(context_b, h.space.id),
        lambda: h.service.page_versions(context_b, space_b.id, cursor=page.next_cursor),
        lambda: h.service.upload(context_b, h.space.id, flow.commands[1], b"version two"),
        lambda: h.service.read(context_b, uuid4(), retrieval=True),
    ]:
        with pytest.raises(DomainError) as error:
            operation()
        assert error.value.code == ErrorCode.ACL_DENIED
        assert all(v.filename not in error.value.message for v in flow.versions)
    assert h.repository.state.events == before
    assert {v.id for v in h.service.page_versions(context_b, space_b.id).items} == {own_b.id}
    assert {s.id for s in h.service.page_spaces(context_b, space_b.id).items} == {space_b.id}
    trail.record("second_project_same_bytes_separate_object_no_source_visibility", h)

    h.authority.grants.remove((h.context.tenant_id, h.context.actor_id, h.space.id, "upload"))
    replay_context = h.context.model_copy(update={"trace_id": uuid4()})
    before = list(h.repository.state.events)
    with pytest.raises(DomainError) as error:
        h.service.upload(replay_context, h.space.id, flow.commands[1], b"version two")
    assert error.value.code == ErrorCode.ACL_DENIED
    assert h.repository.state.events == before
    assert h.repository.state.versions[second.id] == second
    h.authority.allow(h.context, h.space, actions={"upload"})
    assert h.service.upload(replay_context, h.space.id, flow.commands[1], b"version two") == second
    assert h.repository.state.events == before
    assert len(h.repository.state.commands) == 4 and len(h.repository.state.versions) == 4
    trail.record("upload_grant_removed_replay_denied_restored_replay_no_new_event", h)

    h.authority.denied_versions.add(old.id)
    before = list(h.repository.state.events)
    with pytest.raises(DomainError) as error:
        h.service.read_binding(h.context, flow.binding.id)
    assert error.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(DomainError) as error:
        h.service.page_versions(
            h.context, h.space.id, document_id=old.document_id, cursor=page.next_cursor
        )
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    assert h.repository.state.events == before
    assert h.service.read(h.context, third.id, retrieval=True) == b"version three"
    assert h.repository.state.events[-1][2:] == (third.id, "retrieve", h.context.trace_id)
    assert h.repository.state.versions[old.id] == old
    trail.record("old_acl_denial_no_success_event_latest_retrieval_trace_recorded", h)

    denied = deepcopy(h.repository.state)
    with pytest.raises(DomainError) as error:
        h.service.invalidate(h.context, third.id)
    assert error.value.code == ErrorCode.ACL_DENIED
    assert h.repository.state == denied
    trail.record("old_acl_denial_blocks_document_revoke_without_mutation", h)

    h.authority.denied_versions.remove(old.id)
    h.service.invalidate(h.context, third.id)
    assert all(h.repository.state.versions[v.id].state == State.REVOKED for v in flow.versions)
    assert h.repository.state.versions[own_b.id] == own_b
    before = list(h.repository.state.events)
    for operation in [
        lambda: h.service.read(h.context, old.id, retrieval=True),
        lambda: h.service.read(h.context, third.id, retrieval=True),
        lambda: h.service.read_binding(h.context, flow.binding.id),
        lambda: h.service.upload(replay_context, h.space.id, flow.commands[0], b"version one"),
        lambda: h.service.upload(replay_context, h.space.id, flow.commands[1], b"version two"),
    ]:
        with pytest.raises(DomainError) as error:
            operation()
        assert error.value.code == ErrorCode.REVOKED
    with pytest.raises(DomainError) as error:
        h.service.page_versions(
            h.context, h.space.id, document_id=old.document_id, cursor=page.next_cursor
        )
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    assert h.repository.state.events == before
    assert not h.service.page_versions(h.context, h.space.id, document_id=old.document_id).items
    assert len(h.repository.state.commands) == 4 and len(h.repository.state.versions) == 4
    assert sum(e[3] == "revoke" for e in before) == 3
    assert h.service.read(context_b, own_b.id, retrieval=True) == b"version one"
    assert h.repository.state.events[-1][2:] == (own_b.id, "retrieve", context_b.trace_id)
    trail.record("document_tombstone_all_three_versions_reject_replay_project_b_unchanged", h)
    trail.save()
