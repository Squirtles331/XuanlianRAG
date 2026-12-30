"""WP-053 在真实 PostgreSQL 目录和 M04 中演练专业卡签核门禁。

对象字节来自临时目录，专业审批决定为合成夹具，不代表真实企业签核。
"""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.cards import Method, ReviewProof, load_card, reviewer
from industrial_ai.industry.assets.contracts import (
    AppendAsset,
    Content,
    RegisterAsset,
    ReleaseAsset,
    digest,
)
from industrial_ai.industry.assets.service import AssetCatalog, AssetPorts
from industrial_ai.platform.security.contracts import Action
from tests.integration.test_wp052_assets import fx as fx

pytestmark = pytest.mark.integration


@pytest.mark.security
def test_method_publication_and_live_approval_revocation(fx, tmp_path) -> None:
    """专业签核独立于 M04，撤销后不得再读取方法或重放发布。

    同一份固定清单在撤销前后均有效，排除清单失效导致的假阳性。
    """
    card = Method.model_validate(
        {
            "kind": "I07",
            "asset_key": "sample-method",
            "industries": ["synthetic"],
            "scenarios": ["fixture"],
            "questions": {
                "q": {"dimension": "d", "text": "合成", "scores": {"a": "0"}, "min_evidence": 1}
            },
            "aggregate": "sum",
            "grades": {"fixture": "0"},
            "approver": uuid4(),
        }
    )
    content = Content(
        source_ref=uuid4(),
        source_version="1",
        card_ref=uuid4(),
        card_digest=digest(card.model_dump(mode="json")),
        valid_from=datetime.now(UTC) - timedelta(minutes=1),
        valid_to=fx.expiry,
    )
    (tmp_path / content.card_ref.hex).write_text(card.model_dump_json(), encoding="utf-8")
    decisions = []

    def read(conn, access, ref, checksum):
        """从固定对象读取卡片。

        读取前在传入的同一事务核验对象权限及固定版本。
        """
        assert access is fx.access and ref == content.card_ref and checksum == content.card_digest
        access.authorize(conn, ref, Action.READ, checksum)
        return json.loads((tmp_path / ref.hex).read_text(encoding="utf-8"))

    def authority(conn, access, item, checked):
        """仅提供当前同一修订的夹具决定。

        记录审批回读，避免把未访问端口的其他拒绝当作撤签。
        """
        assert conn.in_transaction() and access is fx.access and checked == card
        assert item.revision_id == proof.revision_id and item.digest == proof.revision_digest
        decisions.append(proof.decision)
        return proof

    service = AssetCatalog(
        fx.engine,
        fx.access,
        AssetPorts(
            fx.m04,
            lambda c, a, r, op: r.scope_kind == "project" and r.scope_id == a.project_id,
            lambda *_: False,
            reviewer(read, authority),
        ),
    )
    definition = RegisterAsset(
        kind=card.kind, asset_key=card.asset_key, scope_kind="project", scope_id=fx.project
    )
    asset = service.create(definition, "method-create")
    for ref in (asset.asset_id, content.source_ref, content.card_ref):
        fx.grant(ref)
    draft = service.append(
        asset.asset_id, AppendAsset(expected_revision=1, content=content), "method-draft"
    )
    proof = ReviewProof(
        tenant_id=fx.tenant,
        revision_id=draft.revision_id,
        revision_digest=draft.digest,
        decision_ref=uuid4(),
        signer=card.approver,
        expires_at=fx.expiry,
        decision="rejected",
    )
    with pytest.raises(DomainError) as exc:
        service.validate(asset.asset_id, draft.revision_id)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED and decisions == ["rejected"]

    proof = proof.model_copy(update={"decision_ref": uuid4(), "decision": "approved"})
    template = service.validate(asset.asset_id, draft.revision_id)
    manifest = fx.manifest(template.model_dump(mode="json"))
    release = ReleaseAsset(revision_id=draft.revision_id, manifest_id=manifest)
    published = service.publish(asset.asset_id, release, "method-publish")
    assert published.manifest_id == manifest
    with fx.engine.begin() as conn:
        assert load_card(conn, service, draft.revision_id, read) == card
    assert decisions[-1] == "approved"

    proof = proof.model_copy(update={"decision": "revoked"})
    with fx.engine.begin() as conn:
        assert fx.m04.resolve_published(manifest, conn=conn).manifest_id == manifest
    with pytest.raises(DomainError) as exc, fx.engine.begin() as conn:
        load_card(conn, service, draft.revision_id, read)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED and decisions[-1] == "revoked"
    decisions.clear()
    with pytest.raises(DomainError) as exc:
        service.publish(asset.asset_id, release, "method-publish")
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED and decisions == ["revoked"]
