"""八项冻结接口的可执行合同。

目的：检查 HTTP 状态与字段约束；约束：真实 FastAPI 应用；边界：不是 Java 联调证据。
"""

from uuid import uuid4

import pytest
from tests.unit.kb_slice.support import BASE, KB, UNAVAILABLE_KB, Harness

from industrial_ai.kb_slice.api import ROUTES
from industrial_ai.kb_slice.corpus import load_corpus
from industrial_ai.kb_slice.models import Message, Session, Settings, Space

pytestmark = pytest.mark.contract


def test_eight_operations_extract_history_and_topk(tmp_path, monkeypatch):
    """八项操作真实闭环及来源回查。

    约束：所有业务体均按冻结类型验证；边界：零命中与依赖错误分开。
    """
    h = Harness(tmp_path, monkeypatch)
    assert len(ROUTES) == 8
    response = h.client.get(BASE, headers=h.headers())
    assert response.status_code == 200
    assert len(response.json()["items"]) == 3
    for item in response.json()["items"]:
        Space.model_validate(item)
    detail = h.client.get(f"{BASE}/{KB}", headers=h.headers())
    assert detail.json()["canAsk"] is True
    session_id = h.create()
    sessions = h.client.get(f"{BASE}/{KB}/sessions", headers=h.headers()).json()
    assert Session.model_validate(sessions["items"][0]).sessionId == session_id
    settings_path = f"{BASE}/{KB}/retrieval-settings"
    assert (
        Settings.model_validate(h.client.get(settings_path, headers=h.headers()).json()).topK == 5
    )
    messages_path = f"{BASE}/{KB}/sessions/{session_id}/messages"
    for revision, top_k in [(1, 1), (2, 2)]:
        saved = h.client.put(
            settings_path, headers=h.headers(), json={"topK": top_k, "expectedRevision": revision}
        )
        assert saved.status_code == 200
        assert saved.json()["revision"] == revision + 1
        assert h.client.get(settings_path, headers=h.headers()).json() == saved.json()
        headers = h.headers(key=str(uuid4()))
        answer = h.client.post(messages_path, headers=headers, json={"question": " 冷却检查 "})
        assert answer.status_code == 201
        assert answer.headers["x-trace-id"] == headers["X-Trace-Id"]
        assert answer.headers["cache-control"] == "no-store"
        message = Message.model_validate(answer.json())
        assert len(message.segments) == message.appliedTopK == top_k
        assert message.settingsRevision == revision + 1
        assert message.question == "冷却检查" and message.answerMode == "EXTRACTIVE"
        corpus = load_corpus(h.corpus_path)
        assert all(corpus.chunks[KB, s.source.chunkId] == s for s in message.segments)
    no_result = h.client.post(
        messages_path, headers=h.headers(key=str(uuid4())), json={"question": "月球紫水晶"}
    ).json()
    assert no_result["resultStatus"] == "NO_RESULTS" and no_result["segments"] == []
    history = h.client.get(messages_path, headers=h.headers()).json()
    assert len(history["items"]) == 3
    assert history["items"][0]["messageId"] == no_result["messageId"]


@pytest.mark.parametrize("value", [True, "1", 1.0, 0, 21, None])
def test_topk_strict_integer_bounds(tmp_path, monkeypatch, value):
    """不允许整数类型隐式转换。

    约束：布尔、字符串和浮点均拒绝；边界：非法更新不增加版本。
    """
    h = Harness(tmp_path, monkeypatch)
    path = f"{BASE}/{KB}/retrieval-settings"
    response = h.client.put(path, headers=h.headers(), json={"topK": value, "expectedRevision": 1})
    assert response.status_code == 422 and response.json()["code"] == "PARAM_INVALID"
    assert h.client.get(path, headers=h.headers()).json()["revision"] == 1


@pytest.mark.parametrize(
    "query,status",
    [
        ("?limit=0", 422),
        ("?limit=101", 422),
        ("?limit=true", 422),
        ("?limit=1&limit=2", 400),
        ("?user=any", 400),
        ("?cursor=", 400),
        ("?cursor=unknown", 400),
    ],
)
def test_query_validation(tmp_path, monkeypatch, query, status):
    """查询字段严格符合冻结协议。

    约束：未知、重复、过界均拒绝；边界：错误无原输入回显。
    """
    h = Harness(tmp_path, monkeypatch)
    response = h.client.get(BASE + query, headers=h.headers())
    assert response.status_code == status
    assert response.json()["details"] == []


@pytest.mark.parametrize(
    "case,status",
    [
        ("unknown", 400),
        ("empty", 422),
        ("long", 422),
        ("type", 422),
        ("duplicate", 400),
        ("malformed", 400),
        ("missing_key", 400),
    ],
)
def test_body_validation(tmp_path, monkeypatch, case, status):
    """输入错误没有历史副作用。

    约束：问题最长两千码点；边界：重复 JSON 字段也拒绝。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    before = h.counts()
    headers = h.headers(key=None if case == "missing_key" else str(uuid4()))
    kwargs = {"json": {"question": "冷却检查"}}
    if case == "unknown":
        kwargs["json"]["topK"] = 3
    elif case in {"empty", "long", "type"}:
        kwargs["json"]["question"] = {"empty": "  ", "long": "冷" * 2001, "type": 1}[case]
    elif case in {"duplicate", "malformed"}:
        kwargs = {"content": '{"question":"a","question":"b"}' if case == "duplicate" else "{"}
        headers["Content-Type"] = "application/json"
    response = h.client.post(f"{BASE}/{KB}/sessions/{session}/messages", headers=headers, **kwargs)
    assert response.status_code == status
    assert h.counts() == before


def test_pagination_domain_reauthorization_and_new_insertion(tmp_path, monkeypatch):
    """键集游标不重复旧记录且绑定主体与操作。

    约束：分页前重新授权；边界：新插入记录不会挤回旧页。
    """
    h = Harness(tmp_path, monkeypatch)
    sessions = {h.create() for _ in range(3)}
    path = f"{BASE}/{KB}/sessions"
    first = h.client.get(path + "?limit=1", headers=h.headers()).json()
    cursor = first["nextCursor"]
    h.create()
    second = h.client.get(path, params={"limit": 2, "cursor": cursor}, headers=h.headers()).json()
    assert {first["items"][0]["sessionId"], *(s["sessionId"] for s in second["items"])} == sessions
    assert second["nextCursor"] is None
    assert h.client.get(path, params={"cursor": cursor}, headers=h.headers(1)).status_code == 400
    assert h.client.get(BASE, params={"cursor": cursor}, headers=h.headers()).status_code == 400


def test_idempotency_fingerprint_and_unavailable_state(tmp_path, monkeypatch):
    """重放采用原始快照，库不可用阻止新写。

    约束：问题先去空白；边界：异参同键不能创建第二条记录。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    path = f"{BASE}/{KB}/sessions/{session}/messages"
    key = str(uuid4())
    first = h.client.post(path, json={"question": "冷却检查"}, headers=h.headers(key=key))
    h.client.put(
        f"{BASE}/{KB}/retrieval-settings",
        headers=h.headers(),
        json={"topK": 1, "expectedRevision": 1},
    )
    replay = h.client.post(path, json={"question": " 冷却检查 "}, headers=h.headers(key=key))
    assert replay.status_code == 201 and replay.json() == first.json()
    assert replay.headers["x-trace-id"] != first.headers["x-trace-id"]
    conflict = h.client.post(path, json={"question": "过滤器"}, headers=h.headers(key=key))
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    unavailable = h.client.get(f"{BASE}/{UNAVAILABLE_KB}", headers=h.headers()).json()
    assert not unavailable["canAsk"] and not unavailable["canConfigure"]
    result = h.client.post(
        f"{BASE}/{UNAVAILABLE_KB}/sessions", json={}, headers=h.headers(key=str(uuid4()))
    )
    assert result.status_code == 409 and result.json()["code"] == "SPACE_UNAVAILABLE"
