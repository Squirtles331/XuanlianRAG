"""真实事务串联 M17 入选证据、M22 事实、快照、诊断规划和 M23 至 M25 草稿交付。

只在隔离测试库使用合成输入与审批记录，不使用模型、客户资料或正式签核。
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.delivery import Delivery
from industrial_ai.engines.artifact.planning import PlannedDelivery
from industrial_ai.engines.fact.contracts import FactDecision
from industrial_ai.engines.fact.service import FactService
from industrial_ai.engines.fact.snapshots import SnapshotService
from industrial_ai.engines.review.gate import ReviewGate, ReviewRule
from industrial_ai.engines.writing.material import Outline, Reference
from industrial_ai.engines.writing.snapshots import SnapshotBinding
from industrial_ai.engines.writing.store import MaterialStore
from industrial_ai.industry.assets.cards import (
    FactDictionary,
    ReviewProof,
    Template,
    load_card,
    reviewer,
)
from industrial_ai.industry.assets.cards import ReviewRule as RuleCard
from industrial_ai.industry.assets.contracts import (
    AppendAsset,
    Content,
    RegisterAsset,
    ReleaseAsset,
    digest,
)
from industrial_ai.industry.assets.facts import (
    DictionaryRules,
    FactAnswer,
    Questionnaire,
    dictionary_reader,
    snapshot_diagnosis,
)
from industrial_ai.industry.assets.planning import Blueprint, Planning, WritingRequest
from industrial_ai.industry.assets.service import AssetCatalog, AssetPorts
from industrial_ai.knowledge.parser.facts import bind_analysis, prepare_snapshot
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_link_analysis_facts import checked_extraction
from tests.unit.test_wp062_analysis import service
from tests.unit.test_wp063_diagnosis import example
from tests.unit.test_wp064_planning import route

pytestmark = pytest.mark.integration


def _catalog(fx, signer):
    """发布使用独立来源、授权和版本号的专业卡片。

    所有摘要及固定发布由当前测试库里的 M04 和 M21 计算并复核。
    """
    cards = {}
    approvals = {}

    def read(conn, access, ref, checksum):
        """只读取该项目核准的原始卡片。

        不跨版本猜测内容或默认模板。
        """
        assert access is fx.access and digest(cards[ref]) == checksum
        return cards[ref]

    def proof(conn, access, item, card):
        """只接受本次登记版本的合成批准号。

        按具体业务修订和完整摘要绑定。
        """
        return ReviewProof(
            tenant_id=fx.tenant,
            revision_id=item.revision_id,
            revision_digest=item.digest,
            decision_ref=approvals[item.content.card_ref],
            signer=signer,
            expires_at=fx.expiry,
            decision="approved",
        )

    catalog = AssetCatalog(
        fx.engine,
        fx.access,
        AssetPorts(
            fx.m04,
            lambda c, a, r, op: r.scope_id == fx.project,
            lambda *_: False,
            reviewer(read, proof),
        ),
    )

    def publish(card):
        """走资产和清单正式命令登记临时修订。

        不直接改动数据库业务状态。
        """
        body = card.model_dump(mode="json")
        content = Content(
            source_ref=uuid4(),
            source_version="1",
            card_ref=uuid4(),
            card_digest=digest(body),
            valid_from=datetime.now(UTC) - timedelta(minutes=1),
            valid_to=fx.expiry,
        )
        cards[content.card_ref] = body
        approvals[content.card_ref] = uuid4()
        asset = catalog.create(
            RegisterAsset(
                kind=card.kind, asset_key=card.asset_key, scope_kind="project", scope_id=fx.project
            ),
            card.kind,
        )
        for ref in (asset.asset_id, content.source_ref, content.card_ref):
            fx.grant(ref)
        draft = catalog.append(
            asset.asset_id, AppendAsset(expected_revision=1, content=content), card.kind
        )
        manifest = fx.manifest(
            catalog.validate(asset.asset_id, draft.revision_id).model_dump(mode="json")
        )
        catalog.publish(
            asset.asset_id,
            ReleaseAsset(revision_id=draft.revision_id, manifest_id=manifest),
            card.kind,
        )
        return draft

    return catalog, read, publish


def _delivery(fx, planning, writing, publish, request, tmp_path):
    """为原规划登记独立的审核规则和受控候选，保留临时文件以便回读。

    只替代对象存储与外部输入。材料、审核及草稿仍由原服务在主库登记。
    """
    rule = publish(
        RuleCard(
            kind="I09",
            asset_key="overview_required",
            industries=(request.industry,),
            scenarios=(request.kind,),
            grade="fixture",
            trigger="required",
            location="overview",
            blocking=True,
            required_signer="reviewer",
        )
    )
    objects = {}

    def put(data, doc, key):
        """第一次写入时登记候选读取权限，重放时必须仍是同一份规划和正文。

        对象命令与材料版本命令分别由服务端固定。
        """
        if key not in objects:
            fx.grant(key)
            objects[key] = (data, doc)
        assert objects[key] == (data, doc)
        return Reference(ref=key, digest_hex=doc.digest())

    def dependencies(conn, access, doc):
        """使用同一目录实时回查审核卡，按已批准的章节键核对必填项。

        没有语义审核结果时，必须保留中央审核的阻断项。
        """
        card = load_card(conn, planning.catalog, rule.revision_id, planning.read)
        assert access is fx.access and isinstance(card, RuleCard) and card.blocking
        assert request.industry in card.industries and request.kind in card.scenarios
        ref = Reference(ref=rule.revision_id, digest_hex=rule.content.card_digest)
        return ReviewRule(revision=ref, required=(card.location,)), None

    def upload(access, key, body, checksum):
        """输出到专用临时目录并核对文件摘要。

        重放不能再次生成或覆盖已登记的文件。
        """
        assert access is fx.access and sha256(body).hexdigest() == checksum
        with (tmp_path / key.hex).open("xb") as target:
            target.write(body)
        return key

    store = MaterialStore(fx.engine, fx.access, writing, lambda a, r: objects[r.ref][1])
    gate = ReviewGate(
        fx.engine, fx.access, writing.review(dependencies), lambda *_: pytest.fail("草稿不能签核")
    )
    delivery = Delivery(store, gate, upload, lambda a, k: (tmp_path / k.hex).read_bytes())
    return PlannedDelivery(
        planning, delivery, put, lambda data, doc: (data, doc) in objects.values()
    )


def test_analysis_reviewed_snapshot_to_planning(fx, tmp_path):
    """从真实选中引文生成精确事实，经独立确认、诊断和规划交付受控草稿。

    已撤回事实、过期签核、未确认候选及错误的决定关联都不允许继续复用。
    """
    scope, method, _ = example()
    source, extraction = checked_extraction()
    catalog, read, publish = _catalog(fx, method.approver)
    dictionary = publish(
        FactDictionary(
            kind="I02",
            asset_key="load",
            industries=(scope.industry,),
            scenarios=("diagnosis",),
            subject="machine",
            attribute="load",
            data_type="decimal",
            unit="kg",
            period="test",
            required_evidence=("document",),
            critical=True,
            conflict_rule="manual",
        )
    )
    claim = extraction.claims[0].model_copy(
        update={"dictionary_id": dictionary.asset_id, "dictionary_revision": dictionary.version}
    )
    extraction = replace(extraction, claims=(claim, extraction.claims[1]))
    source = source.model_copy(
        update={"dictionary_id": dictionary.asset_id, "dictionary_revision": dictionary.version}
    )
    parser, original, _ = service()
    document = parser.published(original.run_id)[1].model_copy(
        update={
            "tenant_id": fx.tenant,
            "project_id": fx.project,
            "document_id": source.document_id,
            "version_id": source.version_id,
            "parse_id": source.parse_id,
            "source_digest": source.source_digest,
        }
    )
    for ref in (claim.key.subject_id, claim.key.scope_id, source.document_id):
        fx.grant(ref)
    confirmed = set()
    linked = set()
    rules = DictionaryRules(
        revision_id=dictionary.revision_id, allowed=("observed",), minimum_evidence=1
    )
    facts = FactService(
        fx.engine,
        fx.access,
        dictionary_reader(catalog, read, lambda *_: rules),
        lambda c, a, i, e: extraction.evidence.slots[0].text,
        lambda c, a, f, candidate, i, decision: decision.decision_id in confirmed,
    )
    analysis = bind_analysis(
        facts,
        lambda _: (source, document),
        lambda _: extraction,
        lambda s, c, d: (s.run_id, c) in linked,
    )
    pending = analysis.candidate(source.run_id, 0, "candidate")
    assert pending.status == "pending"
    assert analysis.candidate(source.run_id, 0, "candidate") == pending
    with pytest.raises(DomainError) as blocked:
        prepare_snapshot(facts, (pending,))
    assert blocked.value.code == ErrorCode.REVIEW_BLOCKED
    decision = FactDecision(
        action="confirm", decision_id=uuid4(), expected_generation=pending.generation
    )
    with pytest.raises(DomainError) as denied:
        analysis.review(source.run_id, pending.candidate_id, decision, "decision")
    assert denied.value.code == ErrorCode.ACL_DENIED
    linked.add((source.run_id, pending.candidate_id))
    confirmed.add(decision.decision_id)
    saved = analysis.review(source.run_id, pending.candidate_id, decision, "decision")
    assert saved.status == "confirmed"
    with pytest.raises(DomainError) as duplicate:
        prepare_snapshot(facts, (saved, saved))
    assert duplicate.value.code == ErrorCode.REVIEW_BLOCKED
    with pytest.raises(DomainError) as changed:
        prepare_snapshot(facts, (saved.model_copy(update={"candidate_id": uuid4()}),))
    assert changed.value.code == ErrorCode.VERSION_CONFLICT
    review = prepare_snapshot(facts, (saved,))
    proof_id = uuid4()
    snapshot_proofs = set()
    snapshots = SnapshotService(facts, lambda c, a, k, h: (k, h) in snapshot_proofs, pytest.fail)
    with pytest.raises(DomainError) as unsigned:
        snapshots.freeze(review.request(proof_id), "freeze")
    assert unsigned.value.code == ErrorCode.APPROVAL_REQUIRED
    snapshot_proofs.add((proof_id, review.digest))
    frozen = snapshots.freeze(review.request(proof_id), "freeze")
    assert frozen.digest == review.digest

    question = method.questions["q1"].model_copy(update={"min_evidence": 1})
    approved = publish(method.model_copy(update={"questions": {"q1": question}}))
    scope = scope.model_copy(
        update={
            "snapshot_id": frozen.snapshot_id,
            "snapshot_digest": frozen.digest,
            "factory_id": claim.key.scope_id,
            "period_start": claim.key.period_start,
            "period_end": claim.key.period_end,
            "method_revision": approved.revision_id,
        }
    )
    answers = Questionnaire(
        answers={"q1": FactAnswer(fact_id=saved.fact_id, option="a", conflict=False)}, issues=()
    )
    sign_id, signer = uuid4(), uuid4()
    signatures = set()
    diagnosis = snapshot_diagnosis(
        catalog,
        read,
        snapshots,
        lambda *_: answers,
        lambda c, a, d, s, h: signer if (d, h) in signatures else None,
    )
    result = diagnosis.candidate(scope)
    assert result.observed.answers["q1"].current == "12.50 kg"
    assert result.observed.answers["q1"].evidence == source.evidence_ids
    assert result.results["q1"].score == "0.1"
    signatures.add((sign_id, result.fingerprint()))
    template = publish(
        Template(
            kind="I08",
            asset_key="construction",
            industries=(scope.industry,),
            scenarios=("construction",),
            material_type="construction",
            sections=("overview",),
            required_facts=("load",),
            layout="fixture",
            formats=("md",),
        )
    )
    path = route().model_copy(
        update={"snapshot_digest": frozen.digest, "diagnosis_digest": result.fingerprint()}
    )
    request = WritingRequest(
        run_id=uuid4(),
        material_id=uuid4(),
        industry=scope.industry,
        kind="construction",
        template_revision=template.revision_id,
        template_digest=template.content.card_digest,
        snapshot_id=frozen.snapshot_id,
        snapshot_digest=frozen.digest,
        requested_format="md",
        diagnosis_digest=result.fingerprint(),
        roadmap=path,
    )
    fx.grant(request.material_id)
    chapters = (Blueprint(key="overview", title="合成设备资料", required=("load",)),)
    planning = Planning(catalog, read, lambda *_: chapters).with_diagnosis(
        diagnosis, scope, sign_id
    )
    outline = Outline.model_validate(planning.plan(request))
    assert (
        outline.snapshot.ref == frozen.snapshot_id and outline.snapshot.digest_hex == frozen.digest
    )

    def sources(conn, access, doc, action):
        """为当前草稿回读真实模板修订，验证 M23 没有替换规划依据。

        这里只使用当前已核准的运行和材料，不对任何其他草稿放行。
        """
        actual = catalog.resolve(conn, doc.outline.template.ref)
        return (
            access is fx.access
            and doc.material_id == request.material_id
            and doc.outline == outline
            and actual.content.card_digest == doc.outline.template.digest_hex
        )

    writing = SnapshotBinding(snapshots.material_values, sources)
    with fx.engine.begin() as conn:
        draft = writing.draft(conn, fx.access, request.material_id, outline)
        (value,) = draft.facts
        assert value.value == "12.50 kg" and value.key == "load"
        assert value.evidence[0].ref == source.evidence_ids[0]
        assert value.evidence[0].digest_hex == extraction.checked.quotes[0].citation.content_hash
    planned = _delivery(fx, planning, writing, publish, request, tmp_path)
    delivery = planned.delivery
    command = uuid4()
    generated = planned.produce(request, command)
    assert generated.revision == 1 and delivery.store.current(request.material_id) == draft
    report = delivery.gate.read_report(delivery.store.current, report_id=generated.review.report_id)
    assert report == generated.review and report.material_hash == draft.digest()
    assert report.snapshot == outline.snapshot and report.template == outline.template
    assert [(issue.reason, issue.severity) for issue in report.findings] == [
        ("unverified", "block")
    ]
    manifest, content = delivery.download(generated.artifact.id)
    assert manifest == generated.artifact and manifest.formal is False and manifest.format == "md"
    assert manifest.material_id == request.material_id and manifest.revision == report.revision
    markdown = content.decode()
    assert "草稿 · 禁止正式使用" in markdown and "合成设备资料" in markdown
    assert r"12\.50 kg" in markdown and str(source.evidence_ids[0]).replace("-", r"\-") in markdown
    assert planned.produce(request, command) == generated
    assert len(list(tmp_path.iterdir())) == 1
    snapshot_proofs.clear()
    with pytest.raises(DomainError) as revoked:
        planning.plan(request)
    assert revoked.value.code == ErrorCode.REVIEW_BLOCKED
    with pytest.raises(DomainError) as denied_file:
        delivery.download(manifest.id)
    assert denied_file.value.code == ErrorCode.REVIEW_BLOCKED
    snapshot_proofs.add((proof_id, review.digest))
    revoke = FactDecision(
        action="revoke", decision_id=uuid4(), expected_generation=saved.generation
    )
    confirmed.add(revoke.decision_id)
    assert analysis.review(source.run_id, saved.candidate_id, revoke, "revoke").status == "revoked"
    with pytest.raises(DomainError) as stale:
        planning.plan(request)
    assert stale.value.code in {ErrorCode.VERSION_CONFLICT, ErrorCode.REVIEW_BLOCKED}
    with pytest.raises(DomainError) as invalid, fx.engine.begin() as conn:
        writing.draft(conn, fx.access, request.material_id, outline)
    assert invalid.value.code in {ErrorCode.VERSION_CONFLICT, ErrorCode.REVIEW_BLOCKED}
    for operation in (
        lambda: planned.produce(request, command),
        lambda: delivery.gate.read_report(delivery.store.current, report_id=report.report_id),
        lambda: delivery.download(manifest.id),
    ):
        with pytest.raises(DomainError) as outdated:
            operation()
        assert outdated.value.code in {ErrorCode.VERSION_CONFLICT, ErrorCode.REVIEW_BLOCKED}
