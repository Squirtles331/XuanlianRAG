"""运行待办的 HTTP 请求边界和 OpenAPI 契约。

离线检查入口、拒绝路径及文档，不为调用者构造可批准的身份。
"""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from industrial_ai.interfaces.human_actions import human_router

pytestmark = pytest.mark.contract
_ROOT = "/api/v1/human-actions"
_PATH = _ROOT + "/" + str(uuid4()) + "/decisions"
_HEADERS = {"Authorization": "Bearer fixture", "Idempotency-Key": "test"}
_BODY = {
    "expected_revision": 1,
    "subject_digest": "a" * 64,
    "decision": "approve",
    "nonce": "b" * 64,
}


@pytest.fixture()
def client():
    """让每个测试独立装配受保护的人工操作路由。

    无效输入必须在触及身份工厂之前终止。
    """

    def _unreachable(token, trace):
        """任何业务调用都说明参数校验失守。

        直接令测试失败，不提供主体、审批或模拟结果。
        """
        pytest.fail("非法请求进入业务层")

    app = FastAPI()
    app.include_router(human_router(_unreachable))
    with TestClient(app) as api:
        yield api


def test_public_contract_and_security(client):
    """待办只允许列表和决策，禁止公开内部创建和到期接口。

    文档必须明确请求凭证、幂等键和所有固定错误。
    """
    spec = client.get("/openapi.json").json()
    paths = spec["paths"]
    decisions = _ROOT + "/{action_id}/decisions"
    assert set(paths) == {_ROOT, decisions}
    assert set(paths[_ROOT]) == {"get"} and set(paths[decisions]) == {"post"}
    post = paths[decisions]["post"]
    for operation in (paths[_ROOT]["get"], post):
        assert operation["security"] == [{"AgentBearer": []}]
        assert {"200", "400", "401", "403", "409", "422", "503"} <= set(operation["responses"])
    assert any(p["name"] == "Idempotency-Key" and p["required"] for p in post["parameters"])
    body = spec["components"]["schemas"]["HumanDecision"]
    assert set(body["required"]) == set(_BODY) and body["additionalProperties"] is False
    assert set(body["properties"]["decision"]["enum"]) == {"approve", "reject"}
    assert "nonce" not in spec["components"]["schemas"]["PendingAction"]["properties"]
    assert client.get(_ROOT).status_code == 401
    assert client.get(_ROOT + "?actor=other", headers=_HEADERS).status_code == 400
    assert client.get(_ROOT + "?limit=101", headers=_HEADERS).status_code == 422
    assert (
        client.post(_PATH, headers={"Authorization": "Bearer test"}, json=_BODY).status_code == 400
    )


@pytest.mark.parametrize(
    "update",
    [
        {"actor": str(uuid4())},
        {"tenant_id": str(uuid4())},
        {"role": "admin"},
        {"status": "succeeded"},
        {"decision": "sign"},
        {"expected_revision": True},
        {"expected_revision": "1"},
        {"subject_digest": "A" * 64},
        {"nonce": "x"},
    ],
)
def test_no_client_identity_or_signoff(client, update):
    """拒绝上传可信字段、伪造签字及无效版本。

    错误响应一致脱敏且不可缓存，避免回显一次性凭证。
    """
    response = client.post(_PATH, json={**_BODY, **update}, headers=_HEADERS)
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["trace_id"] == response.headers["x-trace-id"]
    assert _BODY["nonce"] not in response.text and _BODY["subject_digest"] not in response.text
