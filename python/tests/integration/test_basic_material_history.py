"""通过 HTTP 读取已提交的材料版本与原始事实。

使用隔离 PostgreSQL 与本地合成对象，读取和写入走真实版本权限。
"""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from industrial_ai.engines.fact.contracts import FactDecision
from industrial_ai.engines.fact.snapshots import Freeze, Selection, SnapshotService
from industrial_ai.engines.writing.editing import MaterialEditor, preview
from industrial_ai.engines.writing.material import Reference
from industrial_ai.interfaces.delivery import delivery_router
from industrial_ai.interfaces.snapshots import snapshot_router
from tests.integration.test_wp019_registry import fx as fx
from tests.integration.test_wp055_facts import facts as facts
from tests.integration.test_wp060_artifact import scoped_delivery as scoped_delivery
from tests.unit.test_wp058_editing import modify

pytestmark = pytest.mark.integration


def test_reopen_original_and_compare_authorized_revisions(scoped_delivery, fx):
    """从当前修订追溯原始版本，新旧均需授权。

    对象撤权后，旧审阅入口和比较入口都不能泄漏原文。
    """
    svc, doc, _, _, _ = scoped_delivery
    # 已登记原稿由原受控读取器保管，预览后的第二版置于新的候选对象。
    original = svc.store.read
    patch = modify(doc, fx.actor, text="已核对的合成值")
    view = preview(doc, patch, fx.actor)
    candidate = Reference(ref=uuid4(), digest_hex=view.result.digest())
    fx.grant(candidate.ref)
    with fx.engine.begin() as conn:
        stored = conn.execute(
            text("""
            SELECT content_ref,content_hash FROM material_revision
            WHERE material_id=:id AND revision=1
        """),
            dict(id=doc.material_id),
        ).one()
    base = Reference(ref=stored.content_ref, digest_hex=stored.content_hash)
    assert base.digest_hex == doc.digest()
    other_base = base.model_copy(update={"ref": uuid4()})
    other_candidate = candidate.model_copy(update={"ref": uuid4()})
    fx.grant(other_base.ref)
    fx.grant(other_candidate.ref)
    editor = MaterialEditor(
        fx.engine,
        fx.access,
        svc.store.check,
        lambda a, r: view.result if r in (candidate, other_candidate) else original(a, r),
    )
    svc.store = editor
    app = FastAPI()
    app.include_router(delivery_router(lambda token, trace: svc))
    path = f"/api/v1/materials/{doc.material_id}"
    history = path + "/revisions"
    compare = path + "/compare?base_revision=1&target_revision=2"
    with TestClient(app, headers={"Authorization": "Bearer synthetic"}) as client:
        proposal = {
            "base": base.model_dump(mode="json"),
            "candidate": candidate.model_dump(mode="json"),
            "patch": patch.model_dump(mode="json"),
        }
        endpoint = path + "/chapters/summary/preview"
        headers = {"Idempotency-Key": "preview"}
        shown = client.post(endpoint, json=proposal, headers=headers)
        assert (
            shown.status_code == 200
            and shown.json()["preview_hash"] == view.bind(base, candidate).digest()
        )
        assert "已核对的合成值" in shown.json()["diff"]
        assert client.post(endpoint, json=proposal, headers=headers).json() == shown.json()
        assert (
            client.post(
                path + "/chapters/detail/preview", json=proposal, headers=headers
            ).status_code
            == 409
        )
        assert client.get(path).json()["revision"] == 1
        for field, ref in (("base", other_base), ("candidate", other_candidate)):
            changed = {**proposal, field: ref.model_dump(mode="json")}
            refused = client.patch(
                path + "/chapters/summary",
                json={**changed, "confirmed_preview": shown.json()["preview_hash"]},
                headers={"Idempotency-Key": "switch-" + field},
            )
            assert refused.status_code == 409
        assert (
            client.post(
                endpoint,
                json={**proposal, "base": other_base.model_dump(mode="json")},
                headers=headers,
            ).status_code
            == 409
        )
        renewed = client.post(
            endpoint,
            json={**proposal, "candidate": other_candidate.model_dump(mode="json")},
            headers=headers,
        )
        assert (
            renewed.status_code == 200
            and renewed.json()["preview_hash"] != shown.json()["preview_hash"]
        )
        wrong = client.patch(
            path + "/chapters/summary",
            json={**proposal, "confirmed_preview": "0" * 64},
            headers={"Idempotency-Key": "wrong"},
        )
        assert wrong.status_code == 409
        result = client.patch(
            path + "/chapters/summary",
            json={**proposal, "confirmed_preview": shown.json()["preview_hash"]},
            headers={"Idempotency-Key": "edit"},
        )
        assert result.status_code == 200 and result.json()["revision"] == 2
        replay = client.patch(
            path + "/chapters/summary",
            json={**proposal, "confirmed_preview": view.digest()},
            headers={"Idempotency-Key": "edit"},
        )
        assert replay.status_code == 200 and replay.json() == result.json()
        assert client.post(endpoint, json=proposal, headers=headers).status_code == 409
        page = client.get(history + "?limit=1")
        assert page.status_code == 200 and page.json()[0]["changed_chapters"] == ["summary"]
        assert page.json()[0]["revision"] == 2 and "content_ref" not in page.json()[0]
        assert [r["revision"] for r in client.get(history + "?before=2").json()] == [1]
        assert client.get(history + "/1").json() == doc.model_dump(mode="json")
        assert client.get(history + "/2").json() == view.result.model_dump(mode="json")
        assert client.get(path + "/reviews/latest").json() is None
        delta = client.get(compare)
        assert delta.status_code == 200 and len(delta.json()["changes"]) == 1
        after = delta.json()["changes"][0]["after"]
        assert after["paragraphs"][0]["text"] == "已核对的合成值"
        assert client.get(history + "/3").status_code == 409
        assert client.get(path + "/compare?base_revision=2&target_revision=1").status_code == 409
        fx.remove(base.ref)
        for target in (history, history + "/1", compare):
            assert client.get(target).status_code == 403
        assert client.get(path).json()["revision"] == 2


def test_reopen_fact_snapshot_through_http(facts):
    """回读固定快照的原始精度和依据，禁止公开内部签核。

    原文失权立即停止快照读取。
    """
    fx, service, item, approved, _ = facts
    offered = service.propose(item, "offer")
    choice = FactDecision(action="confirm", expected_generation=1, decision_id=uuid4())
    approved.add(choice.decision_id)
    saved = service.decide(offered.candidate_id, choice, "confirm")
    data = Freeze(items=(Selection(fact_id=saved.fact_id, revision=1),), decision_id=uuid4())
    snapshots = SnapshotService(
        service, lambda c, a, ref, h: ref == data.decision_id, lambda *a: None
    )
    app = FastAPI()
    app.include_router(snapshot_router(lambda token, trace: snapshots))
    url = "/api/v1/fact-snapshots"
    with TestClient(app, headers={"Authorization": "Bearer synthetic"}) as client:
        frozen = client.post(
            url, json=data.model_dump(mode="json"), headers={"Idempotency-Key": "freeze"}
        )
        assert frozen.status_code == 201
        target = url + "/" + frozen.json()["snapshot_id"]
        view = client.get(target)
        assert view.status_code == 200 and view.json()["digest"] == frozen.json()["digest"]
        fact = view.json()["facts"][0]
        assert fact["data"]["value"] == "12.50" and fact["data"]["unit"] == "kg"
        assert "decision_id" not in fact and "confirmed_by" not in fact
        fx.remove(item.evidence[0].document_id)
        assert client.get(target).status_code == 403
