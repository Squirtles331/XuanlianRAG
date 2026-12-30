"""M04 与工作流的 PG 授权绑定和在途固定版本验证。

临时租户只含合成测试工作流，未访问模型或真实业务。
"""

import pytest

from industrial_ai.contracts.errors import DomainError
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.compiler import Compiler
from industrial_ai.runtime.workflow_definition.contracts import (
    CreateWorkflow,
    NewRevision,
    WorkflowRevision,
)
from industrial_ai.runtime.workflow_definition.release import Bound, Selection, WorkflowPublisher
from industrial_ai.runtime.workflow_definition.service import WorkflowRegistry
from tests.integration.test_wp019_registry import _RegistryFixture
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp025_workflows import example

pytestmark = pytest.mark.integration


def test_binding_and_revoke(fx: _RegistryFixture) -> None:
    """检查 M04 活跃版本、历史回滚及重放时撤权。

    证据端口仅注入当前测试所允许的精确编译摘要。
    """
    catalog = NodeCatalog()
    registry = WorkflowRegistry(fx.engine, fx.access, catalog)
    verified: set[str] = set()
    publisher = WorkflowPublisher(
        registry,
        fx.m04,
        compiler=lambda conn: Compiler(catalog),
        dependencies=lambda conn, ir: (),
        verified=lambda conn, a: a.ir_digest in verified,
    )
    workflow = registry.create(CreateWorkflow(workflow_key="trial", name="试验"), "new").workflow_id
    fx.grant(workflow)
    requests = []
    for i in (1, 2):
        data = example()
        data["semantic_version"] = f"{i}.0.0"
        revision = registry.revise(
            workflow,
            NewRevision(expected_revision=i, revision=WorkflowRevision.model_validate(data)),
            f"add{i}",
        )
        selected = Selection(revision_id=revision.revision_id)
        assert not publisher.validate(workflow, selected).errors
        artifact = publisher.compile(workflow, selected, f"compile{i}")
        manifest = fx.manifest(artifact.manifest(), expected=i - 1)
        req = Bound(
            manifest_id=manifest, ir_digest=artifact.ir_digest, revision_id=revision.revision_id
        )
        with pytest.raises(DomainError):
            publisher.bind(workflow, req, f"bind{i}")
        verified.add(artifact.ir_digest)
        publisher.bind(workflow, req, f"bind{i}")
        requests.append(req)
    old = requests[0]
    with pytest.raises(DomainError):
        publisher.resolve(workflow, old, pinned=False)
    assert publisher.resolve(workflow, old, pinned=True).fingerprint() == old.ir_digest
    fx.m04.rollback(old.manifest_id, expected_row_version=2)
    publisher.bind(workflow, old, "rollback", rollback=True)
    assert publisher.resolve(workflow, old, pinned=False).fingerprint() == old.ir_digest
    fx.remove(old.manifest_id)
    with pytest.raises(DomainError):
        publisher.bind(workflow, old, "rollback", rollback=True)
