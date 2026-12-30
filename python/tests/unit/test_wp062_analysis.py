"""分析结果和证据授权隔离。

使用虚构的单行原文与提取结果，不构造真实发布或人工审批。
"""

from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest

from industrial_ai.contracts.document import DocumentIR
from industrial_ai.contracts.errors import DomainError, ErrorCode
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


def test_overview_without_extracted_evidence():
    """资料解析完成但本轮未发现证据时，仍应能查看提纲与解析警告。

    无证据状态不得调用提取或人工确认端口。
    """
    app, source, _ = service()
    published, document = app.published(source.run_id)
    empty = published.model_copy(update={"evidence_ids": ()})
    app = replace(
        app,
        published=lambda _: (empty, document),
        selected=lambda *_: pytest.fail("没有证据不能继续提取"),
        linked=lambda *_: pytest.fail("没有证据不能提交决定"),
    )
    overview = app.overview(source.run_id)
    assert overview.headings == ((1, "样本"),)
    assert overview.source.evidence_ids == ()
    with pytest.raises(DomainError) as exc:
        app.candidate(source.run_id, 0, "missing")
    assert exc.value.code == ErrorCode.CITATION_INVALID
    with pytest.raises(DomainError) as exc:
        app.review(source.run_id, uuid4(), None, "missing")
    assert exc.value.code == ErrorCode.CITATION_INVALID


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


@pytest.mark.parametrize("change", ["claim", "evidence", "grant"])
def test_selected_evidence_and_decision_link_rechecked_at_write(change):
    """同一运行及输出摘要下，引用的片段和实际候选仍不得发生漂移。

    重新读取已发布原件期间失去决策关联时不能继续写入人工决定。
    """
    app, source, item = service()
    current = [app.selected(source, 0)]
    writes = []
    visible = [True]
    reads = []

    def published(run):
        """第二次获取发布状态时模拟候选换绑。

        原件和许可列表仍不变，定位或授权已经被撤回。
        """
        reads.append(run)
        if len(reads) == 2:
            if change == "evidence":
                item.version_id = uuid4()
            elif change == "claim":
                current[0] = replace(
                    current[0], claim=source.model_copy(update={"dictionary_id": uuid4()})
                )
            else:
                visible[0] = False
        return app.published(run)

    guarded = replace(
        app,
        published=published,
        selected=lambda *_: current[0],
        linked=lambda *_: visible[0],
        propose=lambda *args: writes.append(args),
        decide=lambda *args: writes.append(args),
    )
    with pytest.raises(DomainError) as exc:
        if change == "grant":
            guarded.review(source.run_id, uuid4(), None, "review")
        else:
            guarded.candidate(source.run_id, 0, "one")
    assert exc.value.code == (
        ErrorCode.ACL_DENIED if change == "grant" else ErrorCode.VERSION_CONFLICT
    )
    assert not writes


@pytest.mark.parametrize("operation", ["candidate", "decision"])
@pytest.mark.parametrize(
    "change", ["output_digest", "dictionary_revision", "evidence_ids", "revoked"]
)
def test_changed_source_blocks_write(operation, change) -> None:
    """提取和人工审核耗时期间发生换版或撤权时禁止写入。

    输入版本相同但分析输出改变也不能继续使用原提议。
    """
    app, original, _ = service()
    state = [original]
    writes = []

    def published(run):
        """按当前授权重新读取。

        模拟撤回或原件对应的分析输出被替换。
        """
        if not state:
            raise DomainError(ErrorCode.ACL_DENIED, "已撤回")
        return state[0], app.published(run)[1]

    def change_source(*args):
        """在候选登记和审核命令之前变更业务依据。

        对已选证据的权限和字典版本分别回归。
        """
        if change == "revoked":
            state.clear()
        else:
            values = {
                "output_digest": "f" * 64,
                "dictionary_revision": 2,
                "evidence_ids": (uuid4(),),
            }
            state[0] = original.model_copy(update={change: values[change]})
        return True

    svc = replace(
        app,
        published=published,
        extract=change_source,
        linked=change_source,
        propose=lambda *args: writes.append(args),
        decide=lambda *args: writes.append(args),
    )
    with pytest.raises(DomainError) as exc:
        if operation == "candidate":
            svc.candidate(original.run_id, 0, "k")
        else:
            svc.review(original.run_id, uuid4(), None, "k")
    assert exc.value.code == (
        ErrorCode.ACL_DENIED if change == "revoked" else ErrorCode.VERSION_CONFLICT
    )
    assert not writes
