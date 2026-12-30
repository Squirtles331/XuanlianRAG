"""R1 来源边界、回执优先级和运行容量回归。

目的：保留审查问题的可执行正反例；约束：仅虚构配置；边界：不修改既有验收断言。
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from tests.unit.kb_slice.support import BASE, KB, Harness
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from industrial_ai.kb_slice import __main__ as entrypoint
from industrial_ai.kb_slice import service as service_module
from industrial_ai.kb_slice.errors import SliceError

pytestmark = pytest.mark.security


@pytest.mark.parametrize(
    "peer", ["192.0.2.10", "2001:db8::1", "0.0.0.0", "localhost", "invalid", None]
)
def test_r1_factory_non_loopback_peer_rejected(tmp_path, monkeypatch, peer):
    """即使Host及委派合法，非环回连接仍被拒绝。

    约束：覆盖独立工厂注册路径；边界：拒绝之前后没有业务副作用。
    """
    h = Harness(tmp_path, monkeypatch)
    before = h.counts()
    address = None if peer is None else (peer, 54321)
    with TestClient(h.app, base_url="http://127.0.0.1:8000", client=address) as client:
        response = client.post(
            f"{BASE}/{KB}/sessions", json={}, headers=h.headers(key=str(uuid4()))
        )
    assert response.status_code == 403 and response.json()["code"] == "FORBIDDEN"
    assert h.counts() == before


@pytest.mark.parametrize("header", ["X-Forwarded-For", "Forwarded", "X-Real-IP"])
def test_r1_proxy_header_cannot_replace_peer(tmp_path, monkeypatch, header):
    """误配信任全部代理也不能把外部连接洗成环回。

    约束：使用真实Uvicorn代理中间件；边界：原始转发头在应用层拒绝。
    """
    h = Harness(tmp_path, monkeypatch)
    proxy = ProxyHeadersMiddleware(h.app, trusted_hosts="*")
    headers = h.headers()
    headers[header] = "127.0.0.1" if header != "Forwarded" else "for=127.0.0.1"
    with TestClient(
        proxy, base_url="http://127.0.0.1:8000", client=("192.0.2.10", 54321)
    ) as client:
        response = client.get(BASE, headers=headers)
    assert response.status_code == 403
    assert not h.service._receipts and not h.service._sessions


@pytest.mark.parametrize("peer", ["127.0.0.1", "127.0.0.2", "::1"])
def test_r1_real_loopback_peer_retains_authenticated_access(tmp_path, monkeypatch, peer):
    """IPv4与IPv6环回按原身份规则访问。

    约束：环回不代替认证；边界：无委派仍401。
    """
    h = Harness(tmp_path, monkeypatch)
    with TestClient(h.app, base_url="http://127.0.0.1:8000", client=(peer, 54321)) as client:
        assert client.get(BASE, headers=h.headers()).status_code == 200
        assert client.get(BASE).status_code == 401


def test_r1_supported_entry_disables_proxy_interpretation(tmp_path, monkeypatch):
    """专用模块入口必须关闭代理来源解释。

    约束：这里只检查装配，真实HTTP另有集成轨；边界：不启动额外后台服务。
    """
    h = Harness(tmp_path, monkeypatch)
    received = {}

    def capture(app, **kwargs):
        received.update(kwargs)
        assert app is h.app

    monkeypatch.setattr(entrypoint, "create_app", lambda: h.app)
    monkeypatch.setattr(entrypoint.uvicorn, "run", capture)
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    entrypoint.main()
    assert received["host"] == "127.0.0.1"
    assert received["proxy_headers"] is False
    assert received["access_log"] is False and received["workers"] == 1


@pytest.mark.parametrize("question", ["冷却检查", "另外问题"])
def test_r1_revoked_receipt_hidden_before_fingerprint(tmp_path, monkeypatch, question):
    """撤权后的同键同参和异参均为404。

    约束：不暴露存在性或原文；边界：仍可见时异参保持409。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    path = f"{BASE}/{KB}/sessions/{session}/messages"
    key = str(uuid4())
    assert (
        h.client.post(path, json={"question": "冷却检查"}, headers=h.headers(key=key)).status_code
        == 201
    )
    conflict = h.client.post(path, json={"question": "另外问题"}, headers=h.headers(key=key))
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    h.data["credentials"][0]["grants"][0]["sourceIds"] = []
    h.save()
    before = h.counts()
    result = h.client.post(path, json={"question": question}, headers=h.headers(key=key))
    assert result.status_code == 404 and result.json()["code"] == "NOT_FOUND"
    assert result.json()["details"] == []
    assert h.counts() == before


def test_r1_no_authorized_sources_is_not_no_results(tmp_path, monkeypatch):
    """无来源权限不可登记成功空回答。

    约束：合法范围内无匹配仍正常；边界：未知来源属于依赖错误。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    path = f"{BASE}/{KB}/sessions/{session}/messages"
    valid = h.client.post(
        path, json={"question": "月球紫水晶"}, headers=h.headers(key=str(uuid4()))
    )
    assert valid.status_code == 201 and valid.json()["resultStatus"] == "NO_RESULTS"
    for sources, status in [([], 403), ([str(uuid4())], 503)]:
        h.data["credentials"][0]["grants"][0]["sourceIds"] = sources
        h.save()
        before = h.counts()
        result = h.client.post(
            path, json={"question": "冷却检查"}, headers=h.headers(key=str(uuid4()))
        )
        assert result.status_code == status
        assert h.counts() == before


def test_r1_empty_result_revoked_during_retrieval_cannot_commit(tmp_path, monkeypatch):
    """零命中在检索期间失去全部来源也必须失败。

    约束：保留真实检索，仅控制时序；边界：释放占用且不登记消息或回执。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    before = h.counts()
    entered, release = threading.Event(), threading.Event()
    original = service_module.retrieve

    def delayed(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(service_module, "retrieve", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(h.service.ask, KB, session, "月球紫水晶", str(uuid4()), *h.auth())
        try:
            assert entered.wait(5)
            h.data["credentials"][0]["grants"][0]["sourceIds"] = []
            h.save()
        finally:
            release.set()
        with pytest.raises(SliceError, match="FORBIDDEN"):
            future.result(timeout=5)
    assert h.counts() == before


def test_r1_permanent_capacity_and_cursor_exhaustion(tmp_path, monkeypatch):
    """记录满额不可重试，列表游标耗尽使用已冻结503。

    约束：保留成功回执且不放宽容量；边界：游标压力注入仅构造资源数量。
    """
    h = Harness(tmp_path, monkeypatch)
    key = str(uuid4())
    first = h.client.post(f"{BASE}/{KB}/sessions", json={}, headers=h.headers(key=key))
    for _ in range(49):
        h.service.create_session(KB, str(uuid4()), *h.auth())
    full = h.client.post(f"{BASE}/{KB}/sessions", json={}, headers=h.headers(key=str(uuid4())))
    assert full.status_code == 429 and full.json()["retryable"] is False
    assert "retry-after" not in full.headers
    assert (
        h.client.post(f"{BASE}/{KB}/sessions", json={}, headers=h.headers(key=key)).json()
        == first.json()
    )
    h.client.get(f"{BASE}/{KB}/sessions?limit=1", headers=h.headers())
    cursor = next(iter(h.service._cursors.values()))
    assert cursor.expires > time.monotonic()
    h.service._cursors = {str(i): cursor for i in range(10000)}
    exhausted = h.client.get(f"{BASE}/{KB}/sessions?limit=1", headers=h.headers())
    assert exhausted.status_code == 503
    assert exhausted.json()["code"] == "UPSTREAM_UNAVAILABLE"
    assert "retry-after" not in exhausted.headers


def test_r1_transient_capacity_retry_hint(tmp_path, monkeypatch):
    """只有临时并发满额携带等待提示。

    约束：达到原有八个并发上限；边界：并发退出后沿原键可成功。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    barrier = threading.Barrier(9)
    release = threading.Event()
    original = service_module.retrieve
    retry_key = str(uuid4())

    def delayed(*args):
        barrier.wait(timeout=5)
        assert release.wait(5)
        return original(*args)

    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=8) as pool:
        patch.setattr(service_module, "retrieve", delayed)
        futures = [
            pool.submit(h.service.ask, KB, session, "冷却检查", str(uuid4()), *h.auth())
            for _ in range(8)
        ]
        try:
            barrier.wait(timeout=5)
            response = h.client.post(
                f"{BASE}/{KB}/sessions/{session}/messages",
                json={"question": "冷却检查"},
                headers=h.headers(key=retry_key),
            )
            assert response.status_code == 429 and response.json()["retryable"] is True
            assert response.headers["retry-after"] == "1"
        finally:
            release.set()
        for future in futures:
            assert future.result(timeout=5).resultStatus == "ANSWERED"
    assert not h.service._pending
    retry = h.client.post(
        f"{BASE}/{KB}/sessions/{session}/messages",
        json={"question": "冷却检查"},
        headers=h.headers(key=retry_key),
    )
    assert retry.status_code == 201


def test_r1_full_messages_keep_receipt_without_retry_hint(tmp_path, monkeypatch):
    """问答记录满额也不是临时拥塞。

    约束：真实填满一百条且原回执可读；边界：新的失败不改变计数。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    key = str(uuid4())
    first = h.service.ask(KB, session, "冷却检查", key, *h.auth())
    for _ in range(99):
        h.service.ask(KB, session, "冷却检查", str(uuid4()), *h.auth())
    path = f"{BASE}/{KB}/sessions/{session}/messages"
    before = h.counts()
    response = h.client.post(
        path, json={"question": "冷却检查"}, headers=h.headers(key=str(uuid4()))
    )
    assert response.status_code == 429 and response.json()["retryable"] is False
    assert "retry-after" not in response.headers
    replay = h.client.post(path, json={"question": "冷却检查"}, headers=h.headers(key=key))
    assert replay.status_code == 201 and replay.json()["messageId"] == first.messageId
    assert h.counts() == before
