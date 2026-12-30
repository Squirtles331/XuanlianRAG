"""受审字典和已确认快照到诊断问卷的离线边界。

只检查关键字段转换和范围匹配，所有输入均为合成值。
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from tests.unit.test_wp052_assets import revision
from tests.unit.test_wp055_facts import sample
from tests.unit.test_wp063_diagnosis import example

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.fact.contracts import FactRevision
from industrial_ai.engines.fact.metrics import FactSnapshot, snapshot_digest
from industrial_ai.industry.assets.cards import FactDictionary
from industrial_ai.industry.assets.contracts import digest, revision_digest
from industrial_ai.industry.assets.facts import (
    DictionaryRules,
    FactAnswer,
    Questionnaire,
    _observations,
    dictionary_reader,
)


def test_approved_string_dictionary_is_text():
    """I02 的字符串类型在 M22 保持文本语义，不能推断为数字。

    错绑修订号即使字段名一致也应拒绝。
    """
    entry = sample()
    raw = revision()
    asset = raw.asset.model_copy(update={"kind": "I02", "asset_key": "fixture"})
    card = FactDictionary(
        kind="I02",
        asset_key=asset.asset_key,
        subject="machine",
        attribute="name",
        industries=("fixture",),
        scenarios=("analysis",),
        data_type="string",
        unit=None,
        period="fixture",
        required_evidence=("document",),
        critical=True,
        conflict_rule="manual",
    )
    body = card.model_dump(mode="json")
    content = raw.content.model_copy(update={"card_digest": digest(body)})
    version = raw.model_copy(
        update={
            "asset": asset,
            "content": content,
            "digest": revision_digest(asset, raw.version, content),
        }
    )
    access, engine = object(), object()
    catalog = SimpleNamespace(access=access, engine=engine, resolve=lambda *_: version)
    conn = SimpleNamespace(engine=engine, in_transaction=lambda: True)
    policy = DictionaryRules(
        revision_id=version.revision_id, allowed=("declared",), minimum_evidence=1
    )
    resolve = dictionary_reader(catalog, lambda *_: body, lambda *_: policy)
    item = entry.model_copy(update={"dictionary_id": asset.asset_id})
    assert resolve(conn, access, item).value_type == "text"
    with pytest.raises(DomainError) as wrong:
        resolve(conn, access, item.model_copy(update={"dictionary_revision": 2}))
    assert wrong.value.code == ErrorCode.VERSION_CONFLICT


@pytest.mark.parametrize(
    "kind", ["observed", "unknown", "estimate", "factory", "period", "digest", "missing"]
)
def test_observation_uses_exact_confirmed_values(kind):
    """已知零值与未知、估算必须区分，不得误用其他工厂和期间的记录。

    同一题目只沿用经批准的事实及其登记证据，无法替换上游事实号。
    """
    scope, _, _ = example()
    item = sample("0")
    if kind in {"unknown", "estimate"}:
        item = item.model_copy(update={"nature": kind, "value": None if kind == "unknown" else "0"})
    row = FactRevision(
        fact_id=uuid4(),
        revision=1,
        candidate_id=uuid4(),
        data=item,
        confirmed_by=uuid4(),
        confirmed_at=datetime.now(UTC),
        decision_id=uuid4(),
    )
    snapshot = FactSnapshot(
        snapshot_id=scope.snapshot_id, digest=snapshot_digest((row,)), facts=(row,)
    )
    scope = scope.model_copy(
        update={
            "snapshot_digest": snapshot.digest if kind != "digest" else "0" * 64,
            "factory_id": uuid4() if kind == "factory" else item.key.scope_id,
            "period_start": item.key.period_start,
            "period_end": item.key.period_start if kind == "period" else item.key.period_end,
        }
    )
    answer = FactAnswer(
        fact_id=uuid4() if kind == "missing" else row.fact_id, option="a", conflict=False
    )
    selected = Questionnaire(answers={"q1": answer}, issues=())
    if kind in {"factory", "period", "digest", "missing"}:
        with pytest.raises(DomainError) as exc:
            _observations(scope, snapshot, selected)
        assert exc.value.code == (
            ErrorCode.VERSION_CONFLICT if kind == "digest" else ErrorCode.CITATION_INVALID
        )
        return
    projection = _observations(scope, snapshot, selected).answers["q1"]
    assert projection.evidence == (item.evidence[0].evidence_id,)
    if kind == "observed":
        assert projection.current == "0 kg" and projection.option == "a"
    else:
        assert projection.current is projection.option is None
