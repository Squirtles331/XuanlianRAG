"""私有登记损坏及边界字符的安全回归。

目的：验证失败关闭和输入原子性；约束：随机凭据不输出；边界：仅测试临时副本。
"""

import copy
import json
from uuid import uuid4

import pytest
from tests.unit.kb_slice.support import BASE, KB, Harness

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Environment, Settings
from industrial_ai.kb_slice.errors import SliceError
from industrial_ai.kb_slice.registry import load_registry

pytestmark = pytest.mark.security


@pytest.mark.parametrize(
    "fault",
    [
        "duplicate_token",
        "duplicate_owner",
        "duplicate_space",
        "duplicate_grant",
        "unknown_space",
        "invalid_source",
        "short_token",
        "bad_interval",
        "oversize",
        "duplicate_json",
    ],
)
def test_invalid_registry_never_uses_cached_permissions(tmp_path, monkeypatch, fault):
    """登记任何结构歧义必须关闭访问。

    约束：先验证过一次再损坏；边界：旧授权不可回退。
    """
    h = Harness(tmp_path, monkeypatch)
    assert h.client.get(BASE, headers=h.headers()).status_code == 200
    first, second = h.data["credentials"]
    if fault == "duplicate_token":
        second["token"] = first["token"]
    elif fault == "duplicate_owner":
        second["subject"] = first["subject"]
    elif fault == "duplicate_space":
        h.data["spaces"].append(copy.deepcopy(h.data["spaces"][0]))
    elif fault == "duplicate_grant":
        first["grants"].append(copy.deepcopy(first["grants"][0]))
    elif fault == "unknown_space":
        first["grants"][0]["kbId"] = str(uuid4())
    elif fault == "invalid_source":
        first["grants"][0]["sourceIds"] = ["invalid"]
    elif fault == "short_token":
        first["token"] = "invalid"
    elif fault == "bad_interval":
        first["expiresAt"] = first["validFrom"]
    h.save()
    if fault == "oversize":
        h.registry_path.write_text(" " * 1_048_577, encoding="utf-8")
    elif fault == "duplicate_json":
        h.registry_path.write_text('{"version":1,"version":1}', encoding="utf-8")
    response = h.client.get(BASE, headers=h.headers())
    assert response.status_code == 503
    assert response.json()["code"] == "UPSTREAM_UNAVAILABLE"
    assert not h.service._sessions and not h.service._receipts


def test_invalid_unicode_cannot_commit_poisoned_history(tmp_path, monkeypatch):
    """转义的孤立代理码点在写入前拒绝。

    约束：JSON解析成功仍须检查Unicode；边界：记录和回执数量不变。
    """
    h = Harness(tmp_path, monkeypatch)
    session = h.create()
    before = h.counts()
    headers = h.headers(key=str(uuid4()))
    headers["Content-Type"] = "application/json"
    response = h.client.post(
        f"{BASE}/{KB}/sessions/{session}/messages",
        content=json.dumps({"question": "\ud800"}),
        headers=headers,
    )
    assert response.status_code == 422 and response.json()["code"] == "PARAM_INVALID"
    assert h.counts() == before


def test_startup_missing_registry_and_malformed_authorization(tmp_path, monkeypatch):
    """启动及请求均无默认认证回退。

    约束：配置必须完整；边界：正常探针不提供业务访问权。
    """
    h = Harness(tmp_path, monkeypatch)
    headers = h.headers()
    headers["Authorization"] = "Bearer invalid"
    assert h.client.get(BASE, headers=headers).status_code == 401
    h.registry_path.unlink()
    with pytest.raises(SliceError, match="UPSTREAM_UNAVAILABLE"):
        load_registry(h.registry_path)
    with pytest.raises(RuntimeError, match="配置未就绪"):
        create_app(
            Settings(
                environment=Environment.DEV,
                database_url="sqlite:///:memory:",
                broker_url="memory://",
            )
        )
    monkeypatch.delenv("KB_DEV_REGISTRY_PATH")
    with pytest.raises(RuntimeError, match="私有登记"):
        create_app(
            Settings(
                environment=Environment.DEV,
                database_url="sqlite:///:memory:",
                broker_url="memory://",
            )
        )
