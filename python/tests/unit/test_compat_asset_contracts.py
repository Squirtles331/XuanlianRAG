"""跨包使用 M12 原文档、M22 事实和 M23 材料合同。

只替代已批准发布与外部对象读取端，不替换合同、证据解析及起草逻辑。
"""

from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from tests.unit.test_wp055_facts import sample
from tests.unit.test_wp062_analysis import service

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.fact.contracts import Claim, FactCandidate
from industrial_ai.engines.writing.material import Outline, outline_draft
from industrial_ai.industry.assets.cards import Template
from industrial_ai.industry.assets.contracts import digest
from industrial_ai.industry.assets.planning import Blueprint, Materials, WritingRequest, _outline
from industrial_ai.knowledge.parser.analysis import Selection


@pytest.mark.parametrize("changed", ["none", "classification", "space_id", "source_ref"])
def test_extraction_pins_full_document_binding(changed):
    """同一次已登记解析不能在提取期间换空间、改分级或替换原件。

    用真实 M22 抽取函数保留高精度值、单位和唯一证据。
    """
    app, source, _ = service()
    doc = app.published(source.run_id)[1]
    value = sample()
    claim = Claim.model_validate(value.model_dump(exclude={"evidence"}))
    ref = source.evidence_ids[0]
    evidence = value.evidence[0].model_copy(
        update={"evidence_id": ref, "document_id": doc.document_id, "version_id": doc.version_id}
    )
    source = source.model_copy(
        update={
            "dictionary_id": claim.dictionary_id,
            "dictionary_revision": claim.dictionary_revision,
        }
    )
    choice = Selection(claim, (ref,), {ref: evidence})
    updated = (
        doc
        if changed == "none"
        else doc.model_copy(
            update={changed: "D3_restricted" if changed == "classification" else uuid4()}
        )
    )
    docs = iter((doc, updated))
    writes = []
    app = replace(
        app,
        published=lambda *_: (source, next(docs)),
        selected=lambda *_: choice,
        extract=FactCandidate.extract,
        propose=lambda proposal, key: writes.append((proposal, key)),
    )
    if changed == "none":
        app.candidate(source.run_id, 0, "once")
        result, key = writes[0]
        assert key == "once" and result.evidence == (evidence,)
        assert (result.value, result.unit) == ("12.50", "kg")
    else:
        with pytest.raises(DomainError) as exc:
            app.candidate(source.run_id, 0, "once")
        assert exc.value.code == ErrorCode.VERSION_CONFLICT
        assert not writes


@pytest.mark.parametrize("changed", ["none", "template", "material"])
def test_real_outline_and_draft_are_bound_before_put(changed):
    """按 M21 受权提纲生成 M23 草稿。写对象前必须仍是同版本同一份材料。

    缺失字段保留为待补，不能补零或绕过人审。
    """
    template = Template(
        kind="I08",
        asset_key="test",
        industries=("sample",),
        scenarios=("application",),
        material_type="application",
        sections=("head",),
        required_facts=("load",),
        layout="fixture",
        formats=("md",),
    )
    request = WritingRequest(
        run_id=uuid4(),
        material_id=uuid4(),
        industry="sample",
        kind="application",
        template_revision=uuid4(),
        template_digest=digest(template.model_dump(mode="json")),
        snapshot_id=uuid4(),
        snapshot_digest="c" * 64,
        requested_format="md",
    )
    chapter = Blueprint(key="head", title="设备", required=("load",))
    fields = _outline(request, template, (chapter,))
    grant = [True]
    written = []

    def plan(data):
        """从受信端重新解析原提纲。

        撤销后不得再交付旧版本。
        """
        if not grant[0]:
            raise DomainError(ErrorCode.APPROVAL_REQUIRED, "模板已撤销")
        return fields

    def draft(material, actor, outline, resolve):
        """使用真实章节生成逻辑。

        合成上游换版与不同材料混入的错误。
        """
        if changed == "template":
            grant[0] = False
        return outline_draft(
            uuid4() if changed == "material" else material, actor, outline, resolve
        )

    catalog = SimpleNamespace(
        access=SimpleNamespace(principal=SimpleNamespace(principal_id=uuid4()))
    )
    app = Materials(
        SimpleNamespace(catalog=catalog, plan=plan),
        Outline.model_validate,
        draft,
        lambda *_: None,
        lambda data, document, key: written.append(document) or document,
        lambda document, key: document.revision,
        lambda *_: written[0],
        lambda *_: True,
        lambda *_: None,
    )
    if changed == "none":
        assert app.prepare(request, uuid4()) == 1
        assert written[0].chapters[0].paragraphs[0].kind == "pending"
        assert written[0].outline.snapshot.ref == request.snapshot_id
    else:
        with pytest.raises(DomainError) as exc:
            app.prepare(request, uuid4())
        assert exc.value.code == (
            ErrorCode.APPROVAL_REQUIRED if changed == "template" else ErrorCode.VERSION_CONFLICT
        )
        assert not written
