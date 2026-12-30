"""WP-024 从 FastAPI 到 M09 工作进程及 SSE 的本机纵向验证。

只在测试中装配合成对象库和能力端口。真实 PG 决定授权、状态和回执。
服务重建、取消和重放使用真实代码，不代表容器准入或真实外部模型验收。
"""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.execution import AgentRuns, ExecutionBindings, content_digest
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway.contracts import ModelResponse
from industrial_ai.platform.security.contracts import DataLevel
from industrial_ai.runtime.agent_registry.contracts import RevisionSpec
from industrial_ai.runtime.agent_runtime.contracts import AgentInput
from industrial_ai.runtime.agent_runtime.service import PreparedContext, RuntimePorts
from industrial_ai.runtime.task_engine.contracts import RunStatus
from industrial_ai.runtime.task_engine.human import HumanActions, HumanRequest
from industrial_ai.runtime.task_engine.leases import Effect, Output
from tests.integration.test_wp019_registry import _revision
from tests.integration.test_wp020_tasks import setup_task as setup_task

pytestmark = [pytest.mark.integration, pytest.mark.contract, pytest.mark.e2e]


class _Fixture:
    """只在本次测试进程记录合成调用和输出对象。

    无任何模型权重、真实令牌或计费，测试限定于协议和恢复行为。
    """

    def __init__(self, fx):
        self.fx = fx
        self.inputs = {}
        self.outputs = {}
        self.requests = []
        self.receipt = uuid4()
        self.budget = uuid4()
        self.profile = uuid4()
        self.fx.grant(self.budget)
        self.fx.grant(self.receipt)
        self.block = False
        self.partial = False
        self.started = Event()
        self.resume = Event()

    def create(self, engine, access, registry, tasks):
        """为每次请求重新绑定可信身份和当前授权。

        对象读写、能力选择与执行端共用同一组合入口。
        """
        ports = ExecutionBindings(
            scope=lambda a, d: (self.budget, None),
            read=lambda a, r: self.inputs[r],
            save=self.save,
            ports=self.ports,
            strategies={},
            intent=self.intent,
            admit=lambda conn, run, cp, e: e.slot == "model" and cp.input_ref in self.inputs,
        )
        return AgentRuns(engine, access, registry, tasks, bindings=ports)

    def intent(self, ctx, slot):
        """给本次合成调用独立分配动作引用。

        仅测试注册表内的固定模型操作，不发送真实请求。
        """
        ref = uuid4()
        self.fx.grant(ref)
        return Effect(slot=slot, intent_ref=ref, args_digest="a" * 64)

    def save(self, ctx, result):
        """登记返回的合成结构化结果并授权当前主体。

        只有成功提交检查点后，运行查询才应看到该对象。
        """
        out = Output(ref=uuid4(), digest=content_digest(result))
        self.outputs[out.ref] = result
        self.fx.grant(out.ref)
        return out

    def ports(self, ctx):
        """从实际发布服务读取修订，为测试网关提供显式输入。

        不使用运行时请求字段决定模型、鉴权、费用或信任级别。
        """

        def _resolve(c):
            data = self.fx.service.resolve(c.agent_id, c.purpose, c.release_id)
            return RevisionSpec.model_validate(data["definition"])

        def _assemble(c, s, i):
            return PreparedContext(
                c.release_id,
                s.model_profile_ref,
                self.profile,
                s.prompt_ref,
                "synthetic",
                "scope",
                DataLevel.D2_INTERNAL,
            )

        return RuntimePorts(
            resolve=_resolve,
            authorize=lambda c, r: c.budget_ref == self.budget,
            cancelled=lambda c: False,
            assemble=_assemble,
            gateway=self,
            receipts=lambda c, result: (self.receipt,),
        )

    def invoke(self, request, should_cancel):
        """合成能力合同只记录调用，不产生推理或真实费用。

        可在事务外等待另一连接完成取消，检测是否存在带锁调用行为。
        """
        assert not should_cancel()
        self.requests.append(request)
        self.started.set()
        if self.block:
            assert self.resume.wait(12)
        return ModelResponse(
            request_id=request.request_id,
            profile_id=request.profile_id,
            model="test-only",
            structured={"demo": "private-fixture-value"},
            partial=self.partial,
        )

    def client(self):
        """装配真实测试 ASGI 客户端，传递本地的合成凭据引用。

        不读取客户身份或外部服务。
        """
        app = create_app(
            Settings(
                _env_file=None,
                environment="test",
                database_url=os.environ["INDUSTRIAL_TEST_PG_URL"],
            ),
            agent_access=self.fx.authenticate,
            agent_runs=self.create,
        )
        return TestClient(app, headers={"Authorization": "Bearer " + self.fx.jti})

    def request(self, req, name="small"):
        """模拟上游先登记对象、再引用其固定摘要的协议。

        提交端点不接收自报的预算、身份、会话版本或模型参数。
        """
        inp = AgentInput(
            payload={name: "fixture"},
            invocation_mode="standalone",
            expected_schema={"type": "object"},
        )
        self.inputs[req.input_ref] = inp
        return req.model_dump(mode="json", exclude={"agent_id"}) | {
            "input_digest": content_digest(inp)
        }


def test_double_agent_restart_and_resume_sse(setup_task):
    """两个不同的发布并行提交与执行，新装配的进程只靠 PG 和授权引用恢复。

    同键重放不能重复开销。检查运行详情、输出、使用回执和事件重连。
    """
    fx, svc, req = setup_task
    app = _Fixture(fx)
    other = fx.agent("extract")
    release = fx.release(other, _revision("large", "extractor"))
    other_ref = uuid4()
    fx.grant(other_ref)
    cases = [
        (req, "small"),
        (
            req.model_copy(
                update={"agent_id": other, "release_id": release, "input_ref": other_ref}
            ),
            "large",
        ),
    ]
    accepted = []
    with app.client() as client:
        for data, name in cases:
            uri = f"/api/v1/agents/{data.agent_id}/runs"
            body = app.request(data, name)
            headers = {"Idempotency-Key": name}
            response = client.post(uri, json=body, headers=headers)
            assert response.status_code == 202, response.text
            entry = response.json()
            accepted.append(entry)
            assert client.post(uri, json=body, headers=headers).json() == entry
        assert not app.requests

    # 独立装配模拟工作服务重启，HTTP 实例不保存运行权威。
    def _execute(entry):
        runner = app.create(fx.engine, fx.access, fx.service, svc)
        lease = runner.worker.claim(UUID(entry["run_id"]), "worker", 60)
        return runner.execute(lease)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(_execute, accepted))
    assert [r["status"] for r in results] == ["succeeded", "succeeded"], results
    assert len(app.requests) == 2
    assert {r.agent_ref for r in app.requests} == {str(other), str(req.agent_id)}
    with app.client() as client:
        for (data, _), entry in zip(cases, accepted, strict=True):
            url = entry["status_url"]
            assert client.get(url).json()["release_id"] == str(data.release_id)
            cp = svc.checkpoint(UUID(entry["run_id"]))
            assert cp.budget_receipt_id == app.receipt
            assert app.outputs[cp.output_ref].usage_receipt_refs == (app.receipt,)
            step = client.get(url + "/steps").json()["items"][0]
            assert step["input_ref"] == str(data.input_ref)
            assert step["output_ref"] == str(cp.output_ref)
            stream = client.get(
                entry["events_url"], headers={"Last-Event-ID": entry["run_id"] + ":2"}
            )
            assert stream.status_code == 200 and "succeeded" in stream.text
            assert "private-fixture-value" not in stream.text
            assert "id: " + entry["run_id"] + ":3" in stream.text
            assert client.get(url + "/snapshot").json()["run"]["status"] == "succeeded"


def test_cancel_slow_external_action_has_no_false_success(setup_task):
    """在测试网关等待时并发取消，未确认的外部动作只能等待对账。

    如果调用时仍持有数据库锁，另一请求无法在等待窗口内完成。
    """
    fx, svc, req = setup_task
    app = _Fixture(fx)
    app.block = True
    with app.client() as client, ThreadPoolExecutor(1) as pool:
        accepted = client.post(
            f"/api/v1/agents/{req.agent_id}/runs",
            json=app.request(req),
            headers={"Idempotency-Key": "slow"},
        ).json()
        run = UUID(accepted["run_id"])
        runtime = app.create(fx.engine, fx.access, fx.service, svc)
        lease = runtime.worker.claim(run, "slow", 60)
        job = pool.submit(runtime.execute, lease)
        try:
            assert app.started.wait(5)
            resp = client.post(
                accepted["status_url"] + "/cancel",
                json={"expected_revision": 3},
                headers={"Idempotency-Key": "stop"},
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["status"] == "waiting_reconciliation"
        finally:
            app.resume.set()
        with pytest.raises(DomainError) as exc:
            job.result(timeout=10)
        assert exc.value.code == ErrorCode.STALE_FENCE
        assert not app.outputs and len(app.requests) == 1
        assert svc.checkpoint(run).output_ref is None


def test_bad_input_and_partial_results_are_explicit(setup_task):
    """输入内容被替换时不得创建任务，真实部分结果保留部分状态。

    同一个幂等键在第一次失败回滚后仍可安全重试。
    """
    fx, svc, req = setup_task
    app = _Fixture(fx)
    app.partial = True
    with app.client() as client:
        uri = f"/api/v1/agents/{req.agent_id}/runs"
        body = app.request(req)
        headers = {"Idempotency-Key": "partial"}
        assert (
            client.post(uri, json=body | {"input_digest": "0" * 64}, headers=headers).status_code
            == 409
        )
        assert not svc.list_tasks(None, 10)["items"]
        result = client.post(uri, json=body, headers=headers)
        assert result.status_code == 202, result.text
        accepted = result.json()
        service = app.create(fx.engine, fx.access, fx.service, svc)
        lease = service.worker.claim(UUID(accepted["run_id"]), "test", 60)
        assert service.execute(lease)["status"] == "partial_succeeded"
        assert "partial_succeeded" in client.get(accepted["events_url"]).text


def test_task_center_controls_wait_failure_and_replay(setup_task):
    """B12 通过同一组 HTTP 接口跟踪暂停、恢复、待办、失败和手动重试。

    保留旧运行和版本，失败后只允许明确的无副作用重试，不能刷新预算。
    """
    fx, svc, req = setup_task
    app = _Fixture(fx)
    with app.client() as client:
        accepted = client.post(
            f"/api/v1/agents/{req.agent_id}/runs",
            json=app.request(req),
            headers={"Idempotency-Key": "review"},
        ).json()
        run = UUID(accepted["run_id"])
        url = accepted["status_url"]
        assert client.get("/api/v1/tasks").json()["items"][0]["run_id"] == str(run)
        svc.transition(run, 2, RunStatus.RUNNING)
        for op, version, status in [("pause", 3, "paused"), ("resume", 4, "queued")]:
            response = client.post(
                url + "/" + op, json={"expected_revision": version}, headers={"Idempotency-Key": op}
            )
            assert response.json()["status"] == status
        svc.transition(run, 5, RunStatus.RUNNING)
        ref = uuid4()
        fx.grant(ref)
        action = HumanActions(svc).request(
            run,
            6,
            HumanRequest(
                subject_ref=ref,
                subject_version=1,
                subject_digest="d" * 64,
                required_role="admin",
                allowed_actions=("approve", "reject"),
                expires_at=req.deadline,
            ),
        )
        pending = client.get("/api/v1/human-actions")
        assert action["nonce"] not in pending.text and action["action_id"] in pending.text
        receipt = client.post(
            "/api/v1/human-actions/" + action["action_id"] + "/decisions",
            json={
                "decision": "approve",
                "expected_revision": 1,
                "subject_digest": "d" * 64,
                "nonce": action["nonce"],
            },
            headers={"Idempotency-Key": "allow"},
        )
        assert receipt.status_code == 200, receipt.text
        runtime = app.create(fx.engine, fx.access, fx.service, svc)
        lease = runtime.worker.claim(run, "first", 60)
        failed = runtime.worker.fail(lease, ErrorCode.NODE_DISABLED)
        assert failed["status"] == "failed"
        events = client.get(accepted["events_url"])
        assert "human.waiting" in events.text and "human.decision" in events.text
        assert action["nonce"] not in events.text
        retry = client.post(
            url + "/retry",
            json={"expected_revision": failed["row_version"]},
            headers={"Idempotency-Key": "retry"},
        )
        assert retry.status_code == 202, retry.text
        new = UUID(retry.json()["run_id"])
        assert client.get(retry.json()["status_url"]).json()["retry_of"] == str(run)
        assert runtime.execute(runtime.worker.claim(new, "second", 60))["status"] == "succeeded"
        assert len(app.requests) == 1 and app.requests[0].reservation_id == app.budget
        assert client.get(url).json()["status"] == "failed"


def test_task_center_historical_child_is_authorized_and_traced(setup_task):
    """B12 用本租户历史子运行样本核对父子关系、根游标和授权过滤。

    此处只验证已存在的关系，不创建或执行真实多智能体计划。
    """
    fx, svc, req = setup_task
    run = UUID(svc.create(req, "parent")["run_id"])
    child = uuid4()
    # 准备只读历史关系的专用夹具。与父行使用相同的任务、固定输入和租户。
    with fx.engine.begin() as conn:
        ids = {"child": child, "parent": run, "tenant": fx.tenant, "cp": uuid4()}
        conn.execute(
            text(
                "INSERT INTO task_run(id,tenant_id,task_id,root_run_id,parent_run_id,"
                "run_kind,release_id,status,deadline,trace_id) SELECT :child,tenant_id,task_id,"
                "root_run_id,id,'agent',release_id,'queued',deadline,trace_id FROM task_run WHERE "
                "tenant_id=:tenant AND id=:parent"
            ),
            ids,
        )
        conn.execute(
            text(
                "INSERT INTO task_checkpoint(id,tenant_id,run_id,version,body,digest,"
                "trace_id) SELECT :cp,tenant_id,:child,version,body,digest,trace_id "
                "FROM task_checkpoint WHERE tenant_id=:tenant AND run_id=:parent"
            ),
            ids,
        )
    with _Fixture(fx).client() as client:
        url = f"/api/v1/runs/{run}/children"
        [item] = client.get(url).json()["items"]
        assert item["run_id"] == str(child) and item["parent_run_id"] == str(run)
        assert item["root_run_id"] == str(run)
        fx.remove(req.input_ref)
        assert client.get(url).status_code == 403


def test_submission_does_not_fall_back_when_binding_is_missing(setup_task):
    """真实身份解析通过仍需显式装配运行服务。

    缺失依赖不得退化为无预算的直接排队。
    """
    fx, svc, req = setup_task
    settings = Settings(
        _env_file=None, environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]
    )
    calls = []

    def _resolve(engine, credential, trace):
        calls.append(trace)
        return fx.authenticate(engine, credential, trace)

    with TestClient(create_app(settings, agent_access=_resolve)) as client:
        response = client.post(
            f"/api/v1/agents/{req.agent_id}/runs",
            json=_Fixture(fx).request(req),
            headers={"Authorization": "Bearer " + fx.jti, "Idempotency-Key": "missing"},
        )
        assert response.status_code == 503 and len(calls) == 1
        assert svc.list_tasks(None, 5)["items"] == []
