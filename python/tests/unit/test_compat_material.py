"""固定快照和材料提纲的真实合同衔接。

只使用虚构事实与审核对象，验证口径、证据与未知项。
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from tests.unit.test_wp055_facts import sample

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.fact.contracts import FactRevision
from industrial_ai.engines.fact.metrics import FactSnapshot, snapshot_digest
from industrial_ai.engines.fact.snapshots import project_material
from industrial_ai.engines.writing.material import Outline, Reference, Section
from industrial_ai.engines.writing.snapshots import bound_facts

pytestmark = pytest.mark.unit


def fixture_snapshot(*items):
    """保持不同主体和真实证据编号。

    同名属性不可按快照遍历顺序任取首项。
    """
    facts = tuple(
        FactRevision(
            fact_id=uuid4(),
            revision=1,
            candidate_id=uuid4(),
            data=item,
            confirmed_by=uuid4(),
            confirmed_at=datetime.now(UTC),
            decision_id=uuid4(),
        )
        for item in items
    )
    return FactSnapshot(snapshot_id=uuid4(), digest=snapshot_digest(facts), facts=facts)


def test_snapshot_projection_is_exact() -> None:
    """保留原量纲及十进制精度，共享固定证据。

    缺失字段明确保留未知，端口漏项与明确的未知响应应区分。
    """
    item = sample()
    snap = fixture_snapshot(item)
    outline = Outline(
        template=Reference(ref=uuid4(), digest_hex="a" * 64),
        snapshot=Reference(ref=snap.snapshot_id, digest_hex=snap.digest),
        sections=(Section(key="intro", title="概况", required=("load", "missing")),),
    )
    values = project_material(snap, snap.digest, ("load", "missing"))
    known, missing = bound_facts(outline, values)
    assert known.value == "12.50 kg" and missing.value is None
    assert known.evidence == (
        Reference(ref=item.evidence[0].evidence_id, digest_hex=item.evidence[0].content_hash),
    )
    del values["missing"]
    with pytest.raises(DomainError) as exc:
        bound_facts(outline, values)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT


@pytest.mark.parametrize("nature", ["unknown", "estimate"])
def test_no_estimate_as_confirmed_value(nature: str) -> None:
    """未知或估算不能替代模板要求的已确认数据。

    仍保留源证据供后续复核。
    """
    item = sample().model_copy(
        update={"nature": nature, "value": None if nature == "unknown" else "12.50"}
    )
    snap = fixture_snapshot(item)
    value, sources = project_material(snap, snap.digest, ("load",))["load"]
    assert value is None and sources[0][0] == item.evidence[0].evidence_id


def test_ambiguous_or_changed_snapshot_is_blocked() -> None:
    """同名跨主体事实及旧摘要不能用于生成材料。

    即使对象被复制并伪造摘要也需重算事实清单。
    """
    snap = fixture_snapshot(sample(), sample())
    for source, expected in (
        (snap, snap.digest),
        (snap, "a" * 64),
        (snap.model_copy(update={"digest": "a" * 64}), "a" * 64),
    ):
        with pytest.raises(DomainError) as exc:
            project_material(source, expected, ("load",))
        assert exc.value.code == ErrorCode.VERSION_CONFLICT
