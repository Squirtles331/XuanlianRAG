"""使用合成决定覆盖审核独立性和依赖失效。

测试对象不能作为任何环境的真实批准。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from tests.unit.test_wp057_writing import example

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.review.gate import (
    ReviewDecision,
    ReviewFinding,
    ReviewRule,
    SemanticReview,
    evaluate,
    require_independent,
)
from industrial_ai.engines.writing.material import Fact, Reference, outline_draft

pytestmark = pytest.mark.unit


def approved_input(editor):
    """生成不存在真实业务含义的完整字面。

    所有数值和签核对象仅用于边界断言。
    """
    doc = example(editor)
    proof = Reference(ref=uuid4(), digest_hex="c" * 64)
    return outline_draft(
        doc.material_id,
        editor,
        doc.outline,
        lambda key: Fact(key=key, value="合成值", evidence=(proof,)),
    )


def assessment_for(doc, rule):
    """固定审核任务所见版本。

    只模拟已读取的空发现清单，不调用任何判断模型。
    """
    return SemanticReview(
        receipt=Reference(ref=uuid4(), digest_hex="f" * 64),
        material_hash=doc.digest(),
        rule_hash=rule.digest(),
        findings=(),
    )


def decision_for(report, actor):
    """使用固定有效期构造测试契约。

    不产生外部签名或正式批准。
    """
    now = datetime.now(UTC)
    return ReviewDecision(
        proof=Reference(ref=uuid4(), digest_hex="e" * 64),
        report_hash=report.digest(),
        reviewer=actor,
        action="approve",
        signed_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(minutes=1),
    )


@pytest.mark.parametrize(
    "problem", ["author", "expired", "changed", "missing", "forbidden", "absent", "rejected", "ok"]
)
def test_gate(problem):
    """人工签核不能覆盖阻断项或绕过语义审核。

    变更版本后，旧摘要绑定的批准一律不适用。
    """
    actor = uuid4()
    doc = example(actor) if problem == "missing" else approved_input(actor)
    rule = ReviewRule(
        revision=doc.outline.template, forbidden=("合成",) if problem == "forbidden" else ()
    )
    semantic = None if problem == "absent" else assessment_for(doc, rule)
    report = evaluate(doc, rule, semantic, uuid4())
    decision = decision_for(report, actor if problem == "author" else uuid4())
    if problem == "changed":
        report = report.model_copy(update={"revision": 2})
    if problem == "rejected":
        decision = decision.model_copy(update={"action": "reject"})
    now = decision.expires_at if problem == "expired" else datetime.now(UTC)
    if problem == "ok":
        require_independent(report, decision, {actor}, now)
        return
    with pytest.raises(DomainError):
        require_independent(report, decision, {actor}, now)


@pytest.mark.parametrize("paragraph", [2, 99])
def test_semantic_findings_must_target_current_paragraph(paragraph: int) -> None:
    """不能将语义问题定位到不存在的段落。

    同一章的最后一段应当保留可整改警告。
    """
    actor = uuid4()
    doc = approved_input(actor)
    rule = ReviewRule(revision=doc.outline.template)
    finding = ReviewFinding(
        severity="warning", reason="semantic", chapter="summary", paragraph=1, owner=actor
    )
    assessed = assessment_for(doc, rule).model_copy(update={"findings": (finding,)})
    assert evaluate(doc, rule, assessed, uuid4()).findings == (finding,)
    shifted = finding.model_copy(update={"paragraph": paragraph})
    with pytest.raises(DomainError) as exc:
        evaluate(doc, rule, assessed.model_copy(update={"findings": (shifted,)}), uuid4())
    assert exc.value.code == ErrorCode.REVIEW_BLOCKED


@pytest.mark.parametrize("location", [True, "0", 1.0])
def test_semantic_paragraph_has_no_implicit_conversion(location) -> None:
    """语义结果必须指向确切段落，不能将布尔等值静默转成位置。

    跨端口的复制对象即使携带正确的报告摘要也必须复验。
    """
    actor = uuid4()
    doc = approved_input(actor)
    rule = ReviewRule(revision=doc.outline.template)
    finding = ReviewFinding(
        severity="warning", reason="semantic", chapter="summary", paragraph=0, owner=actor
    ).model_copy(update={"paragraph": location})
    assessment = assessment_for(doc, rule).model_copy(update={"findings": (finding,)})
    with pytest.raises(DomainError) as exc:
        evaluate(doc, rule, assessment, uuid4())
    assert exc.value.code == ErrorCode.REVIEW_BLOCKED


@pytest.mark.parametrize("text", [" 待编写 ", "待补充"])
def test_placeholder_is_not_reviewed_prose(text: str) -> None:
    """无论段落类型如何，未完成占位都要阻断签核。

    语义审核返回空问题列表也不能覆盖本地规则。
    """
    actor = uuid4()
    doc = approved_input(actor)
    chapter = doc.chapters[0]
    first = chapter.paragraphs[0].model_copy(update={"text": text})
    chapter = chapter.model_copy(update={"paragraphs": (first, *chapter.paragraphs[1:])})
    doc = doc.model_copy(update={"chapters": (chapter, doc.chapters[1])})
    rule = ReviewRule(revision=doc.outline.template)
    report = evaluate(doc, rule, assessment_for(doc, rule), uuid4())
    with pytest.raises(DomainError) as exc:
        require_independent(report, decision_for(report, uuid4()), {actor}, datetime.now(UTC))
    assert exc.value.code == ErrorCode.REVIEW_BLOCKED


def test_missing_reviewer_cannot_count_as_independent() -> None:
    """从审批端复制的对象可能缺失主体。

    缺失身份不能按不同于作者的独立签名人放行。
    """
    actor = uuid4()
    doc = approved_input(actor)
    rule = ReviewRule(revision=doc.outline.template)
    report = evaluate(doc, rule, assessment_for(doc, rule), uuid4())
    decision = decision_for(report, uuid4()).model_copy(update={"reviewer": None})
    with pytest.raises(DomainError) as exc:
        require_independent(report, decision, {actor}, datetime.now(UTC))
    assert exc.value.code == ErrorCode.REVIEW_BLOCKED


def test_forbidden_term_in_exported_key() -> None:
    """证据表展示的事实键也需要审查。

    即使展示正文与标题不含命中词，也不能直接导出受限字典键。
    """
    doc = approved_input(uuid4())
    rule = ReviewRule(revision=doc.outline.template, forbidden=("power",))
    report = evaluate(doc, rule, assessment_for(doc, rule), uuid4())
    assert {f.chapter for f in report.findings if f.reason == "sensitive"} == {"summary", "detail"}
