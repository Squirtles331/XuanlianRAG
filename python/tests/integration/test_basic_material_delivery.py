"""使用真实 PostgreSQL 材料、审核记录和登记指针验证 HTTP 查询。

测试签核、模板与受控对象只在合成租户内生效。
"""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from industrial_ai.interfaces.delivery import delivery_router
from tests.integration.test_wp019_registry import fx as fx
from tests.integration.test_wp060_artifact import scoped_delivery as scoped_delivery

pytestmark = pytest.mark.integration


def test_reopen_review_discover_publish_and_download(scoped_delivery, fx):
    """恢复当前报告、按草稿发布、分页发现和下载正式件。

    撤销后只保留原草稿，权限变化后所有查询入口均须实时阻断。
    """
    svc, doc, approval, files, review = scoped_delivery
    app = FastAPI()
    app.include_router(delivery_router(lambda token, trace: svc))
    root = "/api/v1"
    material = f"{root}/materials/{doc.material_id}"
    report = f"{root}/reviews/{approval.report_id}"
    latest = material + "/reviews/latest"
    items = material + "/artifacts"
    headers = {"Authorization": "Bearer synthetic"}
    with TestClient(app) as client:
        assert client.get(latest).status_code == 401
        client.headers.update(headers)
        found = client.get(latest)
        assert found.status_code == 200 and found.json()["report_id"] == str(approval.report_id)
        assert client.get(report).json() == found.json()
        assert client.get(f"{root}/reviews/{uuid4()}").status_code == 403
        assert client.get(items).json() == {"revision": 1, "items": [], "next_cursor": None}
        assert client.get(items + "?limit=51").status_code == 422
        created = client.post(
            items, json={"revision": 1, "format": "md"}, headers={"Idempotency-Key": "draft"}
        )
        assert created.status_code == 201
        draft_id = created.json()["id"]
        assert client.get(items).json()["items"] == [created.json()]
        review.decide(doc, approval.report_id, approval.proof)
        official = client.post(
            f"{root}/artifacts/{draft_id}/publish",
            json=approval.model_dump(mode="json"),
            headers={"Idempotency-Key": "publish"},
        )
        assert official.status_code == 201
        first = client.get(items + "?limit=1").json()
        assert first["next_cursor"] and len(first["items"]) == 1
        second = client.get(items, params={"cursor": first["next_cursor"], "limit": 1}).json()
        assert second["next_cursor"] is None
        entries = first["items"] + second["items"]
        assert len(entries) == 2 and all("file_ref" not in entry for entry in entries)
        formal = next(entry for entry in entries if entry["formal"])
        assert formal == official.json()
        url = f"{root}/artifacts/" + formal["id"]
        download = client.get(url + "/download")
        assert download.status_code == 200 and "正式成果" in download.text
        assert len(files) == 2 and download.headers["cache-control"] == "no-store"
        assert (
            client.post(
                url + "/revoke", json={"revision": 1}, headers={"Idempotency-Key": "revoke"}
            ).status_code
            == 204
        )
        assert client.get(items).json()["items"] == [created.json()]
        assert client.get(url + "/download").status_code == 403
        fx.remove(doc.material_id)
        for path in (report, latest, items):
            assert client.get(path).status_code == 403


def test_rejected_signature_is_not_a_listable_artifact(scoped_delivery):
    """签核决定已不可用时不再将旧正式件展示为可用成果。

    草稿不借用正式审批，仍需独立的来源授权。
    """
    svc, doc, approval, _, review = scoped_delivery
    review.decide(doc, approval.report_id, approval.proof)
    app = FastAPI()
    app.include_router(delivery_router(lambda token, trace: svc))
    target = f"/api/v1/materials/{doc.material_id}/artifacts"
    with TestClient(app, headers={"Authorization": "Bearer synthetic"}) as client:
        draft = client.post(
            target, json={"revision": 1, "format": "md"}, headers={"Idempotency-Key": "create"}
        ).json()
        response = client.post(
            "/api/v1/artifacts/" + draft["id"] + "/publish",
            json=approval.model_dump(mode="json"),
            headers={"Idempotency-Key": "publish"},
        )
        assert response.status_code == 201
        signed = svc.gate.signed
        svc.gate.signed = lambda *args: signed(*args).model_copy(update={"action": "reject"})
        assert client.get(target).json()["items"] == [draft]
        assert (
            client.get("/api/v1/artifacts/" + response.json()["id"] + "/download").status_code
            >= 400
        )
