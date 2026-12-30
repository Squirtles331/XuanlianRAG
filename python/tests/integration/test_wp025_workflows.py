"""WP-025 工作流定义和版本的真实 PG 事务接入。

复用合成租户的项目和授权设施，不依赖外部业务系统。
"""

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.contracts import (
    CreateWorkflow,
    NewRevision,
    WorkflowRevision,
)
from industrial_ai.runtime.workflow_definition.service import WorkflowRegistry
from tests.integration.test_wp019_registry import _RegistryFixture
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp025_workflows import example

pytestmark = pytest.mark.integration


def test_immutable_cas_layout_acl(fx: _RegistryFixture) -> None:
    """验证幂等重放、布局修订、同版本异义拒绝及对象撤权。

    复用旧凭据依然必须重新读取权限。
    """
    service = WorkflowRegistry(fx.engine, fx.access, NodeCatalog())
    cmd = CreateWorkflow(workflow_key="factory", name="演示")
    first = service.create(cmd, "create")
    assert service.create(cmd, "create") == first
    assert not service.list_workflows().items
    ref = first.workflow_id
    fx.grant(ref)
    body = example()
    add = NewRevision(expected_revision=1, revision=WorkflowRevision.model_validate(body))
    stored = service.revise(ref, add, "v1")
    assert service.revise(ref, add, "v1") == stored
    assert service.get(ref, stored.revision_id).semantic_digest == stored.semantic_digest
    with pytest.raises(DomainError):
        service.revise(ref, add, "stale")
    body["layout"] = {"entry": {"x": 0, "y": 99}}
    move = NewRevision(expected_revision=2, revision=WorkflowRevision.model_validate(body))
    moved = service.revise(ref, move, "v2")
    assert moved.semantic_digest == stored.semantic_digest
    assert not service.get(ref, stored.revision_id).revision.layout
    assert service.get(ref, moved.revision_id).revision.layout["entry"].y == 99
    body["nodes"][0]["timeout_ms"] = 100
    update = NewRevision(expected_revision=3, revision=WorkflowRevision.model_validate(body))
    with pytest.raises(DomainError) as err:
        service.revise(ref, update, "v3")
    assert err.value.code == ErrorCode.VERSION_CONFLICT
    fx.remove(ref)
    with pytest.raises(DomainError):
        service.get(ref, moved.revision_id)
