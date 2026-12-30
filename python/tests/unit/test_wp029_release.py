"""调试模式隔离和发布模板的离线合同用例。

局部运行计划不执行外发，也不构成真实验证记录。
"""

from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

import pytest
from tests.unit.test_wp025_workflows import example

from industrial_ai.contracts.errors import DomainError
from industrial_ai.platform.releases.contracts import ReleaseManifest, ReleaseState
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.compiler import Compiler
from industrial_ai.runtime.workflow_definition.contracts import WorkflowRevision, digest
from industrial_ai.runtime.workflow_definition.release import (
    Artifact,
    DebugGrant,
    DebugRequest,
    check_manifest,
    debug_plan,
)

pytestmark = pytest.mark.unit


def test_validation_is_static() -> None:
    """静态校验可以指定节点，拒绝输入对象。

    静态结果带独立水印。
    """
    catalog = NodeCatalog()
    ir = Compiler(catalog).compile(uuid4(), WorkflowRevision.model_validate(example()))
    req = DebugRequest(mode="validate", revision_id=uuid4(), node_id="entry")
    plan = debug_plan(ir, catalog, req)
    assert plan.watermark == "VALIDATE_ONLY" and not plan.release_evidence
    for change in ({"fixture_id": uuid4()}, {"node_id": "unknown"}):
        with pytest.raises(DomainError):
            debug_plan(ir, catalog, req.model_copy(update=change))


@pytest.mark.parametrize("mode", ["real_debug", "mock"])
def test_debug_isolated(mode: Literal["real_debug", "mock"]) -> None:
    """校验请求指纹、预算、命名空间及环境声明。

    调试许可不得换入其他输入或被重放为全图调试授权。
    """
    catalog = NodeCatalog()
    ir = Compiler(catalog).compile(uuid4(), WorkflowRevision.model_validate(example()))
    fixture = uuid4()
    req = DebugRequest(mode=mode, revision_id=uuid4(), node_id="entry", fixture_id=fixture)
    offline = mode == "mock"
    grant = DebugGrant(
        fixture_id=fixture,
        namespace="test" if offline else "debug",
        request_digest=digest([ir.fingerprint(), req.model_dump(mode="json")]),
        budget_id=None if offline else uuid4(),
        egress_id=None if offline else uuid4(),
    )
    plan = debug_plan(ir, catalog, req, grant)
    assert not (plan.production_write or plan.external_write or plan.release_evidence)
    assert plan.watermark == ("TEST_ONLY" if offline else "REAL_DEBUG")
    with pytest.raises(DomainError):
        debug_plan(ir, catalog, req.model_copy(update={"node_id": None}), grant)
    for change in (
        {"namespace": "debug" if offline else "test"},
        {"fixture_id": uuid4()},
        {"budget_id": uuid4() if offline else None},
        {"egress_id": uuid4() if offline else None},
    ):
        with pytest.raises(DomainError):
            debug_plan(ir, catalog, req, grant.model_copy(update=change))


def test_manifest_pins_exact_artifact() -> None:
    """仅接受通过审核且绑定相同来源和编译件的清单。

    即使旧清单内部一致，也不能将它用于新图或其他租户。
    """
    artifact = Artifact(
        workflow_id=uuid4(),
        revision_id=uuid4(),
        ir_digest="1" * 64,
        revision_digest="2" * 64,
        workflow_key="sample",
        version=1,
        dependencies=(),
    )
    tenant = uuid4()
    manifest = ReleaseManifest.model_validate({"tenant_id": tenant, **artifact.manifest()})
    with pytest.raises(DomainError):
        check_manifest(artifact, manifest, tenant)
    published = manifest.model_copy(
        update={
            "approved_at": datetime.now(UTC),
            "approval_expires_at": datetime.now(UTC) + timedelta(minutes=5),
            "approved_by": uuid4(),
            "state": ReleaseState.PUBLISHED,
            "content_digest": manifest.compute_digest(),
            "approved_digest": manifest.compute_digest(),
        }
    )
    check_manifest(artifact, published, tenant)
    now = datetime.now(UTC)
    for invalid in (
        {"manifest_id": UUID(int=0)},
        {"approved_at": now + timedelta(hours=1)},
        {"approved_at": now.replace(tzinfo=None)},
        {"approved_by": UUID(int=0)},
        {"approval_expires_at": None},
        {"approval_expires_at": now - timedelta(seconds=1)},
        {"approval_expires_at": now.replace(tzinfo=None)},
    ):
        with pytest.raises(DomainError):
            check_manifest(artifact, published.model_copy(update=invalid), tenant)
    for change in ({"ir_digest": "0" * 64}, {"revision_id": uuid4()}, {"version": 2}):
        with pytest.raises(DomainError):
            check_manifest(artifact.model_copy(update=change), published, tenant)
    with pytest.raises(DomainError):
        check_manifest(artifact, published, uuid4())


@pytest.mark.parametrize(
    "invalid", ["budget_id", "egress_id", "fixture_id", "semantic", "protocol"]
)
def test_debug_rejects_missing_authority_and_modified_ir(invalid: str) -> None:
    """调试批准绑定具体对象、修订语义和节点协议。

    即使授权端为错误的编译件生成了同一指纹，调试也不能继续。
    """
    catalog = NodeCatalog()
    ir = Compiler(catalog).compile(uuid4(), WorkflowRevision.model_validate(example()))
    fixture = UUID(int=0) if invalid == "fixture_id" else uuid4()
    req = DebugRequest(mode="real_debug", revision_id=uuid4(), fixture_id=fixture)
    if invalid == "semantic":
        ir = ir.model_copy(update={"semantic_digest": "0" * 64})
    elif invalid == "protocol":
        ir.node_digests["end"] = "0" * 64
    grant = DebugGrant(
        fixture_id=fixture,
        namespace="debug",
        request_digest=digest([ir.fingerprint(), req.model_dump(mode="json")]),
        budget_id=UUID(int=0) if invalid == "budget_id" else uuid4(),
        egress_id=UUID(int=0) if invalid == "egress_id" else uuid4(),
    )
    with pytest.raises(DomainError):
        debug_plan(ir, catalog, req, grant)
