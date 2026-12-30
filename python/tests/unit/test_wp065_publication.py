"""N19 受控工作流到任务回执和 M25 登记边界的本地校验。

使用实际固定图和调度提议。业务服务的事务和文件回读在专用 PG 用例执行。
"""

from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest
from tests.unit.test_compat_workflow import dispatch
from tests.unit.test_wp027_decisions import done
from tests.unit.test_wp030_driver import applied
from tests.unit.test_wp031_plans import fixture

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.plans import compile_plan
from industrial_ai.runtime.task_engine.leases import Output
from industrial_ai.runtime.workflow_engine.delivery import Delivery
from industrial_ai.runtime.workflow_engine.driver import RunView, WorkflowDriver
from industrial_ai.runtime.workflow_engine.publication import (
    PreparedHandover,
    PublicationDispatch,
    prepare_handover,
)

pytestmark = pytest.mark.unit


def artifact_job(actor, tenant, project, material, content, draft, report, proof):
    """由已编译的混合图和已提交前序结果产生 N19 派发。

    除受测签核与文件来源外，其他业务节点使用合成引用。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    catalog, ir, view, team = dispatch(auth, rev)
    view.steps.update(
        team=done({"result": {"outcomes": []}}),
        author=done({"material": str(material), "facts": []}),
        review=done({"findings": []}),
        sign=done({"decision": {"approved": True}}),
    )
    view = view.model_copy(update={"revision": 9})
    batches = []
    driver = WorkflowDriver(
        catalog,
        load=lambda _: RunView(workflow_id=ir.workflow_id, pin=team.pin, snapshot=view),
        resolve=lambda *_: ir,
        submit=lambda batch: batches.append(batch) or applied(batch),
        probe=lambda _: True,
    )
    driver.advance(view.run_id)
    (batch,) = batches
    assert batch.services[0].node_id == "deliver"
    target = Delivery(
        tenant_id=tenant,
        project_id=project,
        run_id=view.run_id,
        step_id=uuid4(),
        node_id="deliver",
        ir_digest=ir.fingerprint(),
        material_id=material,
        material_digest=content,
        report_id=report,
        proof_id=proof.ref,
        proof_digest=proof.digest_hex,
        format="docx",
    )
    return (
        catalog,
        ir,
        batch,
        PublicationDispatch(actor_id=actor, draft_id=draft, command_id=uuid4(), request=target),
    )


@pytest.mark.parametrize("mismatch", ["run", "ref", "digest"])
def test_record_refuses_foreign_checkpoint(mismatch):
    """M09 提交的运行或文件摘要不符时不能访问登记服务。

    任务回执由原始输出引用和文件实际摘要共同定位。
    """
    commit = Mock()
    output = Output(ref=uuid4(), digest="1" * 64)
    pending = PreparedHandover(uuid4(), output, commit)
    with pytest.raises(DomainError) as exc:
        pending.record(
            Mock(),
            uuid4() if mismatch == "run" else pending.run_id,
            uuid4() if mismatch == "ref" else output.ref,
            "2" * 64 if mismatch == "digest" else output.digest,
        )
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    commit.assert_not_called()


@pytest.mark.parametrize(
    "mismatch", ["tenant", "project", "actor", "step", "draft", "material", "approval"]
)
def test_reject_unbound_before_preparing_file(mismatch):
    """过期主体、步骤和输入不能借当前工作的 M25 授权准备对象。

    畸形审批摘要和草稿身份在读取对象前被拒绝。
    """
    artifacts = MagicMock()
    principal = artifacts.access.principal
    principal.principal_id = uuid4()
    principal.tenant_id = uuid4()
    artifacts.store.project = uuid4()
    catalog, ir, batch, job = artifact_job(
        principal.principal_id,
        principal.tenant_id,
        artifacts.store.project,
        uuid4(),
        "1" * 64,
        uuid4(),
        uuid4(),
        Mock(ref=uuid4(), digest_hex="2" * 64),
    )
    target = job.request
    if mismatch == "tenant":
        principal.tenant_id = uuid4()
    elif mismatch == "project":
        artifacts.store.project = uuid4()
    elif mismatch == "actor":
        principal.principal_id = uuid4()
    elif mismatch == "draft":
        job = job.model_copy(update={"command_id": job.draft_id})
    elif mismatch == "material":
        job = job.model_copy(update={"request": target.model_copy(update={"material_id": uuid4()})})
    elif mismatch == "approval":
        service = batch.services[0].model_copy(update={"permission_digest": "f" * 64})
        batch = batch.model_copy(update={"services": (service,)})
    with pytest.raises(DomainError):
        prepare_handover(
            artifacts,
            target.run_id,
            uuid4() if mismatch == "step" else target.step_id,
            catalog=catalog,
            read=lambda *_: (ir, batch, job),
        )
    artifacts.prepare_publication.assert_not_called()
