"""跨工作包演练事实、材料、独立签核与正式成果的 PostgreSQL 链路。

使用合成材料、临时对象及两个独立的虚构身份，不调用外部模型或真实审批。
"""

from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.delivery import ArtifactRequest, Delivery, Publication
from industrial_ai.engines.fact.contracts import FactDecision
from industrial_ai.engines.fact.service import FactService
from industrial_ai.engines.fact.snapshots import Freeze, Selection, SnapshotService
from industrial_ai.engines.review.gate import ReviewGate, ReviewRule
from industrial_ai.engines.writing.editing import MaterialEditor, preview
from industrial_ai.engines.writing.material import Outline, Reference, Section
from industrial_ai.engines.writing.snapshots import SnapshotBinding
from industrial_ai.platform.security.contracts import Action
from tests.integration.test_wp055_facts import facts as facts
from tests.unit.test_wp058_editing import modify
from tests.unit.test_wp059_review import assessment_for, decision_for

pytestmark = pytest.mark.integration


@pytest.mark.security
@pytest.mark.parametrize("withdraw", ["fact", "source"])
def test_published_material_rechecks_snapshot(facts, withdraw):
    """确认事实并按固定模板交付，原事实或原文撤销后立即阻断历史使用。

    同时覆盖编辑路径身份、固定证据、独立签核和发布命令重放。
    """
    fx, service, item, allowed, _ = facts
    offered = service.propose(item, "offer")
    approval = FactDecision(expected_generation=1, action="confirm", decision_id=uuid4())
    allowed.add(approval.decision_id)
    saved = service.decide(offered.candidate_id, approval, "confirm")
    request = Freeze(items=(Selection(fact_id=saved.fact_id, revision=1),), decision_id=uuid4())
    snapshots = SnapshotService(
        service, lambda c, a, ref, h: ref == request.decision_id, lambda *a: None
    )
    chosen = snapshots.freeze(request, "freeze")
    template = Reference(ref=uuid4(), digest_hex="a" * 64)
    plan = Outline(
        template=template,
        snapshot=Reference(ref=chosen.snapshot_id, digest_hex=chosen.digest),
        sections=(Section(key="load", title="合成负荷", required=("load",)),),
    )
    material_id = uuid4()
    fx.grant(material_id)
    fx.grant(template.ref)
    objects = {}

    def sources(conn, access, current, action):
        """保留模板原版授权，快照绑定不能取消已有来源检查。

        只允许此次受审提纲。
        """
        access.authorize(conn, template.ref, Action.READ, template.digest_hex)
        return current.outline == plan

    def save(value):
        """保留带独立访问控制的临时正文对象。

        存储端的摘要来自完整材料值。
        """
        ref = Reference(ref=uuid4(), digest_hex=value.digest())
        fx.grant(ref.ref)
        objects[ref] = value
        return ref

    binding = SnapshotBinding(snapshots.material_values, sources)
    with fx.engine.begin() as conn:
        doc = binding.draft(conn, fx.access, material_id, plan)
        assert doc.facts[0].value == "12.50 kg"
        assert doc.facts[0].evidence[0].ref == item.evidence[0].evidence_id
        changed = doc.facts[0].model_copy(update={"evidence": (template,)})
        swapped = doc.model_copy(update={"facts": (changed,)})
        assert not binding(conn, fx.access, swapped, Action.WRITE)
    store = MaterialEditor(fx.engine, fx.access, binding, lambda a, r: objects[r])
    base = save(doc)
    assert store.create(base, uuid4()) == 1
    patch = modify(doc, fx.actor, locked=True)
    view = preview(doc, patch, fx.actor)
    target = save(view.result)
    with pytest.raises(DomainError) as exc:
        store.apply(
            base, target, patch, view.bind(base, target).digest(), uuid4(), material_id=uuid4()
        )
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert (
        store.apply(
            base, target, patch, view.bind(base, target).digest(), uuid4(), material_id=material_id
        )
        == 2
    )
    current = store.current(material_id)
    assert current.chapters[0].paragraphs[0].locked
    rule = ReviewRule(revision=template)
    assessment = assessment_for(current, rule)
    gate = ReviewGate(
        fx.engine, fx.access, binding.review(lambda *a: (rule, assessment)), lambda *a: decision
    )
    report = gate.record(current, uuid4())

    # 复核人须在自己的权限上下文重查快照，不能借用制作人的读取端口。
    author = fx.actor
    fx.actor = uuid4()
    reviewer = fx.authenticate(fx.engine, fx.jti, uuid4())
    for resource in (
        fx.project,
        material_id,
        target.ref,
        template.ref,
        item.key.subject_id,
        item.key.scope_id,
        item.dictionary_id,
        item.evidence[0].document_id,
    ):
        fx.grant(resource)
    decision = decision_for(report, fx.actor)
    fx.actor = author
    with pytest.raises(DomainError) as exc, fx.engine.begin() as conn:
        binding(conn, reviewer, current, Action.READ)
    assert exc.value.code == ErrorCode.ACL_DENIED
    reader = FactService(fx.engine, reviewer, service.dictionary, service.evidence, service.approve)
    review_snapshots = SnapshotService(reader, snapshots.decision, snapshots.formula)
    independent = SnapshotBinding(review_snapshots.material_values, sources)
    review = ReviewGate(
        fx.engine, reviewer, independent.review(lambda *a: (rule, assessment)), gate.signed
    )
    review.decide(current, report.report_id, decision.proof, command=uuid4())
    files = {}

    def upload(access, key, data, checksum):
        """仅保存该合成身份的不可变文件。

        由交付服务独立回读检查完整字节。
        """
        assert access is fx.access
        files.setdefault(key, data)
        return key

    delivery = Delivery(store, gate, upload, lambda a, ref: files[ref])
    draft = delivery.draft(material_id, ArtifactRequest(revision=2, format="md"), uuid4())
    publish = Publication(report_id=report.report_id, proof=decision.proof)
    command = uuid4()
    official = delivery.publish(draft.id, publish, command)
    assert official.formal and "正式成果" in delivery.download(official.id)[1].decode()

    if withdraw == "fact":
        revoke = FactDecision(
            action="revoke", decision_id=uuid4(), expected_generation=saved.generation
        )
        allowed.add(revoke.decision_id)
        service.decide(saved.candidate_id, revoke, "revoke")
        expected = ErrorCode.VERSION_CONFLICT
    else:
        fx.remove(item.evidence[0].document_id)
        expected = ErrorCode.ACL_DENIED
    for operation in (
        lambda: store.current(material_id),
        lambda: delivery.download(official.id),
        lambda: delivery.publish(draft.id, publish, command),
    ):
        with pytest.raises(DomainError) as exc:
            operation()
        assert exc.value.code == expected
    with pytest.raises(DomainError) as exc, fx.engine.begin() as conn:
        gate.require(conn, current, report.report_id, decision.proof)
    assert exc.value.code == expected
    assert set(files) == {draft.id, official.id}
