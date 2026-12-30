"""N19 原始派发、独立审核和正式成果在同一事务的联合验证。

仅用专用 PostgreSQL、合成租户和测试对象存储。人工节点的通过字段不授予真实签核。
"""

from hashlib import sha256
from uuid import uuid4

import pytest
from sqlalchemy import text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.delivery import ArtifactRequest
from industrial_ai.runtime.workflow_engine.publication import prepare_handover
from tests.integration.test_wp019_registry import fx as fx
from tests.integration.test_wp060_artifact import scoped_delivery as scoped_delivery
from tests.unit.test_wp065_publication import artifact_job

pytestmark = pytest.mark.integration


@pytest.fixture()
def publication(fx, scoped_delivery):
    """固定一个已授权项目和实际审核报告，初始尚无独立决定。

    命令标识由测试范围内的任务派发固定，不能在恢复时更换。
    """
    svc, doc, approval, _, _ = scoped_delivery
    draft = svc.draft(
        doc.material_id, ArtifactRequest(revision=doc.revision, format="docx"), uuid4()
    )
    catalog, ir, batch, job = artifact_job(
        fx.actor,
        fx.tenant,
        fx.project,
        doc.material_id,
        doc.digest(),
        draft.id,
        approval.report_id,
        approval.proof,
    )
    current = [job]

    def read(conn, run, step):
        """核对调用发生在所给事务，模拟原始任务派发的权威读取。

        允许用例替换发生号对应的命令以演练迟到回执。
        """
        assert conn.in_transaction() and run == job.request.run_id and step == job.request.step_id
        return ir, batch, current[0]

    def prepare():
        """每次从同一任务和步骤重建，不传递前次文件对象。

        实际渲染、复核、上传和去重由正式交付服务完成。
        """
        return prepare_handover(
            svc, job.request.run_id, job.request.step_id, catalog=catalog, read=read
        )

    return job, current, prepare


def test_gate_recovery_and_atomic_result(fx, scoped_delivery, publication):
    """签核缺失不能上传，父事务回滚不登记，重启后按原命令可恢复。

    测试对象以命令号去重，已登记重放不应再次上传或生成新成果。
    """
    svc, doc, approval, files, review = scoped_delivery
    job, _, prepare = publication
    with pytest.raises(DomainError) as missing:
        prepare()
    assert missing.value.code == ErrorCode.REVIEW_BLOCKED
    assert set(files) == {job.draft_id}
    decision = review.decide(doc, approval.report_id, approval.proof)
    pending = prepare()
    assert set(files) == {job.draft_id, job.command_id}
    assert pending.output.ref == job.command_id
    assert pending.output.digest == sha256(files[job.command_id]).hexdigest()
    with pytest.raises(DomainError):
        svc.inspect(job.command_id)
    with pytest.raises(DomainError) as stale, fx.engine.begin() as conn:
        pending.record(conn, pending.run_id, pending.output.ref, pending.output.digest)
        assert (
            conn.scalar(
                text("SELECT decision_hash FROM artifact_publication WHERE id=:id"),
                {"id": job.command_id},
            )
            == decision.digest()
        )
        raise DomainError(ErrorCode.STALE_FENCE, "合成父任务提交栅栏已过期")
    assert stale.value.code == ErrorCode.STALE_FENCE
    with fx.engine.begin() as conn:
        assert not conn.scalar(text("SELECT 1 FROM artifact WHERE id=:id"), {"id": job.command_id})
    recovered = prepare()
    assert recovered.output == pending.output
    with fx.engine.begin() as conn:
        receipt = recovered.commit(conn)
    assert receipt.outputs() == {"artifact": str(job.command_id)}
    assert (
        receipt.file_digest == pending.output.digest
        and receipt.decision_digest == decision.digest()
    )
    assert svc.download(job.command_id)[1] == files[job.command_id]
    svc.upload = lambda *_: pytest.fail("已登记回执不应重复上传")
    replay = prepare()
    with fx.engine.begin() as conn:
        assert replay.commit(conn) == receipt
    svc.revoke(job.command_id, uuid4())
    with pytest.raises(DomainError):
        prepare()


@pytest.mark.parametrize("change", ["signature", "run", "acl"])
def test_gate_or_task_drift_after_upload(fx, scoped_delivery, publication, change):
    """正式文件上传后签核、任务或授权变化都必须终止登记。

    已上传文件仅作为隔离候选存在，无法通过成果代理读取。
    """
    svc, doc, approval, files, review = scoped_delivery
    job, current, prepare = publication
    decision = review.decide(doc, approval.report_id, approval.proof)
    pending = prepare()
    if change == "signature":
        svc.gate.signed = lambda *_: decision.model_copy(update={"action": "reject"})
    elif change == "run":
        current[0] = job.model_copy(update={"command_id": uuid4()})
    else:
        fx.remove(doc.material_id)
    with pytest.raises(DomainError), fx.engine.begin() as conn:
        pending.commit(conn)
    assert job.command_id in files
    with fx.engine.begin() as conn:
        assert not conn.scalar(text("SELECT 1 FROM artifact WHERE id=:id"), {"id": job.command_id})
