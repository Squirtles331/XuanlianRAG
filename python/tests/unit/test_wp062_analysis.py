"""分析结果和证据授权隔离。

使用虚构的单行原文与提取结果，不构造真实发布或人工审批。
"""

from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest

from industrial_ai.contracts.document import DocumentIR
from industrial_ai.contracts.errors import DomainError
from industrial_ai.knowledge.parser.analysis import Analysis, Selection, Source, analysis_nodes


def service():
    """构造单个解析结果和已登记的原文证据。

    此处故意不提供可通过的人工决定。
    """
    ref = uuid4()
    doc = DocumentIR(
        format="md",
        encoding="utf-8",
        pages=(),
        warnings=(),
        blocks=(dict(kind="heading", text="样本", locator="L1", line=1, order=1),),
        parse_id=uuid4(),
        tenant_id=uuid4(),
        project_id=uuid4(),
        space_id=uuid4(),
        document_id=uuid4(),
        version_id=uuid4(),
        source_ref=uuid4(),
        source_digest="a" * 64,
        classification="D2_internal",
    )
    source = Source(
        document_id=doc.document_id,
        version_id=doc.version_id,
        parse_id=doc.parse_id,
        source_digest=doc.source_digest,
        run_id=uuid4(),
        output_digest="b" * 64,
        dictionary_id=uuid4(),
        dictionary_revision=1,
        evidence_ids=(ref,),
    )
    item = SimpleNamespace(document_id=doc.document_id, version_id=doc.version_id, evidence_id=ref)
    selection = Selection(source, (ref,), {ref: item})
    return (
        Analysis(
            doc.tenant_id,
            doc.project_id,
            lambda _: (source, doc),
            lambda *_: selection,
            lambda _, refs, items: items[refs[0]],
            lambda e, k: e.evidence_id,
            lambda *_: False,
            lambda *_: pytest.fail("不得批准"),
        ),
        source,
        item,
    )


def test_trace() -> None:
    """来源相同时可登记候选，但无签核不能确认。

    不同项目不可读取相同资料。
    """
    app, source, item = service()
    assert app.overview(source.run_id).headings == ((1, "样本"),)
    assert app.candidate(source.run_id, 0, "test") == item.evidence_id
    with pytest.raises(DomainError):
        app.review(source.run_id, uuid4(), None, "test")
    with pytest.raises(DomainError):
        replace(app, project=uuid4()).overview(source.run_id)


def test_wrong_version() -> None:
    """禁止用后续原件代替原始来源。

    撤销的专业节点不会被注册。
    """
    app, source, item = service()
    item.version_id = uuid4()
    with pytest.raises(DomainError):
        app.candidate(source.run_id, 0, "test")
    nodes = analysis_nodes(lambda *a: a, lambda name, v: name != "M12.parser", dict, dict, dict)
    assert [node[0] for node in nodes] == ["retrieval", "fact_extract"]
