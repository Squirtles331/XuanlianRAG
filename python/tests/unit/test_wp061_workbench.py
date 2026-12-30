"""工作台与问答入口离线行为。

只用虚构的联合发布与主体，不接入模型。
"""

from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from tests.unit.test_wp019_models import _revision

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.contracts.qa import answer_schema
from industrial_ai.interfaces.workbench import workbench_router
from industrial_ai.runtime.agent_runtime.workbench import (
    Entry,
    Feedback,
    Shortcut,
    Workbench,
    eligible,
)


def test_entry() -> None:
    """问答入口必须匹配相同项目、发布和配置摘要。

    缺少知识绑定的发布不允许承接资料提要。
    """
    project = uuid4()
    ref = {"resource_key": "unit", "version": "1"}
    for valid in (True, False):
        spec = _revision(
            output_schema=answer_schema(),
            knowledge_bindings=[ref] if valid else [],
            context_profile_ref=ref,
            retrieval_profile_ref=ref,
        )
        item = Entry(
            scene="summary",
            agent_id=uuid4(),
            release_id=uuid4(),
            label="提要",
            purpose="summary",
            profile_digest=spec.digest(),
        )
        binding = dict(
            agent_id=str(item.agent_id),
            release_id=str(item.release_id),
            manifest_id=str(item.release_id),
            scope_type="project",
            purpose=item.purpose,
            scope_id=str(project),
            digest=spec.digest(),
            definition=spec.model_dump(mode="json"),
        )
        if valid:
            eligible(item, project, binding)
        else:
            with pytest.raises(DomainError):
                eligible(item, project, binding)
        with pytest.raises(DomainError):
            eligible(item, uuid4(), binding)


def test_routing_and_limits() -> None:
    """仅显式注册既定工作台资源。

    用户不能向反馈注入审批字段，异常必须对应真实运行。
    """
    router = workbench_router(lambda *_: None)
    assert {route.path for route in router.routes} == {
        "/api/v1/workbench",
        "/api/v1/sessions/{session_id}/summaries",
        "/api/v1/feedback",
        "/api/v1/feedback/{feedback_id}",
    }
    with pytest.raises(ValidationError):
        Feedback.model_validate(
            dict(
                run_id=uuid4(),
                result_id=uuid4(),
                expected_revision=1,
                rating=5,
                category="wrong",
                approve=True,
            )
        )
    with pytest.raises(ValidationError):
        Shortcut(kind="pending", ref=uuid4(), revision=1)


def test_personal_feedback_query_contract() -> None:
    """反馈读取路由必须带认证头且不接受客户端指定主体。

    在进入凭据工厂和业务事务前拒绝重复游标、非法页长和越权筛选字段。
    """
    app = FastAPI()
    app.include_router(workbench_router(lambda *_: pytest.fail("无效查询不应读取反馈")))
    with TestClient(app) as client:
        url = "/api/v1/feedback"
        assert client.get(url).status_code == 401
        assert client.get(f"{url}/{uuid4()}").status_code == 401
        client.headers["Authorization"] = "Bearer fixture"
        for query in ("limit=51", "limit=0", "cursor=bad", "run_id=bad", "result_id=bad"):
            assert client.get(f"{url}?{query}").status_code == 422
        for query in ("tenant_id=bad", "project_id=bad", "principal_id=bad", "cursor=a&cursor=b"):
            assert client.get(f"{url}?{query}").status_code == 400


@pytest.mark.parametrize("window", [True, 1.0, 0, 51])
def test_feedback_window_checked_before_access(window) -> None:
    """在工作台服务内部也校验分页范围。

    直接由其他模块调用时不能绕过 HTTP 入口的分页限制。
    """
    work = Workbench(None, None, (), None, None, None, None, None)
    with pytest.raises(DomainError) as exc:
        work.list_feedback(limit=window)
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID


@pytest.mark.parametrize(
    "mismatch", [{"scope_type": "tenant"}, {"manifest_id": str(uuid4())}, {"manifest_id": None}, {}]
)
def test_entry_rejects_inconsistent_registry_binding(mismatch):
    """目录中提供的归属层和清单必须与当前项目及固定发布一致。

    相同作用域编号和配置摘要也不能证明已绑定到同一个联合发布。
    """
    spec = _revision()
    project = uuid4()
    entry = Entry(
        scene="analysis",
        agent_id=uuid4(),
        release_id=uuid4(),
        purpose="analysis",
        label="资料分析",
        profile_digest=spec.digest(),
    )
    binding = dict(
        agent_id=str(entry.agent_id),
        release_id=str(entry.release_id),
        manifest_id=str(entry.release_id),
        scope_type="project",
        scope_id=str(project),
        purpose=entry.purpose,
        digest=spec.digest(),
        definition=spec.model_dump(mode="json"),
    )
    eligible(entry, project, binding)
    if not mismatch:
        del binding["scope_type"], binding["manifest_id"]
    with pytest.raises(DomainError) as exc:
        eligible(entry, project, binding | mismatch)
    assert exc.value.code == ErrorCode.ACL_DENIED


@pytest.mark.parametrize("limit", [True, 1.5, 0, 51])
def test_dashboard_rejects_non_integral_window(limit) -> None:
    """非法窗口必须在读取前拒绝。

    浮点上限会绕过基于相等判断的停止条件。
    """
    work = Workbench(
        SimpleNamespace(project_id=uuid4()),
        lambda *_: nullcontext(),
        (),
        None,
        lambda *_: (),
        None,
        None,
        None,
    )
    with pytest.raises(DomainError) as exc:
        work.view(limit)
    assert exc.value.code == ErrorCode.PLAN_LIMIT


@pytest.mark.parametrize("failure_at", [1, 2])
@pytest.mark.parametrize(
    "code",
    [ErrorCode.APPROVAL_REQUIRED, ErrorCode.VERSION_CONFLICT, ErrorCode.DEPENDENCY_UNAVAILABLE],
)
def test_entry_expiry_does_not_hide_other_entries_or_tasks(failure_at, code) -> None:
    """单项审批在首次读取或交付复核时过期，其他入口和任务仍可使用。

    版本冲突与依赖故障必须原样报告，不能把异常数据当成普通审批失效。
    """
    spec = _revision()
    project = uuid4()
    current = Entry(
        scene="analysis",
        agent_id=uuid4(),
        release_id=uuid4(),
        purpose="analysis",
        label="资料分析",
        profile_digest=spec.digest(),
    )
    affected = current.model_copy(update={"agent_id": uuid4(), "release_id": uuid4()})
    task = Shortcut(kind="task", ref=uuid4(), run_id=uuid4(), revision=1)
    checked = []

    def resolve(conn, access, agent, purpose, release):
        """一次只改变一个固定入口的解析结果。

        通过调用次数分别覆盖初筛和交付前的复核。
        """
        checked.append(agent)
        if agent == affected.agent_id and checked.count(agent) == failure_at:
            raise DomainError(code, "入口不可用")
        return dict(
            agent_id=str(agent),
            release_id=str(release),
            manifest_id=str(release),
            scope_type="project",
            scope_id=str(project),
            purpose=purpose,
            digest=spec.digest(),
            definition=spec.model_dump(mode="json"),
        )

    work = Workbench(
        SimpleNamespace(project_id=project),
        lambda *_: nullcontext(),
        (affected, current),
        resolve,
        lambda *_: (task,),
        lambda *_: True,
        None,
        None,
    )
    if code != ErrorCode.APPROVAL_REQUIRED:
        with pytest.raises(DomainError) as exc:
            work.view()
        assert exc.value.code == code
        return
    visible = work.view()
    assert visible.entries == (current,)
    assert visible.items == (task,)
    assert checked.count(affected.agent_id) == failure_at
    assert checked.count(current.agent_id) == 2


def test_dashboard_rechecks_visible_items_after_scanning() -> None:
    """第二条快捷方式的检查期间，第一条授权可能被撤回。

    输出不得包含失效对象，也不得继续无界扫描被拒绝的候选。
    """
    items = tuple(Shortcut(kind="document", ref=uuid4(), revision=1) for _ in range(2))
    allowed = {x.ref for x in items}

    def inspect(conn, access, item):
        """模拟同一事务内后续授权检查触发策略升级。

        第一项在第二项被选中之前可读。
        """
        if item == items[1]:
            allowed.discard(items[0].ref)
        return item.ref in allowed

    work = Workbench(
        SimpleNamespace(project_id=uuid4()),
        lambda *_: nullcontext(),
        (),
        None,
        lambda *_: items,
        inspect,
        None,
        None,
    )
    assert work.view(2).items == (items[1],)


def test_dashboard_source_cannot_expand_scan_limit() -> None:
    """异常端口忽略 limit 时也有固定扫描上限。

    未通过检查的对象仍占用本次读取预算。
    """
    checked = []
    items = tuple(Shortcut(kind="document", ref=uuid4(), revision=1) for _ in range(10))
    work = Workbench(
        SimpleNamespace(project_id=uuid4()),
        lambda *_: nullcontext(),
        (),
        None,
        lambda *_: iter(items),
        lambda c, a, item: checked.append(item),
        None,
        None,
    )
    assert work.view(2).items == ()
    assert checked == list(items[:2])
