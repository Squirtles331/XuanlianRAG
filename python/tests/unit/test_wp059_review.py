"""使用合成决定覆盖审核独立性和依赖失效。

测试对象不能作为任何环境的真实批准。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from tests.unit.test_wp057_writing import example

from industrial_ai.contracts.errors import DomainError
from industrial_ai.engines.review.gate import (
    ReviewDecision,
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


def test_forbidden_evidence_label():
    """证据表会显示的键同样参与审核。

    即使敏感内容未在段落或标题重复出现，也不能导出。
    """
    doc = approved_input(uuid4())
    rule = ReviewRule(revision=doc.outline.template, forbidden=("power",))
    report = evaluate(doc, rule, assessment_for(doc, rule), uuid4())
    assert {issue.chapter for issue in report.findings if issue.reason == "sensitive"} == {
        "summary",
        "detail",
    }
