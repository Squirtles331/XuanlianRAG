"""S8 单条跨三版本、失败恢复、显式绑定、撤权与重放分页组合轨迹。

约束：复用既有端口/单项行为，不新增只撤销单版本的领域命令。
边界：旧版 ACL 撤回由合成授权端口表达；真实权限/PG/索引未验证。
"""

from pathlib import Path

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import State
from tests.wp037.cross_version_support import evolve_versions


@pytest.mark.integration
def test_s8_continuous_versions_recovery_binding_and_revocation(tmp_path: Path) -> None:
    """S8：两次版本更迭后撤回旧版权限，旧请求及快照不得恢复检索。

    约束：同请求不重复建版本，旧绑定不转向新版；拒绝不产生成功事件。
    边界：只检查 PUBLISHED 检索和绑定，不裁定 READY 普通读取。
    """
    flow = evolve_versions(tmp_path)
    h, trail = flow.h, flow.trail
    old, second, third = flow.versions
    page = h.service.page_versions(h.context, h.space.id, document_id=old.document_id, limit=1)
    assert page.next_cursor is not None
    h.authority.denied_versions.add(old.id)
    before = list(h.repository.state.events)
    for operation in [
        lambda: h.service.read(h.context, old.id, retrieval=True),
        lambda: h.service.read_binding(h.context, flow.binding.id),
        lambda: h.service.upload(h.context, h.space.id, flow.commands[0], b"version one"),
    ]:
        with pytest.raises(DomainError) as error:
            operation()
        assert error.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(DomainError) as error:
        h.service.page_versions(
            h.context, h.space.id, document_id=old.document_id, cursor=page.next_cursor, limit=1
        )
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    assert h.repository.state.events == before
    visible = h.service.page_versions(h.context, h.space.id, document_id=old.document_id).items
    assert {v.id for v in visible} == {second.id, third.id}
    assert h.repository.state.versions[old.id].state == State.PUBLISHED
    assert h.repository.state.bindings[flow.binding.id].version_id == old.id
    assert h.service.read(h.context, third.id, retrieval=True) == b"version three"
    assert len(h.repository.state.versions) == 3 and len(h.repository.state.commands) == 3
    for version in flow.versions:
        assert (
            sum(e[2] == version.id and e[3] == "quarantined" for e in h.repository.state.events)
            == 1
        )
        assert (
            sum(e[2] == version.id and e[3] == "published" for e in h.repository.state.events) == 1
        )
    trail.record("v1_acl_revoked_old_replay_snapshot_and_binding_denied_v3_usable", h)
    trail.save()
