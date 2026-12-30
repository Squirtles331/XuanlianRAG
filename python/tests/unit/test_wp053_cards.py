"""WP-053 仅使用虚构的十二类业务卡验证审批边界。

数据不构成企业公式、标准或批准证据。
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import sentinel
from uuid import uuid4

import pytest
from pydantic import ValidationError
from tests.unit.test_wp052_assets import revision

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.cards import (
    Case,
    Dataset,
    FactDictionary,
    Formula,
    IndustrialCard,
    Method,
    ReviewProof,
    ReviewRule,
    Rule,
    SkillCard,
    Strategy,
    Template,
    Term,
    ToolCard,
    check_card,
    require_approval,
    reviewer,
)
from industrial_ai.industry.assets.contracts import (
    AssetRevision,
    Resource,
    digest,
    revision_digest,
)

pytestmark = pytest.mark.unit
_COMMON = {"asset_key": "term", "industries": ["synthetic"], "scenarios": ["fixture"]}
_METRIC = Formula.model_validate(
    {
        **_COMMON,
        "kind": "I03",
        "formula_key": "fixture",
        "input_units": {"x": "unit"},
        "output_unit": "unit",
        "denominator_rule": "none",
        "period": "fixture",
        "precision": 2,
    }
)
_METHOD = Method.model_validate(
    {
        **_COMMON,
        "kind": "I07",
        "questions": {
            "q": {"dimension": "d", "text": "合成", "scores": {"a": "0"}, "min_evidence": 1}
        },
        "aggregate": "sum",
        "grades": {"demo": "0"},
        "approver": uuid4(),
    }
)


def _bind(card: IndustrialCard) -> AssetRevision:
    """绑定固定的虚构来源、作用域、引用和卡摘要。

    目录与审批端口使用相同算法，禁止以过时修订充当正例。
    """
    item = revision()
    asset = item.asset.model_copy(update={"kind": card.kind})
    resources: tuple[Resource, ...] = ()
    if isinstance(card, (SkillCard, ToolCard, Dataset)):
        resources = (card.ref,)
    elif isinstance(card, Strategy):
        asset = asset.model_copy(update={"scope_kind": "agent", "scope_id": card.agent_id})
        resources = (card.base_profile, *card.changes)
    content = item.content.model_copy(
        update={"card_digest": digest(card.model_dump(mode="json")), "resources": resources}
    )
    return item.model_copy(
        update={
            "content": content,
            "asset": asset,
            "digest": revision_digest(asset, item.version, content),
        }
    )


def _proof(item: AssetRevision, card: IndustrialCard) -> ReviewProof:
    """仅供离线用例的签核端口输入。

    虚构问卷须由指定的虚构审批人确认。
    """
    return ReviewProof(
        tenant_id=item.asset.tenant_id,
        revision_id=item.revision_id,
        revision_digest=item.digest,
        decision_ref=uuid4(),
        signer=card.approver if isinstance(card, Method) else uuid4(),
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        decision="approved",
    )


def test_review_proof_and_content() -> None:
    """只有绑定原版和正确语义键的已确认卡才能提供给目录。

    撤销、换租户和签核过期都应独立拒绝。
    """
    card = Term.model_validate(
        {**_COMMON, "kind": "I01", "aliases": [], "name": "合成", "definition": "仅用例"}
    )
    raw = card.model_dump(mode="json")
    item = _bind(card)
    assert check_card(item, raw) == card
    with pytest.raises(DomainError):
        check_card(item, {**raw, "name": "替换"})
    proof = _proof(item, card)
    require_approval(item, card, proof)
    for changes in (
        {"decision": "revoked"},
        {"decision": "rejected"},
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
    card = _METHOD
    item = _bind(card)
    data = card.model_dump(mode="json")
    with pytest.raises(ValidationError):
        Method.model_validate({**data, "grades": {"x": "0", "y": "0.0"}})
    proof = _proof(item, card).model_copy(update={"signer": uuid4()})
    with pytest.raises(DomainError) as exc:
        require_approval(item, card, proof)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
    term = Term.model_validate(
        {
            **_COMMON,
            "kind": "I01",
            "aliases": [],
            "name": "测试",
            "definition": "演示",
            "demonstration": True,
        }
    )
    with pytest.raises(DomainError) as exc:
        check_card(_bind(term), term.model_dump(mode="json"))
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED


@pytest.mark.parametrize("original", [_METRIC, _METHOD], ids=["I03", "I07"])
def test_demo_cannot_use_bound_proof(original: IndustrialCard) -> None:
    """即使演示公式或方法有相符的凭证，也不能进入受信调用。

    直接使用审批校验函数不能绕过演示标记。
    """
    card = original.model_copy(update={"demonstration": True})
    item = _bind(card)
    with pytest.raises(DomainError) as exc:
        check_card(item, card.model_dump(mode="json"))
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
    with pytest.raises(DomainError) as exc:
        require_approval(item, card, _proof(item, card))
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED


@pytest.mark.parametrize("field", ["source_ref", "source_version"])
def test_missing_source(field: str) -> None:
    """端口回读时检测不完整的来源。

    即使上层已创建对象也须复查必填项。
    """
    item = _bind(_METRIC)
    missing = item.model_copy(update={"content": item.content.model_copy(update={field: None})})
    with pytest.raises(DomainError) as exc:
        check_card(missing, _METRIC.model_dump(mode="json"))
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_replaced_source_and_card_cannot_reuse_approval() -> None:
    """来源替换和内容变更均须重新签核。

    区分修订自身摘要错误与新修订沿用旧凭证。
    """
    item = _bind(_METRIC)
    proof = _proof(item, _METRIC)
    changed = item.content.model_copy(update={"source_version": "2"})
    stale = item.model_copy(update={"content": changed})
    with pytest.raises(DomainError) as exc:
        require_approval(stale, _METRIC, proof)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    fresh = stale.model_copy(update={"digest": revision_digest(item.asset, item.version, changed)})
    with pytest.raises(DomainError) as exc:
        require_approval(fresh, _METRIC, proof)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
    with pytest.raises(DomainError) as exc:
        require_approval(item, _METRIC.model_copy(update={"precision": 3}), proof)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT


def test_approval_port_revalidates_proof() -> None:
    """无签名人的凭证应返回可诊断的审批失败。

    不向调用端透出原始校验器错误及签核内容。
    """
    item = _bind(_METHOD)
    proof = _proof(item, _METHOD).model_copy(update={"signer": None})
    with pytest.raises(DomainError) as exc:
        require_approval(item, _METHOD, proof)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED


_SKILL = SkillCard.model_validate(
    {
        **_COMMON,
        "kind": "I05",
        "ref": Resource(kind="skill", resource_key="sample", version="1"),
        "conditions": "仅合成",
        "input_digest": "a" * 64,
        "output_digest": "b" * 64,
        "risk": "read",
        "evaluation_ref": uuid4(),
    }
)
_TOOL = ToolCard.model_validate(
    {
        **_COMMON,
        "kind": "I06",
        "ref": Resource(kind="tool", resource_key="sample", version="1"),
        "permissions": ["read"],
        "risk": "read",
        "recovery": "reconcile",
    }
)
_DATASET = Dataset.model_validate(
    {
        **_COMMON,
        "kind": "I11",
        "ref": Resource(kind="dataset", resource_key="sample", version="1"),
        "license_ref": uuid4(),
        "annotation_ref": uuid4(),
        "review_ref": uuid4(),
        "grouping": "document_family",
        "holdout_ref": uuid4(),
    }
)
_STRATEGY = Strategy.model_validate(
    {
        **_COMMON,
        "kind": "I12",
        "agent_id": uuid4(),
        "base_profile": Resource(kind="model_profile", resource_key="sample", version="2"),
        "changes": [Resource(kind="context_profile", resource_key="sample", version="1")],
        "evaluation_ref": uuid4(),
        "rollback": Resource(kind="model_profile", resource_key="sample", version="1"),
    }
)
_EXAMPLES = [
    (
        Term.model_validate(
            {**_COMMON, "kind": "I01", "name": "合成", "aliases": [], "definition": "示例"}
        ),
        "definition",
    ),
    (
        FactDictionary.model_validate(
            {
                **_COMMON,
                "kind": "I02",
                "subject": "sample",
                "attribute": "x",
                "data_type": "decimal",
                "unit": "unit",
                "period": "fixture",
                "required_evidence": ["source"],
                "critical": True,
                "conflict_rule": "manual",
            }
        ),
        "required_evidence",
    ),
    (_METRIC, "input_units"),
    (
        Rule.model_validate(
            {
                **_COMMON,
                "kind": "I04",
                "field": "x",
                "comparison": "missing",
                "operand": None,
                "action": "request_review",
                "severity": "warning",
                "evidence": ["source"],
                "owner": uuid4(),
            }
        ),
        "owner",
    ),
    (_SKILL, "evaluation_ref"),
    (_TOOL, "permissions"),
    (_METHOD, "approver"),
    (
        Template.model_validate(
            {
                **_COMMON,
                "kind": "I08",
                "material_type": "diagnosis",
                "sections": ["intro"],
                "required_facts": ["x"],
                "layout": "fixture",
                "formats": ["md", "docx"],
            }
        ),
        "required_facts",
    ),
    (
        ReviewRule.model_validate(
            {
                **_COMMON,
                "kind": "I09",
                "grade": "fixture",
                "trigger": "fixture",
                "location": "intro",
                "blocking": True,
                "required_signer": "reviewer",
            }
        ),
        "required_signer",
    ),
    (
        Case.model_validate(
            {
                **_COMMON,
                "kind": "I10",
                "authorization_ref": uuid4(),
                "redaction_ref": uuid4(),
                "evidence": [uuid4()],
            }
        ),
        "redaction_ref",
    ),
    (_DATASET, "license_ref"),
    (_STRATEGY, "rollback"),
]
_CARD_CASES = pytest.mark.parametrize(
    ("card", "required"), _EXAMPLES, ids=[card.kind for card, _ in _EXAMPLES]
)


@_CARD_CASES
def test_card_review_and_live_revocation(card: IndustrialCard, required: str) -> None:
    """逐类验证受控对象读取、审批人和撤销后重新核验。

    两次调用必须使用同一事务和权限上下文，且不能复用旧决策。
    """
    item = _bind(card)
    proof = _proof(item, card)
    events = []

    def read(conn, access, ref, checksum):
        """端口只能按修订指定的对象和摘要读取。

        返回独立的虚构业务字段。
        """
        assert conn is sentinel.conn and access is sentinel.access
        assert ref == item.content.card_ref and checksum == item.content.card_digest
        events.append("read")
        return card.model_dump(mode="json")

    def authority(conn, access, current, checked):
        """检查当前读出的卡及其完整签核目标。

        第二次读回的撤销决策须即时生效。
        """
        assert conn is sentinel.conn and access is sentinel.access
        assert current == item and checked == card and hasattr(checked, required)
        events.append("authority")
        return proof

    verify = reviewer(read, authority)
    assert verify(sentinel.conn, sentinel.access, item)
    proof = proof.model_copy(update={"decision": "revoked"})
    with pytest.raises(DomainError) as exc:
        verify(sentinel.conn, sentinel.access, item)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
    assert events == ["read", "authority", "read", "authority"]


@_CARD_CASES
def test_card_required_field(card: IndustrialCard, required: str) -> None:
    """每类卡缺少对应的核心治理字段都应被拒绝。

    验证结构错误与单纯的摘要不匹配独立可诊断。
    """
    body = card.model_dump(mode="json")
    del body[required]
    with pytest.raises(DomainError) as exc:
        check_card(_bind(card), body)
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID


@pytest.mark.parametrize(
    "card", [_SKILL, _TOOL, _DATASET, _STRATEGY], ids=["I05", "I06", "I11", "I12"]
)
def test_card_resource_version_conflict(card: IndustrialCard) -> None:
    """清单固定同名其他版本时不允许引用漂移。

    专门重算有效摘要，确保拒绝来自引用检查。
    """
    item = _bind(card)
    resources = item.content.resources
    changed = resources[-1].model_copy(update={"version": "2"})
    content = item.content.model_copy(update={"resources": (*resources[:-1], changed)})
    item = item.model_copy(
        update={"content": content, "digest": revision_digest(item.asset, item.version, content)}
    )
    with pytest.raises(DomainError) as exc:
        check_card(item, card.model_dump(mode="json"))
    expected = ErrorCode.ACL_DENIED if isinstance(card, Strategy) else ErrorCode.VERSION_CONFLICT
    assert exc.value.code == expected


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
