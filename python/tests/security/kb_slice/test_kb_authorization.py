"""SEC-G2-01、撤权及运行隔离安全回归。

目的：验证认证先于任何业务副作用；约束：不留凭据与主体日志；边界：仅本机虚构身份。
"""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from tests.unit.kb_slice.support import BASE, KB, PRIVATE_KB, SUBJECTS, Harness

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Environment, Settings

pytestmark = pytest.mark.security


@pytest.mark.parametrize(
    "fault", ["missing", "duplicate", "combined", "uppercase", "invalid", "mismatch"]
)
def test_subject_binding_before_read_write_and_replay(tmp_path, monkeypatch, fault):
    """所有非法预期主体在回执查询之前被拒绝。

    约束：覆盖已有成功键；边界：所有计数和版本均保持不变。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    path = f"{BASE}/{KB}/sessions/{session}/messages"
    key = str(uuid4())
    assert (
        h.client.post(path, json={"question": "冷却检查"}, headers=h.headers(key=key)).status_code
        == 201
    )
    before = h.counts()
    for method, target, body in [
        ("GET", BASE, None),
        ("POST", path, {"question": "冷却检查"}),
        ("PUT", f"{BASE}/{KB}/retrieval-settings", {"topK": 1, "expectedRevision": 1}),
        ("POST", f"{BASE}/{KB}/sessions", {}),
    ]:
        headers = h.headers(key=key)
        value = headers.pop("X-KB-Expected-Subject")
        pairs = list(headers.items())
        variants = {
            "missing": [],
            "duplicate": [value, value],
            "combined": [value + "," + value],
            "uppercase": [value.upper()],
            "invalid": ["not-a-uuid"],
            "mismatch": [SUBJECTS[1]],
        }
        pairs.extend(("X-KB-Expected-Subject", v) for v in variants[fault])
        kwargs = {} if body is None else {"json": body}
        response = h.client.request(method, target, headers=pairs, **kwargs)
        assert response.status_code == 401
        assert response.json()["code"] == "INTERNAL_AUTH_FAILED"
        assert set(response.json()) == {"code", "message", "trace_id", "retryable", "details"}
        assert all(token not in response.text for token in h.tokens)
        assert all(subject not in response.text for subject in SUBJECTS)
        assert h.counts() == before


@pytest.mark.parametrize(
    "fault",
    ["expired", "future", "audience", "purpose", "disabled", "browser", "missing", "duplicate"],
)
def test_delegation_validation(tmp_path, monkeypatch, fault):
    """两套凭据不能互用且时效状态逐请求生效。

    约束：不缓存旧认证；边界：不会因来自环回而放行。
    """
    h = Harness(tmp_path, monkeypatch)
    credential = h.data["credentials"][0]
    if fault == "expired":
        credential["validFrom"] = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
        credential["expiresAt"] = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    elif fault == "future":
        credential["validFrom"] = (datetime.now(UTC) + timedelta(minutes=30)).isoformat()
    elif fault in {"audience", "purpose"}:
        credential[fault] = "browser-only"
    elif fault == "disabled":
        credential["enabled"] = False
    h.save()
    headers = h.headers()
    if fault == "browser":
        headers["Authorization"] = "Bearer " + str(uuid4())
    if fault == "missing":
        del headers["Authorization"]
    pairs = list(headers.items())
    if fault == "duplicate":
        pairs.append(("Authorization", headers["Authorization"]))
    response = h.client.get(BASE, headers=pairs)
    assert response.status_code == 401 and response.json()["code"] == "INTERNAL_AUTH_FAILED"
    assert not h.service._sessions and not h.service._receipts


def test_cross_user_space_and_source_revocation(tmp_path, monkeypatch):
    """用户、库、来源同时隔离且撤权影响历史和重放。

    约束：共享库不共享本人会话；边界：不可见统一404。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    path = f"{BASE}/{KB}/sessions/{session}/messages"
    key = str(uuid4())
    assert (
        h.client.post(path, json={"question": "冷却检查"}, headers=h.headers(key=key)).status_code
        == 201
    )
    assert h.client.get(f"{BASE}/{KB}/sessions", headers=h.headers(1)).json()["items"] == []
    assert h.client.get(path, headers=h.headers(1)).status_code == 404
    assert h.client.get(f"{BASE}/{PRIVATE_KB}", headers=h.headers(1)).status_code == 404
    assert (
        h.client.get(
            f"{BASE}/{PRIVATE_KB}/sessions/{session}/messages", headers=h.headers()
        ).status_code
        == 404
    )
    h.data["credentials"][0]["grants"][0]["sourceIds"] = []
    h.save()
    assert h.client.get(path, headers=h.headers()).json()["items"] == []
    assert (
        h.client.post(path, json={"question": "冷却检查"}, headers=h.headers(key=key)).status_code
        == 404
    )
    assert len(h.service._messages[session]) == 1


def test_changed_document_and_broken_registry_fail_closed(tmp_path, monkeypatch):
    """来源被替换和登记损坏不能返回旧缓存原文。

    约束：当前文件是回查依据；边界：配置失败不伪装成空列表。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    path = f"{BASE}/{KB}/sessions/{session}/messages"
    h.client.post(path, json={"question": "冷却检查"}, headers=h.headers(key=str(uuid4())))
    corpus = json.loads(h.corpus_path.read_text(encoding="utf-8"))
    corpus["documents"][0]["version"] = 2
    h.corpus_path.write_text(json.dumps(corpus), encoding="utf-8")
    assert h.client.get(path, headers=h.headers()).json()["items"] == []
    h.registry_path.write_text("{", encoding="utf-8")
    response = h.client.get(BASE, headers=h.headers())
    assert response.status_code == 503 and response.json()["code"] == "UPSTREAM_UNAVAILABLE"


def test_host_origin_permissions_and_logging(tmp_path, monkeypatch, caplog):
    """只接受固定内部来源，日志不包含身份和正文。

    约束：日志只含操作、状态、耗时和trace；边界：错误体同样脱敏。
    """
    h = Harness(tmp_path, monkeypatch)
    with caplog.at_level("INFO", logger="industrial_ai.kb_slice"):
        session = h.create()
        h.client.post(
            f"{BASE}/{KB}/sessions/{session}/messages",
            json={"question": "冷却检查"},
            headers=h.headers(key=str(uuid4())),
        )
    own_logs = "\n".join(
        r.getMessage() for r in caplog.records if r.name == "industrial_ai.kb_slice"
    )
    assert own_logs and "traceId=" in own_logs
    assert all(value not in own_logs for value in (*h.tokens, *SUBJECTS, "冷却检查"))
    for name, value in [("Host", "example.invalid"), ("Origin", "http://localhost:5173")]:
        headers = h.headers()
        headers[name] = value
        assert h.client.get(BASE, headers=headers).status_code == 403
    h.data["credentials"][0]["grants"][0]["actions"] = ["view"]
    h.save()
    assert (
        h.client.post(
            f"{BASE}/{KB}/sessions", json={}, headers=h.headers(key=str(uuid4()))
        ).status_code
        == 403
    )


def test_default_closed_and_production_rejected(tmp_path, monkeypatch):
    """未启用无路由，生产启用必须拒启。

    约束：不降低旧探针行为；边界：没有偷偷加载默认身份。
    """
    Harness(tmp_path, monkeypatch)
    monkeypatch.setenv("KB_DEV_ENABLED", "false")
    app = create_app(Settings(environment=Environment.TEST))
    assert not any("dev-kb" in getattr(route, "path", "") for route in app.routes)
    monkeypatch.setenv("KB_DEV_ENABLED", "true")
    with pytest.raises(RuntimeError, match="dev"):
        create_app(
            Settings(
                environment=Environment.PROD,
                database_url="sqlite:///:memory:",
                broker_url="memory://",
                security_configured=True,
            )
        )
