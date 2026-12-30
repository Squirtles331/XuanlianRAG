"""从问答历史定位已提交答复，继而反馈和登记纠错候选。

用独立数据库、真实会话及任务提交路径，结果来自已知的无答案合成样例。
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.execution import AgentRuns, ExecutionBindings, content_digest
from industrial_ai.bootstrap.industrial import IndustrialPorts
from industrial_ai.bootstrap.qa_history import HistoryReader
from industrial_ai.contracts.qa import answer_schema
from industrial_ai.industry.assets.experience import Ports
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.agent_registry.contracts import CreateRevision
from industrial_ai.runtime.agent_runtime.contracts import AgentInput, AgentResult
from industrial_ai.runtime.agent_runtime.journal import AgentJournal
from industrial_ai.runtime.task_engine.service import TaskService
from industrial_ai.runtime.task_engine.worker import WorkerRuntime
from tests.integration.test_compat_registry import config
from tests.integration.test_wp019_registry import _revision
from tests.integration.test_wp019_registry import fx as fx
from tests.integration.test_wp024_agent_runs import _Fixture
from tests.unit.test_wp066_experience import proposal

pytestmark = pytest.mark.integration
SESSION = "/api/v1/sessions"
FEEDBACK = "/api/v1/feedback"


class Questions(_Fixture):
    """受控的问答对象输入、历史读取和反馈来源校验。

    提交无答案的合成记录以验证闭环，不访问外部模型或业务系统。
    """

    def __init__(self, fx):
        super().__init__(fx)
        fx.dependencies()
        definition = _revision().model_dump(mode="json")
        data = definition["definition"]
        data["input_schema"] = {
            "type": "object",
            "properties": {"question": {"type": "string"}},
            "required": ["question"],
        }
        data["output_schema"] = answer_schema()
        for kind, name in (
            ("knowledge_generation", "knowledge_bindings"),
            ("context_profile", "context_profile_ref"),
            ("retrieval_profile", "retrieval_profile_ref"),
        ):
            ref = {"resource_key": kind, "version": "1"}
            fx.manifest(dict(resource_kind=kind, config={"label": kind}, **ref))
            data[name] = [ref] if name == "knowledge_bindings" else ref
        self.agent = fx.agent("questions")
        self.release = fx.release(self.agent, CreateRevision.model_validate(definition))
        self.selection = dict(
            agent_id=str(self.agent), purpose="fixture", release_id=str(self.release)
        )
        self.source = proposal().source
        fx.grant(self.source.correction_ref)
        self.live = True
        self.mismatch = False

    def create(self, engine, access, registry, tasks):
        """按请求装配受控对象读写，历史走正式的摘要和来源复核。

        无答案样例无引用片段，禁止降级读取其他知识来源。
        """
        return AgentRuns(
            engine,
            access,
            registry,
            tasks,
            bindings=ExecutionBindings(
                scope=lambda *_: (self.budget, None),
                read=lambda a, r: self.inputs[r],
                save=self.save,
                ports=pytest.fail,
                strategies={},
                history=HistoryReader(
                    None, pytest.fail, lambda a, r: self.outputs[r], lambda *_: self.live
                ),
            ),
        )

    def open(self, client, key="session"):
        """创建有期限的固定会话，验证幂等重放。

        问题只传已登记对象的摘要和标识。
        """
        until = datetime.now(UTC) + timedelta(minutes=5)
        data = self.selection | {"expires_at": until.isoformat()}
        response = client.post(SESSION, json=data, headers={"Idempotency-Key": key})
        assert response.status_code == 201, response.text
        assert (
            client.post(SESSION, json=data, headers={"Idempotency-Key": key}).json()
            == response.json()
        )
        return SESSION + "/" + response.json()["session_id"] + "/messages"

    def ask(self, client, path):
        """从 HTTP 提问得到运行标识，未完成时历史与反馈不可见。

        真实的最终检查点由测试工作进程提交。
        """
        ref = uuid4()
        self.fx.grant(ref)
        self.inputs[ref] = AgentInput(
            payload={"question": "合成问题"},
            invocation_mode="standalone",
            expected_schema=answer_schema(),
        )
        body = self.selection | dict(
            input_ref=str(ref),
            input_digest=content_digest(self.inputs[ref]),
            deadline=(datetime.now(UTC) + timedelta(minutes=2)).isoformat(),
        )
        accepted = client.post(path, json=body, headers={"Idempotency-Key": ref.hex})
        assert accepted.status_code == 202, accepted.text
        return UUID(accepted.json()["run_id"])

    def complete(self, run):
        """只提交结构化的无证据结果，保持 M09 的版本和检查点约束。

        交付后的反馈不应依赖调用方猜测输出对象或任务版本。
        """
        fx = self.fx
        tasks = TaskService(fx.engine, fx.access, registry=fx.service)
        worker = WorkerRuntime(tasks)
        lease = worker.claim(run, "local", 60)
        output = self.save(
            None,
            AgentResult(
                answer="无可用依据", structured_output={"outcome": "NO_ANSWER", "claims": []}
            ),
        )
        journal = AgentJournal(fx.engine, fx.access, fx.service)
        worker.complete(lease, output, record=journal.complete)
        self.source = self.source.model_copy(
            update=dict(
                tenant_id=fx.tenant,
                project_id=fx.project,
                author_id=fx.actor,
                run_id=run,
                result_id=output.ref,
                expected_revision=tasks.get_run(run)["row_version"],
                origin_agent=self.agent,
                consumers=(self.agent,),
            )
        )
        return output.ref

    def policy(self, conn, access, turn, correction):
        """对已登记反馈对象逐条授权，保留来源撤回能力。

        不允许反馈来源端替换运行或输出。
        """
        assert turn.result_ref in self.outputs
        if correction:
            access.authorize(conn, correction, Action.READ, "1")
        return self.live

    def experiences(self, engine, access):
        """只为脱敏纠错提供业务绑定，未经过评测不能采纳。

        注入故意失配的结果编号验证工作台绑定不能被替换。
        """
        from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
        from industrial_ai.runtime.workflow_definition.service import WorkflowRegistry

        registry = WorkflowRegistry(engine, access, NodeCatalog())

        def enrich(conn, request, action):
            """读取当前纠错的测试投影。

            正常时保留原答复及运行标识。
            """
            return self.source.model_copy(
                update={
                    "request": request,
                    "run_id": uuid4() if self.mismatch else self.source.run_id,
                }
            )

        return Ports(
            registry.transaction,
            enrich,
            lambda *_: self.assessment,
            lambda *_: self.proof,
            pytest.fail,
        )

    def browser(self, review=None):
        """用相同的请求认证器装配反馈与经验候选。

        后续读取不复用创建时的主体或权限。
        """
        ports = IndustrialPorts.basic(
            answer_policy=self.policy, experience=self.experiences, review_correction=review
        )
        app = create_app(
            config(), agent_access=self.fx.authenticate, agent_runs=self.create, industrial=ports
        )
        return TestClient(app, headers={"Authorization": "Bearer " + self.fx.jti})


def test_question_history_to_feedback_and_experience(fx):
    """从历史回执生成反馈并转为纠错候选，撤销来源后各读取端同时拒绝。

    禁止未完成、其他对象、旧版本以及被专业端换掉的纠错关联。
    """
    q = Questions(fx)
    with q.browser() as client:
        path = q.open(client)
        run = q.ask(client, path)
        assert client.get(path, params=q.selection).json()["items"] == []
        key = {"Idempotency-Key": "rate"}
        rating = dict(category="wrong", rating=1, correction_ref=str(q.source.correction_ref))
        assert (
            client.post(
                FEEDBACK,
                json=rating | dict(run_id=str(run), result_id=str(uuid4()), expected_revision=1),
                headers=key,
            ).status_code
            == 403
        )
        result = q.complete(run)
    with q.browser() as client:
        history = client.get(path, params=q.selection)
        assert history.status_code == 200, history.text
        (turn,) = history.json()["items"]
        assert turn["run_id"] == str(run) and turn["result_id"] == str(result)
        assert (
            turn["expected_revision"] == q.source.expected_revision
            and turn["outcome"] == "NO_ANSWER"
        )
        body = rating | {k: turn[k] for k in ("run_id", "result_id", "expected_revision")}
        for wrong in (
            {"result_id": str(uuid4())},
            {"expected_revision": turn["expected_revision"] + 1},
            {"run_id": str(uuid4())},
        ):
            assert client.post(FEEDBACK, json=body | wrong, headers=key).status_code == 403
        saved = client.post(FEEDBACK, json=body, headers=key)
        assert saved.status_code == 201, saved.text
        assert client.post(FEEDBACK, json=body, headers=key).json() == saved.json()
        url = "/api/v1/experience-candidates"
        request = q.source.request.model_dump(mode="json") | saved.json()
        commands = {"Idempotency-Key": "submit"}
        q.mismatch = True
        rejected = client.post(url, json=request, headers=commands)
        assert rejected.json()["code"] == "EVIDENCE_REVOKED", rejected.text
        q.mismatch = False
        candidate = client.post(url, json=request, headers=commands)
        assert candidate.status_code == 201, candidate.text
        assert candidate.json()["state"] == "proposed"
        detail = url + "/" + candidate.json()["candidate_id"]
        assert client.get(detail).json() == candidate.json()
        q.live = False
        assert client.get(path, params=q.selection).status_code == 403
        assert client.post(FEEDBACK, json=body, headers=key).status_code == 403
        assert client.get(FEEDBACK).json()["items"] == []
        assert client.get(detail).status_code == 403


def test_session_directory_reopens_only_the_selected_publication(fx):
    """按发布重开当事人的会话，翻页间新建会话不能覆盖旧条目。

    不接受其他用途、未知游标和失效的发布，目录不包含正文。
    """
    q = Questions(fx)
    with q.browser() as client:
        first = q.open(client, "old").split("/")[-2]
        second = q.open(client, "recent").split("/")[-2]
    with q.browser() as client:
        params = q.selection | {"limit": 1}
        page = client.get(SESSION, params=params)
        assert page.status_code == 200, page.text
        (item,) = page.json()["items"]
        assert item["session_id"] == page.json()["next_cursor"] == second
        assert set(item) == {
            "session_id",
            "agent_id",
            "release_id",
            "purpose",
            "version",
            "expires_at",
        }
        q.open(client, "new")
        older = client.get(SESSION, params=params | {"cursor": second})
        assert older.json()["next_cursor"] is None
        assert [x["session_id"] for x in older.json()["items"]] == [first]
        for changes in ({"cursor": str(uuid4())}, {"purpose": "different"}):
            assert client.get(SESSION, params=params | changes).status_code == 403
        assert client.get(SESSION, params=params | {"limit": 51}).status_code == 422
        assert client.get(SESSION, params=params | {"tenant_id": str(fx.tenant)}).status_code == 400
        fx.remove(q.release)
        assert client.get(SESSION, params=params).status_code == 403


@pytest.mark.parametrize(
    "source", ["input", "answer", "correction", "release", "suspend", "revoke"]
)
def test_feedback_rechecks_live_objects_after_commit(fx, source):
    """撤权后隐藏旧反馈并拒绝相同命令重放。

    输出对象、输入、发布和登记纠错分别受控，不能依赖上次成功的回执。
    """
    q = Questions(fx)
    with q.browser() as client:
        path = q.open(client)
        run = q.ask(client, path)
        result = q.complete(run)
        key = {"Idempotency-Key": "feedback"}
        body = dict(
            run_id=str(run),
            result_id=str(result),
            expected_revision=q.source.expected_revision,
            correction_ref=str(q.source.correction_ref),
            category="wrong",
            rating=2,
        )
        saved = client.post(FEEDBACK, json=body, headers=key)
        assert saved.status_code == 201, saved.text
        status = 403
        if source == "suspend":
            fx.m04.suspend(q.release)
            status = 409
        elif source == "revoke":
            fx.m04.revoke(q.release)
        else:
            fx.remove(
                {
                    "input": next(iter(q.inputs)),
                    "answer": result,
                    "correction": q.source.correction_ref,
                    "release": q.release,
                }[source]
            )
        assert client.get(FEEDBACK + "/" + saved.json()["feedback_id"]).status_code == status
        assert client.post(FEEDBACK, json=body, headers=key).status_code == status
        page = client.get(FEEDBACK)
        assert page.status_code == 200, page.text
        assert page.json()["items"] == []


def test_review_uses_permitted_redacted_source_without_private_session(fx):
    """独立审核只允许使用受权脱敏投影，不能读取原作者私有反馈或问答。

    使用合成评价和拒绝凭据验证独立审核。目标为拒绝，不执行任何资产登记。
    """
    from industrial_ai.industry.assets.experience import Decision
    from tests.unit.test_wp066_experience import score

    q = Questions(fx)
    author = fx.actor
    reviewer = uuid4()
    with q.browser() as client:
        path = q.open(client)
        run = q.ask(client, path)
        result = q.complete(run)
        body = dict(
            run_id=str(run),
            result_id=str(result),
            expected_revision=q.source.expected_revision,
            correction_ref=str(q.source.correction_ref),
            category="wrong",
            rating=2,
        )
        saved = client.post(FEEDBACK, json=body, headers={"Idempotency-Key": "rate"}).json()
        cases = "/api/v1/experience-candidates"
        created = client.post(
            cases,
            json=q.source.request.model_dump(mode="json") | saved,
            headers={"Idempotency-Key": "propose"},
        ).json()
        detail = cases + "/" + created["candidate_id"]
        q.assessment = score(proposal()).model_copy(
            update={
                "candidate_digest": created["subject_digest"],
                "covered_agents": q.source.consumers,
                "synthetic": True,
            }
        )
        assessed = client.post(
            detail + "/evaluations",
            json=dict(expected_revision=1, evaluation_id=str(q.assessment.evaluation_id)),
            headers={"Idempotency-Key": "evaluate"},
        )
        assert assessed.status_code == 200, assessed.text
        q.proof = Decision(
            proof_id=uuid4(),
            reviewer=reviewer,
            subject_digest=assessed.json()["subject_digest"],
            signed_at=datetime.now(UTC),
            expires_at=fx.expiry,
            verdict="reject",
        )
        command = {
            "json": dict(expected_revision=2, proof_id=str(q.proof.proof_id)),
            "headers": {"Idempotency-Key": "review"},
        }
        assert client.post(detail + "/decisions", **command).status_code == 403
    # 新审核人另行认证。只授予项目与脱敏案例的权限，不授权原问答输入输出。
    fx.actor = reviewer
    fx.jti = uuid4().hex
    fx.grant(fx.project)
    with q.browser() as client:
        assert client.get(detail).status_code == 403

    def shared(conn, access, feedback, owner, data):
        """用授权记录验证脱敏案例、目标和原答复的精确对应。

        审核操作的角色及签核能力仍由经验服务另行检查。
        """
        access.authorize(conn, q.source.permission_ref, Action.READ, "1")
        access.authorize(conn, q.source.redacted_ref, Action.READ, q.source.redacted_digest)
        access.authorize(conn, q.source.request.asset_id, Action.READ, "1")
        return (
            owner == author
            and str(feedback) == saved["feedback_id"]
            and data.run_id == run
            and data.result_id == result
            and data.expected_revision == q.source.expected_revision
            and data.correction_ref == q.source.correction_ref
            and q.live
        )

    with q.browser(shared) as client:
        assert client.get(detail).status_code == 403
        for ref in (q.source.permission_ref, q.source.redacted_ref, q.source.request.asset_id):
            fx.grant(ref)
        assert client.get(path, params=q.selection).status_code == 403
        assert client.get(FEEDBACK + "/" + saved["feedback_id"]).status_code == 403
        assert client.get(FEEDBACK).json()["items"] == []
        assert client.get(detail).json() == assessed.json()
        verdict = client.post(detail + "/decisions", **command)
        assert verdict.status_code == 200, verdict.text
        assert verdict.json()["state"] == "rejected"
        assert client.post(detail + "/decisions", **command).json() == verdict.json()
        fx.remove(q.source.permission_ref)
        assert client.get(detail).status_code == 403
        assert client.post(detail + "/decisions", **command).status_code == 403
