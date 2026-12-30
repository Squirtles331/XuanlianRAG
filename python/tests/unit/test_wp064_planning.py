"""合成模板与建设任务的离线验证。

不生成实际方案或代替专业确认。
"""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError
from tests.unit.test_wp019_models import _revision
from tests.unit.test_wp063_diagnosis import example

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.cards import Template
from industrial_ai.industry.assets.contracts import digest
from industrial_ai.industry.assets.diagnosis import Diagnosis
from industrial_ai.industry.assets.planning import (
    Blueprint,
    Initiative,
    Materials,
    Planning,
    Roadmap,
    WritingRequest,
    _outline,
)
from industrial_ai.interfaces.industrial_runs import industrial_run_router
from industrial_ai.runtime.agent_runtime.workbench import Entry, Workbench
from industrial_ai.runtime.task_engine.contracts import CreateTask


@pytest.mark.parametrize(
    "scene,path", [("analysis", "analyses"), ("diagnosis", "diagnoses"), ("planning", "plans")]
)
def test_industrial_http(scene, path) -> None:
    """使用合成 M05 绑定和可观察的提交端验证实际 HTTP 合同。

    无身份、权限不足、额外身份字段和缺少幂等键均不得触发提交。
    """
    project = uuid4()
    spec = _revision()
    entry = Entry(
        scene=scene,
        agent_id=uuid4(),
        release_id=uuid4(),
        label="合成",
        purpose=scene,
        profile_digest=spec.digest(),
    )
    binding = dict(
        agent_id=str(entry.agent_id),
        release_id=str(entry.release_id),
        manifest_id=str(entry.release_id),
        scope_type="project",
        purpose=entry.purpose,
        scope_id=str(project),
        digest=spec.digest(),
        definition=spec.model_dump(mode="json"),
    )
    task = CreateTask(
        agent_id=entry.agent_id,
        release_id=entry.release_id,
        purpose=scene,
        deadline=datetime.now(UTC) + timedelta(minutes=2),
        input_ref=uuid4(),
        input_digest="f" * 64,
    )
    received = []
    run = uuid4()

    def submit(data, key):
        """只记录已通过检查的委托和键。

        不运行真实模型或任务服务。
        """
        received.append((data, key))
        status = f"/api/v1/runs/{run}"
        return dict(task_id=uuid4(), run_id=run, status_url=status, events_url=status + "/events")

    def factory(credential, trace):
        """模拟工厂中的实际身份丢失或绑定失效。

        传给 HTTP 的错误不能披露内部诊断信息。
        """
        if credential != "fixture":
            raise DomainError(ErrorCode.AUTH_INVALID, "internal_credentials")
        work = Workbench(
            SimpleNamespace(project_id=project),
            lambda *_: nullcontext(),
            (entry,),
            lambda *_: binding,
            lambda *_: (),
            lambda *_: False,
            lambda *_: False,
            lambda *_: pytest.fail("禁止切换到问答通路"),
        )
        return work, SimpleNamespace(submit=submit)

    app = FastAPI()
    app.include_router(industrial_run_router(factory))
    url = f"/api/v1/{path}/runs"
    assert "202" in app.openapi()["paths"][url]["post"]["responses"]
    headers = {"Authorization": "Bearer fixture", "Idempotency-Key": "once"}
    body = task.model_dump(mode="json")
    with TestClient(app) as client:
        assert client.post(url, json=body).status_code == 401
        bad = client.post(url, json=body, headers={**headers, "Authorization": "Bearer invalid"})
        assert bad.status_code == 401
        assert bad.json()["trace_id"] == bad.headers["X-Trace-Id"]
        assert "internal_credentials" not in bad.text
        assert (
            client.post(url, json=body, headers={"Authorization": "Bearer fixture"}).status_code
            == 400
        )
        for change in (
            {"principal_id": str(uuid4())},
            {"method": "bypass"},
            {"input_digest": "bad"},
        ):
            assert client.post(url, json={**body, **change}, headers=headers).status_code == 422
        denied = client.post(url, json={**body, "release_id": str(uuid4())}, headers=headers)
        assert denied.status_code == 403 and not received
        response = client.post(url, json=body, headers=headers)
        assert response.status_code == 202
        assert response.json()["events_url"] == f"/api/v1/runs/{run}/events"
        assert received == [(task, "once")]
        binding["scope_id"] = str(uuid4())
        assert client.post(url, json=body, headers=headers).status_code == 403
        assert len(received) == 1


def route() -> Roadmap:
    """合成具有跨期依赖的路线。

    假设与费用不作为事实提交。
    """
    tasks = tuple(
        Initiative(
            key=k,
            goal="测试",
            gap="样本",
            evidence=(uuid4(),),
            phase=phase,
            dependencies=deps,
            priority=1,
            priority_basis="假设",
            improvement_hypothesis="待复核",
            budget_hypothesis=None,
            prerequisites="样本条件",
            risk="样本风险",
            owner=uuid4(),
        )
        for k, phase, deps in (("a", 1, ("b",)), ("b", 1, ()), ("c", 2, ()))
    )
    return Roadmap(diagnosis_digest="a" * 64, snapshot_digest="b" * 64, tasks=tasks)


def test_diagnosis_binding_is_request_scoped() -> None:
    """同一请求中为规划增加诊断确认检查，不改变原始授权函数。

    任何跨目录尝试或已损坏的诊断范围在访问模板前即被拒绝。
    """
    scope, _, _ = example()
    catalog = SimpleNamespace()
    plan = Planning(catalog, None, pytest.fail)
    diagnosis = Diagnosis(catalog, None, None, None)
    bound = plan.with_diagnosis(diagnosis, scope, uuid4())
    assert bound is not plan and bound.catalog is catalog
    assert plan.authorize is pytest.fail
    with pytest.raises(DomainError) as denied:
        plan.with_diagnosis(Diagnosis(SimpleNamespace(), None, None, None), scope, uuid4())
    assert denied.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(ValidationError):
        plan.with_diagnosis(diagnosis, scope.model_copy(update={"revision": True}), uuid4())


def test_dag() -> None:
    """依赖优先，后期任务不能成为前期任务的依赖。

    环与缺失节点都被拒绝。
    """
    path = route()
    assert path.sequence() == ("b", "a", "c")
    a, b, c = path.tasks
    for dep in ("a", "c", "missing"):
        changed = b.model_copy(update={"dependencies": (dep,)})
        with pytest.raises(DomainError):
            path.model_copy(update={"tasks": (a, changed, c)}).sequence()


def test_scenes() -> None:
    """已授权的规划发布不能被当作诊断运行。

    外部接口只接受输入引用以及发布和用途。
    """
    router = industrial_run_router(lambda *_: pytest.fail("不可提交"))
    assert {r.path for r in router.routes} == {
        "/api/v1/analyses/runs",
        "/api/v1/diagnoses/runs",
        "/api/v1/plans/runs",
        "/api/v1/materials/runs",
    }
    item = Entry(
        scene="planning",
        agent_id=uuid4(),
        release_id=uuid4(),
        label="计划",
        purpose="plan",
        profile_digest="f" * 64,
    )
    task = CreateTask(
        agent_id=item.agent_id,
        release_id=item.release_id,
        purpose=item.purpose,
        deadline=datetime.now(UTC) + timedelta(minutes=1),
        input_ref=uuid4(),
        input_digest="a" * 64,
    )
    work = Workbench(None, None, (item,), None, None, None, None, None)
    with pytest.raises(DomainError):
        work.require_scene("diagnosis", task)


@pytest.mark.parametrize(
    "kind", ["diagnosis", "construction", "transformation", "application", "presales"]
)
def test_outline(kind) -> None:
    """五类材料仅使用已选版本和全部声明的必需事实。

    预算假设不能变成章节中的事实。
    """
    path = route()
    template = Template(
        kind="I08",
        asset_key="fixture",
        industries=("fixture",),
        scenarios=(kind,),
        material_type=kind,
        sections=("overview",),
        required_facts=("sample",),
        layout="demo",
        formats=("md",),
    )
    req = WritingRequest(
        run_id=uuid4(),
        material_id=uuid4(),
        industry="fixture",
        kind=kind,
        template_revision=uuid4(),
        template_digest=digest(template.model_dump(mode="json")),
        snapshot_id=uuid4(),
        snapshot_digest=path.snapshot_digest,
        requested_format="md",
        diagnosis_digest=path.diagnosis_digest,
        roadmap=path,
    )
    section = Blueprint(key="overview", title="样本", required=("sample",))
    result = _outline(req, template, (section,))
    assert result["snapshot"]["ref"] == req.snapshot_id
    assert result["sections"] == [section.model_dump()]
    with pytest.raises(DomainError):
        _outline(req, template, (section.model_copy(update={"required": ("budget_hypothesis",)}),))
    with pytest.raises(DomainError):
        _outline(req, template.model_copy(update={"demonstration": True}), (section,))
    with pytest.raises(ValidationError):
        WritingRequest.model_validate(req.model_copy(update={"snapshot_digest": "f" * 64}))


class _ReviewDraft(BaseModel):
    """送审端读取的精简材料视图。

    保留实际提纲、章节及人工锁字段来观察同版内容变化。
    """

    material_id: UUID
    revision: int
    outline: Blueprint
    text: str
    locked: bool = False


@pytest.mark.parametrize(
    "change",
    [
        "same",
        "human_edit",
        "same_revision",
        "boolean",
        "locked",
        "template",
        "permission",
        "late_edit",
    ],
)
def test_review_is_bound_to_current_material(change) -> None:
    """依赖检查期间人工修改章节或换版，旧内容不能进入审核。

    版本号为布尔值时不能被当作首版。
    """
    request = WritingRequest(
        run_id=uuid4(),
        material_id=uuid4(),
        industry="fixture",
        kind="application",
        template_revision=uuid4(),
        template_digest="a" * 64,
        snapshot_id=uuid4(),
        snapshot_digest="b" * 64,
        requested_format="md",
    )
    chapter = Blueprint(key="overview", title="现状", required=("sample",))
    document = _ReviewDraft(
        material_id=request.material_id, revision=1, text="原文", outline=chapter
    )
    recorded = []
    reads = []

    def current(*_):
        """返回同一可见版本并记录再次读取的时机。

        第二次读取后模拟权限收回或重新核对期间发生的人工编辑。
        """
        reads.append(True)
        return document

    def changed(*_):
        """模拟编辑端在核对模板快照时提交。

        复用同一对象，用来发现仅比较对象身份的错误。
        """
        if change in ("human_edit", "same_revision"):
            document.text = "修改"
        if change == "human_edit":
            document.revision = 2
        if change == "locked":
            document.locked = True
        if len(reads) == 2 and change == "late_edit":
            document.text = "复核期间的人工作业"
        return not (len(reads) == 2 and change == "permission")

    service = Materials(
        SimpleNamespace(
            plan=lambda _: {
                **chapter.model_dump(),
                "title": "新版" if change == "template" else "现状",
            }
        ),
        Blueprint.model_validate,
        None,
        None,
        None,
        None,
        current,
        changed,
        lambda d, ref: recorded.append(ref),
    )
    report = uuid4()
    if change == "same":
        service.submit_review(request, 1, report)
        assert recorded == [report]
    else:
        with pytest.raises(DomainError) as exc:
            service.submit_review(request, True if change == "boolean" else 1, report)
        assert exc.value.code == ErrorCode.VERSION_CONFLICT
        assert not recorded
