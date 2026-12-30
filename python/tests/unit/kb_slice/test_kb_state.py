"""检索、并发和容量的单元验证。

目的：覆盖原子状态边界；约束：仅虚构输入；边界：延迟注入是测试手段而非联调证据。
"""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from tests.unit.kb_slice.support import KB, PRIVATE_KB, Harness

from industrial_ai.kb_slice import service as service_module
from industrial_ai.kb_slice.corpus import lexical_terms, load_corpus, retrieve
from industrial_ai.kb_slice.errors import SliceError

pytestmark = pytest.mark.unit


def test_lexical_sources_limits_and_no_match(tmp_path, monkeypatch):
    """真实原文匹配、稳定排序和零命中。

    约束：从临时语料读取；边界：不会构造固定回答。
    """
    h = Harness(tmp_path, monkeypatch)
    corpus = load_corpus(h.corpus_path)
    ids = frozenset(h.data["credentials"][0]["grants"][0]["sourceIds"])
    found = retrieve(corpus, KB, ids, "冷却检查", 2)
    assert len(found) == 2
    assert all(corpus.chunks[KB, s.source.chunkId] == s for s in found)
    assert found == retrieve(corpus, KB, ids, "冷却检查", 2)
    assert retrieve(corpus, KB, ids, "月球紫水晶", 5) == ()
    assert lexical_terms("DEMO-C01 冷却检查") == {"demo-c01", "冷却", "却检", "检查"}


@pytest.mark.parametrize("fault", ["long_text", "bad_lines", "duplicate", "too_many", "version"])
def test_corpus_invalid_fails_closed(tmp_path, monkeypatch, fault):
    """非法语料不降级为无结果。

    约束：真实损坏文件；边界：只修改测试副本。
    """
    h = Harness(tmp_path, monkeypatch)
    data = json.loads(h.corpus_path.read_text(encoding="utf-8"))
    doc = data["documents"][0]
    if fault == "long_text":
        doc["lines"][0] = "长" * 2001
    elif fault == "bad_lines":
        doc["chunks"][0]["endLine"] = 999
    elif fault == "duplicate":
        doc["chunks"].append(doc["chunks"][0])
    elif fault == "version":
        doc["version"] = True
    else:
        doc["chunks"] = [dict(doc["chunks"][0], chunkId=str(uuid4())) for _ in range(257)]
    h.corpus_path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SliceError, match="UPSTREAM_UNAVAILABLE"):
        load_corpus(h.corpus_path)


def test_cas_concurrency_and_user_library_isolation(tmp_path, monkeypatch):
    """同时修改同一版本只有一个成功。

    约束：使用真实锁；边界：其他主体及库维持默认。
    """
    h = Harness(tmp_path, monkeypatch)

    def update(top_k):
        try:
            return h.service.save_settings(KB, top_k, 1, *h.auth()).revision
        except SliceError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(update, [1, 2]))
    assert sorted(map(str, results)) == ["2", "REVISION_CONFLICT"]
    assert h.service.read("getSettings", KB, "", *h.auth(1))["revision"] == 1
    assert h.service.read("getSettings", PRIVATE_KB, "", *h.auth())["topK"] == 5


@pytest.mark.parametrize("revoke", [False, True])
def test_inflight_same_key_snapshot_and_revocation(tmp_path, monkeypatch, revoke):
    """在途幂等、配置快照以及提交时再授权。

    约束：事件等待最多五秒；边界：撤权失败不留下半条历史或占用。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    started, release = threading.Event(), threading.Event()
    original = service_module.retrieve

    def delayed(*args):
        started.set()
        assert release.wait(5)
        return original(*args)

    monkeypatch.setattr(service_module, "retrieve", delayed)
    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(h.service.ask, KB, session, "冷却检查", key, *h.auth())
        try:
            assert started.wait(5)
            with pytest.raises(SliceError, match="REQUEST_IN_PROGRESS"):
                h.service.ask(KB, session, "冷却检查", key, *h.auth())
            h.service.save_settings(KB, 1, 1, *h.auth())
            if revoke:
                h.data["credentials"][0]["grants"][0]["sourceIds"] = []
                h.save()
        finally:
            release.set()
        if revoke:
            with pytest.raises(SliceError, match="NOT_FOUND"):
                future.result(timeout=5)
            assert h.service._messages[session] == []
        else:
            result = future.result(timeout=5)
            assert result.settingsRevision == 1 and result.appliedTopK == 5
            assert h.service.ask(KB, session, "冷却检查", key, *h.auth()) == result
    assert not h.service._pending


def test_failed_retrieval_releases_key(tmp_path, monkeypatch):
    """检索失败允许修复后沿同键重试。

    约束：错误必须显式；边界：失败期间没有新记录和回执。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    key = str(uuid4())
    before = h.counts()

    def timeout(*args):
        raise SliceError("UPSTREAM_TIMEOUT")

    with monkeypatch.context() as patch:
        patch.setattr(service_module, "retrieve", timeout)
        with pytest.raises(SliceError, match="UPSTREAM_TIMEOUT"):
            h.service.ask(KB, session, "冷却检查", key, *h.auth())
    assert h.counts() == before
    assert h.service.ask(KB, session, "冷却检查", key, *h.auth()).resultStatus == "ANSWERED"


def test_capacity_and_successful_replay(tmp_path, monkeypatch):
    """容量满额拒绝新写但保留回执可读。

    约束：通过真实调用填满容量；边界：不直接伪造内部计数。
    """
    h = Harness(tmp_path, monkeypatch)
    session_key = str(uuid4())
    first = h.service.create_session(KB, session_key, *h.auth())
    for _ in range(49):
        h.service.create_session(KB, str(uuid4()), *h.auth())
    with pytest.raises(SliceError, match="CAPACITY_LIMIT"):
        h.service.create_session(KB, str(uuid4()), *h.auth())
    assert h.service.create_session(KB, session_key, *h.auth()) == first
    question_key = str(uuid4())
    result = h.service.ask(KB, first.sessionId, "冷却检查", question_key, *h.auth())
    for _ in range(99):
        h.service.ask(KB, first.sessionId, "冷却检查", str(uuid4()), *h.auth())
    with pytest.raises(SliceError, match="CAPACITY_LIMIT"):
        h.service.ask(KB, first.sessionId, "冷却检查", str(uuid4()), *h.auth())
    assert h.service.ask(KB, first.sessionId, "冷却检查", question_key, *h.auth()) == result
