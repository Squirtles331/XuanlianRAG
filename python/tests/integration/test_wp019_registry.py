"""WP-019 在真实 PostgreSQL 验证完整的注册、授权、发布及历史查询。

使用每例独立的临时签名、主体与租户。所有发布和审批都是合成夹具的逻辑演练。
"""

import hmac
import json
import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event, text

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.contracts import ReleaseManifest
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.security.contracts import Action
from industrial_ai.platform.security.identity import IdentityVerifier
from industrial_ai.platform.security.pg_access import PgAccess
from industrial_ai.runtime.agent_registry.contracts import (
    BindRelease,
    CreateAgent,
    CreateRevision,
    RetireAgent,
)
from industrial_ai.runtime.agent_registry.service import AgentRegistry

pytestmark = pytest.mark.integration
BASE = "/api/v1/agents"


def _revision(profile="small", strategy="qa", expected=0, kind="configured"):
    """生成具有精确提示词与模型引用的合成修订。

    为两个不同的配置使用不同的必填字段，避免仅断言对象标识不同。
    """
    return CreateRevision.model_validate(
        {
            "expected_revision": expected,
            "definition": {
                "type": kind,
                "role_key": "consultant",
                "execution_strategy": strategy,
                "input_schema": {
                    "type": "object",
                    "required": [profile],
                    "properties": {profile: {"type": "string"}},
                },
                "output_schema": {"type": "object"},
                "prompt_ref": {"resource_key": "prompt", "version": "1"},
                "model_profile_ref": {"resource_key": profile, "version": "1"},
            },
        }
    )


class _RegistryFixture:
    """真实身份与 ACL 数据的测试装配。

    项目授权、对象授权和清单授权分别写入，便于独立撤销各层权限。
    """

    def __init__(self, engine: Engine):
        """初始化模拟签名者，创建已验证的请求上下文。

        即使具有管理员角色，也只能访问已逐项授权的对象。
        """
        self.engine = engine
        self.tenant, self.actor, self.project = uuid4(), uuid4(), uuid4()
        self.secret = uuid4().hex
        self.jti = uuid4().hex
        self.expiry = datetime.now(UTC) + timedelta(minutes=10)
        self.access = self.authenticate(engine, self.jti, uuid4())
        self.m04 = GovernedReleases(engine, self.access)
        self.service = AgentRegistry(
            engine, self.access, frozenset({"registered_qa"}), releases=self.m04
        )
        self.grant(self.project)

    def authenticate(self, engine, token, trace):
        """用临时签名和显式租户、项目验证请求。

        不接受传入的身份断言，调用方只持有测试凭据引用。
        """
        assert token == self.jti
        claims = {
            "iss": "test",
            "aud": "agents",
            "tenant": str(self.tenant),
            "sub": str(self.actor),
            "exp": self.expiry.timestamp(),
            "roles": ["admin"],
            "policy_revision": 1,
            "jti": self.jti,
        }
        signature = hmac.new(
            self.secret.encode(), repr(sorted(claims.items())).encode(), "sha256"
        ).hexdigest()
        return PgAccess.authenticate(
            engine,
            verifier=IdentityVerifier("test", "agents", {"test": self.secret}),
            claims=claims,
            signature=signature,
            kid="test",
            tenant_id=self.tenant,
            project_id=self.project,
            trace_id=trace,
        )

    def grant(self, ref, actions=tuple(Action)):
        """在当前项目添加明确的资源授权。

        仅插入虚构主体的条目，不替换既有权限。
        """
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO resource_acl(id,tenant_id,project_id,"
                    "resource_id,subject_id,actions,policy_revision) "
                    "VALUES (:id,:t,:p,:r,:a,CAST(:actions AS json),1)"
                ),
                dict(
                    id=uuid4(),
                    t=self.tenant,
                    p=self.project,
                    r=ref,
                    a=self.actor,
                    actions=json.dumps(actions),
                ),
            )

    def remove(self, ref):
        """模拟授权管理员对当前租户中某一资源撤权。

        删除后复用相同请求上下文，确保服务没有缓存旧的允许结果。
        """
        with self.engine.begin() as conn:
            conn.execute(
                text("DELETE FROM resource_acl WHERE tenant_id=:t AND resource_id=:r"),
                {"t": self.tenant, "r": ref},
            )

    def agent(self, name):
        """登记定义后由独立授权环节开放访问。

        调用创建接口本身不增加权限。
        """
        ref = UUID(self.service.create(CreateAgent(agent_key=name, name=name), name)["agent_id"])
        self.grant(ref)
        return ref

    def manifest(self, template, expected=0, *, publish=True):
        """通过 M04 的真实入口验证并发布合成清单。

        失败分支可停在草稿阶段，不伪造已发布状态。
        """
        m = ReleaseManifest(tenant_id=self.tenant, **template)
        ref = m.manifest_id
        self.grant(ref)
        self.m04.save(m)
        if publish:
            checked = self.m04.validate(ref)
            self.m04.approve(ref, expected_digest=checked.content_digest, expires_at=self.expiry)
            self.m04.publish(ref, expected_row_version=expected)
        return ref

    def dependencies(self):
        """发布三个独立依赖，供多个修订复用。

        返回标识用于验证撤销传递依赖时固定版本也会失效。
        """
        return [
            self.manifest(
                dict(resource_kind=kind, resource_key=key, version="1", config={"label": key})
            )
            for kind, key in (
                ("prompt_revision", "prompt"),
                ("model_profile", "small"),
                ("model_profile", "large"),
            )
        ]

    def release(self, agent, revision):
        """注册新修订，取回待批准的清单，再绑定明确用途。

        清单版本使用修订序号，初次切换的期望行版本是零。
        """
        entry = self.service.add_revision(agent, revision, uuid4().hex)
        ref = UUID(entry["revision_id"])
        validated = self.service.validate(agent, ref)
        assert validated["valid"]
        manifest = self.manifest(validated["manifest"], revision.expected_revision)
        data = BindRelease(manifest_id=manifest, revision_id=ref, purpose="fixture")
        key = uuid4().hex
        bound = self.service.bind_release(agent, data, key)
        assert bound == self.service.bind_release(agent, data, key)
        assert bound["release_id"] == str(manifest)
        return manifest


@pytest.fixture
def fx() -> Iterator[_RegistryFixture]:
    """只在显式配置的测试数据库运行集成轨。

    用后释放连接，保留隔离的租户记录供核查审计。
    """
    url = os.getenv("INDUSTRIAL_TEST_PG_URL")
    if not url:
        pytest.skip("未指定 PostgreSQL 测试库")
    engine = create_engine(url)
    try:
        yield _RegistryFixture(engine)
    finally:
        engine.dispose()


def test_project_acl_idempotency_pagination_retirement_and_audit(fx):
    """同一创建命令并发重试只生效一次，同键异载和同名定义均冲突。

    验证授权过滤、注销保留历史、回执重放不能绕过撤权及审计脱敏。
    """
    service = fx.service
    data = CreateAgent(agent_key="private-key", name="private-name")
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: service.create(data, "same-key"), range(4)))
    assert results.count(results[0]) == 4
    agent = UUID(results[0]["agent_id"])
    assert service.list_agents(None, 20)["items"] == []
    for new, key in [
        (CreateAgent(agent_key="other", name="other"), "same-key"),
        (data, "other-key"),
        (CreateAgent(agent_key="other", name=data.name), "another-key"),
    ]:
        with pytest.raises(DomainError) as error:
            service.create(new, key)
        assert error.value.code == ErrorCode.VERSION_CONFLICT
    fx.grant(agent)
    other = fx.agent("other")
    page = service.list_agents(None, 1)
    second = service.list_agents(UUID(page["next_cursor"]), 1)
    assert {p["items"][0]["agent_id"] for p in [page, second]} == {str(agent), str(other)}
    assert second["next_cursor"] is None
    assert [i["agent_id"] for i in service.list_agents(None, 20, "private-name")["items"]] == [
        str(agent)
    ]
    rev = service.add_revision(agent, _revision(), "rev")
    assert service.add_revision(agent, _revision(), "rev") == rev
    with pytest.raises(DomainError):
        service.retire(agent, RetireAgent(expected_revision=1), "stale")
    command = RetireAgent(expected_revision=rev["row_version"])
    retired = service.retire(agent, command, "retire")
    assert retired["status"] == "retired" and service.retire(agent, command, "retire") == retired
    with pytest.raises(DomainError):
        service.add_revision(agent, _revision(expected=1), "after")
    assert service.get_revision(agent, UUID(rev["revision_id"]))["version"] == 1
    fx.remove(agent)
    with pytest.raises(DomainError):
        service.add_revision(agent, _revision(), "rev")
    fx.remove(fx.project)
    with pytest.raises(DomainError):
        service.create(data, "same-key")
    with fx.engine.begin() as conn:
        rows = (
            conn.execute(text("SELECT * FROM audit_event WHERE tenant_id=:t"), {"t": fx.tenant})
            .mappings()
            .all()
        )
        assert len(rows) >= 12 and "private-name" not in repr(rows) and "same-key" not in repr(rows)


@pytest.mark.security
def test_project_revocation_blocks_agent_objects_and_command_replay(fx):
    """只有项目和对象同意才允许读取、写入、解析或重放。

    只撤项目授权，故意保留智能体和发布清单的对象权限。
    """
    fx.dependencies()
    agent = fx.agent("project_private")
    release = fx.release(agent, _revision())
    service = fx.service
    current = service.resolve(agent, "fixture", release)
    revision = UUID(current["revision_id"])
    data = _revision("large", "extractor", 1)
    saved = service.add_revision(agent, data, "revision-replay")
    fx.remove(fx.project)
    assert service.list_agents(None, 20) == {"items": [], "next_cursor": None}
    for operation in (
        lambda: service.get_revision(agent, revision),
        lambda: service.list_releases(agent),
        lambda: service.validate(agent, revision),
        lambda: service.add_revision(agent, data, "revision-replay"),
        lambda: service.retire(agent, RetireAgent(expected_revision=saved["row_version"]), "stop"),
        lambda: service.resolve(agent, "fixture", release),
    ):
        with pytest.raises(DomainError) as error:
            operation()
        assert error.value.code == ErrorCode.ACL_DENIED
    fx.grant(fx.project, [Action.READ])
    assert service.get_revision(agent, revision)["version"] == 1
    with pytest.raises(DomainError) as error:
        service.resolve(agent, "fixture", release)
    assert error.value.code == ErrorCode.ACL_DENIED
    fx.remove(fx.project)
    fx.grant(fx.project, [Action.EXECUTE])
    with pytest.raises(DomainError) as hidden:
        service.resolve(agent, "fixture", release)
    assert hidden.value.code == ErrorCode.ACL_DENIED
    fx.remove(fx.project)
    fx.grant(fx.project)
    assert service.add_revision(agent, data, "revision-replay") == saved
    assert service.resolve(agent, "fixture", release) == current


def test_two_agents_independent_aliases_fixed_ids_and_live_revocation(fx):
    """两个不同策略、输入契约的智能体同时解析时不能串用清单或授权。

    变更别名后，旧标识仍指向原修订。撤销依赖、用途或调用权限时必须失败。
    """
    deps = fx.dependencies()
    a, b = fx.agent("agentA"), fx.agent("agentB")
    svc = fx.service
    old = fx.release(a, _revision())
    another = fx.release(b, _revision("large", "extractor"))
    with ThreadPoolExecutor(4) as pool:
        resolved = list(pool.map(lambda ref: svc.resolve(ref, "fixture", None), [a, b] * 3))
    for i, result in enumerate(resolved):
        assert result["release_id"] == str(another if i % 2 else old)
        expected = "large" if i % 2 else "small"
        assert result["definition"]["input_schema"]["required"] == [expected]
        assert result["definition"]["model_profile_ref"]["resource_key"] == expected
    current = fx.release(a, _revision("large", "extractor", 1))
    assert svc.resolve(a, "fixture", None)["release_id"] == str(current)
    assert svc.resolve(a, "fixture", old)["release_id"] == str(old)
    assert svc.resolve(b, "fixture", None)["release_id"] == str(another)
    assert len(svc.list_releases(a)["items"]) == 2
    for ref, purpose in [(another, "fixture"), (old, "wrong")]:
        with pytest.raises(DomainError):
            svc.resolve(a, purpose, ref)
    fx.remove(deps[1])
    with pytest.raises(DomainError):
        svc.resolve(a, "fixture", old)
    assert svc.resolve(a, "fixture", current)["release_id"] == str(current)
    fx.remove(a)
    fx.grant(a, [Action.READ])
    with pytest.raises(DomainError):
        svc.resolve(a, "fixture", current)
    fx.m04.revoke(another)
    with pytest.raises(DomainError):
        svc.resolve(b, "fixture", another)


def test_unpublished_wrong_digest_scope_and_stale_strategy(fx):
    """拒绝草稿、错误摘要、跨项目读取、代码策略下架和注销后的新调用。

    拒绝必须保留原始状态，不得为未授权路径添加用途绑定。
    """
    fx.dependencies()
    agent = fx.agent("registered")
    svc = fx.service
    rev = svc.add_revision(
        agent, _revision(strategy="registered_qa", kind="registered"), "revision"
    )
    rid = UUID(rev["revision_id"])
    with pytest.raises(DomainError):
        svc.resolve(agent, "fixture", None)
    disabled = AgentRegistry(fx.engine, fx.access, frozenset(), releases=fx.m04)
    with pytest.raises(DomainError) as error:
        disabled.validate(agent, rid)
    assert error.value.code == ErrorCode.NODE_DISABLED
    template = svc.validate(agent, rid)["manifest"]
    template["config"]["revision_digest"] = "0" * 64
    ref = fx.manifest(template, publish=False)
    body = BindRelease(manifest_id=ref, revision_id=rid, purpose="fixture")
    with pytest.raises(DomainError):
        svc.bind_release(agent, body, "draft")
    checked = fx.m04.validate(ref)
    fx.m04.approve(ref, expected_digest=checked.content_digest, expires_at=fx.expiry)
    fx.m04.publish(ref, expected_row_version=0)
    with pytest.raises(DomainError):
        svc.bind_release(agent, body, "wrong")
    assert svc.list_releases(agent)["items"] == []
    fx.project = uuid4()
    fx.grant(agent)
    access = fx.authenticate(fx.engine, fx.jti, uuid4())
    foreign = AgentRegistry(
        fx.engine, access, frozenset(), releases=GovernedReleases(fx.engine, access)
    )
    with pytest.raises(DomainError):
        foreign.get_revision(agent, rid)
    assert foreign.list_agents(None, 10)["items"] == []
    svc.retire(agent, RetireAgent(expected_revision=rev["row_version"]), "retire")
    with pytest.raises(DomainError) as error:
        svc.resolve(agent, "fixture", ref)
    assert error.value.code == ErrorCode.REVOKED


def test_concurrent_revision_cas_and_token_revocation(fx):
    """相同期望版本并发修订只能有一个成功。

    撤销凭据后，即使分页为空或重试成功命令也不能绕过授权。
    """
    svc = fx.service
    agent = fx.agent("concurrent")
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(svc.add_revision, agent, _revision(), str(i)) for i in range(2)]
    failed = [job.exception() for job in jobs if job.exception()]
    assert len(failed) == 1 and failed[0].code == ErrorCode.VERSION_CONFLICT
    with fx.engine.begin() as conn:
        conn.execute(
            text("INSERT INTO revocation_event(id,tenant_id,jti,reason) VALUES (:id,:t,:j,'test')"),
            {"id": uuid4(), "t": fx.tenant, "j": fx.jti},
        )
    with pytest.raises(DomainError) as error:
        svc.list_agents(None, 10)
    assert error.value.code == ErrorCode.REVOKED


def test_authenticated_http_roundtrip(fx):
    """通过真实 FastAPI 路由写入并回读 PostgreSQL，检查 HTTP 成功和失败分支。

    使用服务端注入的签名验证器，既不开放全局测试身份，也不连接外部服务。
    """
    settings = Settings(
        _env_file=None, environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]
    )
    app = create_app(settings, agent_access=fx.authenticate)
    with TestClient(app, headers={"Authorization": "Bearer " + fx.jti}) as client:
        data = {"agent_key": "test", "name": "test"}
        resp = client.post(BASE, json=data, headers={"Idempotency-Key": "new"})
        assert resp.status_code == 201, resp.text
        ref = UUID(resp.json()["agent_id"])
        url = f"{BASE}/{ref}"
        body = _revision().model_dump(mode="json")
        headers = {"Idempotency-Key": "add"}
        assert client.post(url + "/revisions", json=body, headers=headers).status_code == 403
        fx.grant(ref)
        response = client.post(url + "/revisions", json=body, headers=headers)
        assert response.status_code == 201, response.text
        rid = response.json()["revision_id"]
        path = url + "/revisions/" + rid
        assert client.get(path).json()["definition"] == body["definition"]
        assert client.get(BASE + "?query=test").json()["items"][0]["agent_id"] == str(ref)
        assert (
            client.post(
                url + "/revisions", json=body, headers={"Idempotency-Key": "stale"}
            ).status_code
            == 409
        )
        template = client.post(path + "/validate").json()["manifest"]
        fx.dependencies()
        manifest = fx.manifest(template)
        binding = dict(manifest_id=str(manifest), revision_id=rid, purpose="fixture")
        assert (
            client.post(
                url + "/releases", json=binding, headers={"Idempotency-Key": "bind"}
            ).status_code
            == 201
        )
        assert client.get(url + "/releases").json()["items"][0]["release_id"] == str(manifest)
        assert client.get(url + "/resolve?purpose=fixture").json()["release_id"] == str(manifest)
        assert (
            client.post(
                url + "/retire",
                json={"expected_revision": 2},
                headers={"Idempotency-Key": "retire"},
            ).status_code
            == 200
        )
        assert client.get(url + "/resolve?purpose=fixture").status_code == 403
        assert client.get(path).status_code == 200


def test_failed_audit_rolls_back_revision_and_receipt(fx):
    """审计失败不得留下修订、行版本变化或成功回执。

    仅在隔离连接创建临时表模拟 PG 写失败，恢复后原键应可重试。
    """
    ref = fx.agent("rollback")

    def _deny_audit(conn):
        """让本事务的允许记录触发数据库约束。

        连接回滚时临时表自动消失，不更改公共审计表。
        """
        conn.exec_driver_sql(
            "CREATE TEMP TABLE audit_event (LIKE public.audit_event INCLUDING ALL, "
            "CHECK (NOT allowed)) ON COMMIT DROP"
        )

    event.listen(fx.engine, "begin", _deny_audit, once=True)
    with pytest.raises(DomainError) as error:
        fx.service.add_revision(ref, _revision(), "retry")
    assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert fx.service.list_agents(None, 20)["items"][0]["row_version"] == 1
    assert fx.service.add_revision(ref, _revision("large"), "retry")["version"] == 1


def test_missing_rights_on_fixed_release_and_suspended_strategy(fx):
    """绑定后丢失清单执行权限或代码策略下架均立即阻止新调用。

    同时检查关停路径不依赖原清单的执行权，历史仍可读。
    """
    fx.dependencies()
    ref = fx.agent("code")
    release = fx.release(ref, _revision(strategy="registered_qa", kind="registered"))
    assert fx.service.resolve(ref, "fixture", release)["version"] == 1
    disabled = AgentRegistry(fx.engine, fx.access, frozenset(), releases=fx.m04)
    with pytest.raises(DomainError) as error:
        disabled.resolve(ref, "fixture", release)
    assert error.value.code == ErrorCode.NODE_DISABLED
    fx.remove(release)
    fx.grant(release, [Action.READ])
    with pytest.raises(DomainError) as error:
        fx.service.resolve(ref, "fixture", release)
    assert error.value.code == ErrorCode.ACL_DENIED
    fx.service.retire(ref, RetireAgent(expected_revision=2), "stop")
    assert fx.service.list_releases(ref)["items"][0]["release_id"] == str(release)
    fx.remove(release)
    assert fx.service.list_releases(ref)["items"] == []
