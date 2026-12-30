"""WP-053 仅使用虚构的术语和问卷合同验证审批边界。

数据不构成企业公式、标准或批准证据。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError
from tests.unit.test_wp052_assets import revision

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.cards import (
    FactDictionary,
    Method,
    ReviewProof,
    Rule,
    Strategy,
    Template,
    Term,
    check_card,
    require_approval,
)
from industrial_ai.industry.assets.contracts import digest

pytestmark = pytest.mark.unit
_COMMON = {"asset_key": "term", "industries": ["synthetic"], "scenarios": ["fixture"]}


def test_review_proof_and_content() -> None:
    """只有绑定原版和正确语义键的已确认卡才能提供给目录。

    撤销、换租户和签核过期都应独立拒绝。
    """
    item = revision()
    card = Term.model_validate(
        {**_COMMON, "kind": "I01", "aliases": [], "name": "合成", "definition": "仅用例"}
    )
    raw = card.model_dump(mode="json")
    item = item.model_copy(
        update={"content": item.content.model_copy(update={"card_digest": digest(raw)})}
    )
    assert check_card(item, raw) == card
    with pytest.raises(DomainError):
        check_card(item, {**raw, "name": "替换"})
    proof = ReviewProof(
        tenant_id=item.asset.tenant_id,
        revision_id=item.revision_id,
        revision_digest=item.digest,
        decision_ref=uuid4(),
        signer=uuid4(),
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        decision="approved",
    )
    require_approval(item, card, proof)
    for changes in (
        {"decision": "revoked"},
        {"revision_id": uuid4()},
        {"tenant_id": uuid4()},
        {"expires_at": datetime.now(UTC) - timedelta(seconds=1)},
    ):
        with pytest.raises(DomainError) as exc:
            require_approval(item, card, proof.model_copy(update=changes))
        assert exc.value.code == ErrorCode.APPROVAL_REQUIRED


def test_demo_and_unapproved_method() -> None:
    """提交的示例不得进入真实使用路径。

    问卷的审批人不能由另一主体替代。
    """
    item = revision()
    data = {
        **_COMMON,
        "kind": "I07",
        "questions": {
            "q": {"dimension": "d", "text": "合成", "scores": {"a": "0"}, "min_evidence": 1}
        },
        "aggregate": "sum",
        "grades": {"demo": "0"},
        "approver": uuid4(),
    }
    card = Method.model_validate(data)
    with pytest.raises(ValidationError):
        Method.model_validate({**data, "grades": {"x": "0", "y": "0.0"}})
    proof = ReviewProof(
        tenant_id=item.asset.tenant_id,
        revision_id=item.revision_id,
        revision_digest=item.digest,
        decision_ref=uuid4(),
        signer=uuid4(),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        decision="approved",
    )
    with pytest.raises(DomainError):
        require_approval(item, card, proof)
    body = Term.model_validate(
        {
            **_COMMON,
            "kind": "I01",
            "aliases": [],
            "name": "测试",
            "definition": "演示",
            "demonstration": True,
        }
    ).model_dump(mode="json")
    item = item.model_copy(
        update={"content": item.content.model_copy(update={"card_digest": digest(body)})}
    )
    with pytest.raises(DomainError) as exc:
        check_card(item, body)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED


@pytest.mark.parametrize(
    ("schema", "bad"),
    [
        (
            FactDictionary,
            dict(
                kind="I02",
                subject="subject",
                attribute="x",
                data_type="decimal",
                unit=None,
                period="year",
                required_evidence=["x"],
                critical=True,
                conflict_rule="manual",
            ),
        ),
        (
            Rule,
            dict(
                kind="I04",
                field="x",
                comparison="missing",
                operand="0",
                action="flag",
                severity="info",
                evidence=["ref"],
                owner=uuid4(),
            ),
        ),
        (
            Template,
            dict(
                kind="I08",
                material_type="diagnosis",
                sections=["a", "a"],
                required_facts=["x"],
                layout="layout",
                formats=["md"],
            ),
        ),
        (
            Strategy,
            dict(
                kind="I12",
                agent_id=uuid4(),
                base_profile={},
                changes=[],
                rollback={},
                evaluation_ref=uuid4(),
            ),
        ),
    ],
)
def test_invalid_cards(schema, bad) -> None:
    """无单位、缺失值补零、重复章节和浮动策略不进入发布。

    使用入口实际的受限结构校验。
    """
    with pytest.raises(ValidationError):
        schema.model_validate({**_COMMON, **bad})
