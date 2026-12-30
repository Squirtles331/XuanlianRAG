"""工作台反馈回读、分页与经验候选跨包流程。

使用临时 PostgreSQL 与合成授权和脱敏引用，不连接外部业务系统。
"""

from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from industrial_ai.industry.assets.experience import Experiences, Ports, workbench_source
from industrial_ai.industry.assets.service import AssetCatalog, AssetPorts
from industrial_ai.interfaces.experience import experience_router
from industrial_ai.interfaces.workbench import workbench_router
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.agent_runtime.workbench import Feedback, Workbench
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp066_experience import proposal

pytestmark = pytest.mark.integration
BASE = "/api/v1/feedback"
CASES = "/api/v1/experience-candidates"


def _app(fx, seed):
    """用真实请求身份、授权和事务绑定反馈与候选。

    仅将合成的已脱敏来源提供给专业端口，禁止触发评价、签核和采纳。
    """

    def target(conn, access, data):
        """按回答与纠错对象的当前权限核对引用。

        使用真实授权查询，避免在测试应用中复用历史权限。
        """
        access.authorize(conn, data.result_id, Action.READ, str(data.expected_revision))
        if data.correction_ref:
            access.authorize(conn, data.correction_ref, Action.READ, "1")
        return True

    def work(token, trace):
        """每次请求重新绑定测试凭据与当前项目授权。

        保留现有资产事务的授权和审计行为。
        """
        access = fx.authenticate(fx.engine, token, trace)
        catalog = AssetCatalog(
            fx.engine,
            access,
            AssetPorts(
                GovernedReleases(fx.engine, access),
                lambda *_: False,
                lambda *_: False,
                lambda *_: False,
            ),
        )
        return Workbench(access, catalog.transaction, (), None, None, None, target, None)

    def enrich(conn, request, action):
        """按提交的反馈编号关联受控脱敏引用。

        作者、回答、纠错对象均须由真实反馈端再次核对。
        """
        return seed.model_copy(
            update={
                "tenant_id": fx.tenant,
                "project_id": fx.project,
                "author_id": fx.actor,
                "request": request,
            }
        )

    def experience(token, trace):
        """仅接入纠错候选与回读。

        提案不得触发后续人工决策和应用。
        """
        workbench = work(token, trace)
        return Experiences(
            workbench.access,
            Ports(
                workbench.transaction,
                workbench_source(workbench.correction, enrich),
                pytest.fail,
                pytest.fail,
                pytest.fail,
            ),
        )

    app = FastAPI()
    app.include_router(workbench_router(work))
    app.include_router(experience_router(experience))
    return app


def _submit(client, fx, seed, correction=False):
    """登记一条有对应回答授权的合成反馈。

    仅指定的纠错条目使用经验端口已经准备好的纠错对象。
    """
    data = Feedback(
        run_id=seed.run_id,
        result_id=seed.result_id if correction else uuid4(),
        expected_revision=seed.expected_revision,
        rating=1 if correction else 4,
        category=seed.category if correction else "useful",
        correction_ref=seed.correction_ref if correction else None,
    )
    fx.grant(data.result_id)
    if data.correction_ref:
        fx.grant(data.correction_ref)
    response = client.post(
        BASE, headers={"Idempotency-Key": uuid4().hex}, json=data.model_dump(mode="json")
    )
    assert response.status_code == 201, response.text
    return response.json()["feedback_id"], data


def test_feedback_to_experience_http(fx):
    """从本人有权读取的反馈中筛选纠错，再转入候选并回读。

    未发生自动采纳。撤回原纠错权限时，历史反馈、候选和重放均不得交付。
    """
    seed = proposal().source
    with TestClient(_app(fx, seed), headers={"Authorization": f"Bearer {fx.jti}"}) as client:
        ordinary, _ = _submit(client, fx, seed)
        identifier, answer = _submit(client, fx, seed, True)
        page = client.get(BASE, params={"corrections_only": "true", "run_id": str(seed.run_id)})
        assert page.status_code == 200, page.text
        (item,) = page.json()["items"]
        assert item["feedback_id"] == identifier
        assert item["feedback"] == answer.model_dump(mode="json")
        assert set(item) == {"feedback_id", "feedback", "created_at"}
        assert client.get(f"{BASE}/{identifier}").json() == item
        assert client.get(BASE, params={"result_id": str(uuid4())}).json()["items"] == []
        payload = seed.request.model_dump(mode="json") | {"feedback_id": identifier}
        key = {"Idempotency-Key": "candidate"}
        assert (
            client.post(CASES, json=payload | {"feedback_id": ordinary}, headers=key).status_code
            == 403
        )
        saved = client.post(CASES, json=payload, headers=key)
        assert saved.status_code == 201, saved.text
        assert saved.json()["state"] == "proposed"
        detail = f"{CASES}/{saved.json()['candidate_id']}"
        assert client.get(detail).json() == saved.json()
        assert client.post(CASES, json=payload, headers=key).json() == saved.json()
        fx.remove(answer.correction_ref)
        assert client.get(f"{BASE}/{identifier}").status_code == 403
        assert client.get(BASE, params={"corrections_only": "true"}).json()["items"] == []
        assert client.get(detail).status_code == 403
        assert client.post(CASES, json=payload, headers=key).status_code == 403


def test_personal_feedback_paging(fx):
    """同一时间提交的反馈仅以本人可见编号作为游标。

    不同项目、用户、租户、已撤权回答不进入页面，后来插入的新反馈不改变下一页。
    """
    seed = proposal().source
    with TestClient(_app(fx, seed), headers={"Authorization": f"Bearer {fx.jti}"}) as client:
        owned = dict(_submit(client, fx, seed) for _ in range(4))
        moved = [_submit(client, fx, seed)[0] for _ in range(3)]
        with fx.engine.begin() as conn:
            conn.execute(
                text("UPDATE qa_feedback SET created_at=now() WHERE tenant_id=:tenant"),
                {"tenant": fx.tenant},
            )
            conn.execute(
                text("UPDATE qa_feedback SET tenant_id=:other WHERE id=:id"),
                {"id": UUID(moved[0]), "other": uuid4()},
            )
            conn.execute(
                text("UPDATE qa_feedback SET project_id=:other WHERE id=:id"),
                {"id": UUID(moved[1]), "other": uuid4()},
            )
            conn.execute(
                text("UPDATE qa_feedback SET principal_id=:other WHERE id=:id"),
                {"id": UUID(moved[2]), "other": uuid4()},
            )
        first, hidden, second, last = sorted(owned, reverse=True)
        fx.remove(owned[hidden].result_id)
        page = client.get(BASE, params={"limit": 2})
        assert page.status_code == 200, page.text
        assert [item["feedback_id"] for item in page.json()["items"]] == [first, second]
        assert page.json()["next_cursor"] == second
        _submit(client, fx, seed)
        tail = client.get(BASE, params={"cursor": second, "limit": 2}).json()
        assert [item["feedback_id"] for item in tail["items"]] == [last]
        assert tail["next_cursor"] is None
        for invalid in [*moved, hidden, str(uuid4())]:
            assert client.get(f"{BASE}/{invalid}").status_code == 403
            assert client.get(BASE, params={"cursor": invalid}).status_code == 403
        assert (
            client.get(BASE, params={"cursor": second, "run_id": str(uuid4())}).status_code == 403
        )
        fx.remove(owned[second].result_id)
        assert client.get(BASE, params={"cursor": second}).status_code == 403
        fx.remove(fx.project)
        assert client.get(BASE).status_code == 403
        assert client.get(f"{BASE}/{first}").status_code == 403
