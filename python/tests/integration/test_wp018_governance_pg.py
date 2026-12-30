"""WP-018 发布边界在 PostgreSQL 上的专项回归。

所有租户、审批、角色、签名材料均为本次生成的虚构夹具，绝不连接真实身份服务。
每个场景使用不同租户，既不清空共享表也不触碰未显式给定的数据库。
"""

import hmac
import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa

from industrial_ai.bootstrap.releases import create_governed_releases
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases import (
    ConfigFieldSpec,
    ConfigRevision,
    ConfigSchema,
    ManifestDependency,
    ReleaseManifest,
    ReleaseState,
)
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.security.contracts import Action
from industrial_ai.platform.security.identity import IdentityVerifier

pytestmark = pytest.mark.integration


class _Fixture:
    """用随机身份和数据库内显式 ACL 组织正反例。

    凭据本身在请求入口完成验签，权限必须经主库的实时授权检查。
    """

    def __init__(self, engine: sa.Engine) -> None:
        """新建不与其他测试共享的租户、操作人和凭据引用。

        生成的临时签名材料只保留在当前进程。
        """
        self.engine = engine
        self.tenant = uuid4()
        self.actor = uuid4()
        self.trace = uuid4()
        self.project = uuid4()
        self.jti = uuid4().hex
        self.key = uuid4().hex
        self.expiry = datetime.now(UTC) + timedelta(minutes=15)

    def client(
        self, *, role: str = "admin", bad_signature: bool = False, **extra: object
    ) -> GovernedReleases:
        """模拟已有 M01 契约的内部调用，允许构造带有效签名的非法声明。

        签名不匹配另有独立反例，确保无效主体无法获得授权上下文。
        """
        claims = {
            "iss": "fixture",
            "aud": "release",
            "tenant": str(self.tenant),
            "sub": str(self.actor),
            "exp": self.expiry.timestamp(),
            "roles": [role],
            "policy_revision": 1,
            "jti": self.jti,
            **extra,
        }
        signature = hmac.new(
            self.key.encode(), repr(sorted(claims.items())).encode(), "sha256"
        ).hexdigest()
        return create_governed_releases(
            self.engine,
            verifier=IdentityVerifier("fixture", "release", {"fixture": self.key}),
            claims=claims,
            signature="invalid" if bad_signature else signature,
            kid="fixture",
            tenant_id=self.tenant,
            project_id=self.project,
            trace_id=self.trace,
        )

    def grant(
        self,
        resource_id: UUID,
        *,
        version: str | None = None,
        actions: tuple[Action, ...] = tuple(Action),
    ) -> None:
        """在真实资源 ACL 表为测试主体写入指定范围的显式权限。

        不使用后端测试绕过开关，后续撤权必须对已装配服务生效。
        """
        with self.engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO resource_acl (id,tenant_id,project_id,resource_id,subject_id,"
                    "actions,required_object_version,policy_revision) "
                    "VALUES (:id,:tenant,:project,:resource,:subject,CAST(:actions AS json),"
                    ":version,1)"
                ),
                dict(
                    id=uuid4(),
                    tenant=self.tenant,
                    project=self.project,
                    resource=resource_id,
                    subject=self.actor,
                    actions=json.dumps(actions),
                    version=version,
                ),
            )

    def events(self) -> list[dict]:
        """仅查当前测试租户的审计事件。

        校验业务事务与拒绝审计的独立提交边界。
        """
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM audit_event WHERE tenant_id=:tenant"),
                {"tenant": self.tenant},
            ).mappings()
            return [dict(row) for row in rows]

    def draft(self, *, version: str = "1", key: str = "fixture", **kwargs) -> ReleaseManifest:
        """构造带版本权限和敏感内容标记的虚构清单。

        标记只用来断言审计脱敏，不代表企业业务资料。
        """
        manifest = ReleaseManifest(
            tenant_id=self.tenant,
            resource_kind="agent",
            resource_key=key,
            version=version,
            config={"label": "private-fixture-only"},
            **kwargs,
        )
        self.grant(manifest.manifest_id, version=version)
        return self.client().save(manifest)

    def publish(self, manifest: ReleaseManifest, expected: int = 0) -> None:
        """逐步验证、审批和发布指定的虚构版本。

        调用方只能提交审批摘要与有效期，签署者来自已验证身份。
        """
        client = self.client()
        ref = manifest.manifest_id
        result = client.validate(ref)
        client.approve(ref, expected_digest=result.content_digest, expires_at=self.expiry)
        client.publish(ref, expected_row_version=expected)


@pytest.fixture()
def fx() -> Iterator[_Fixture]:
    """只允许显式传入的回环 PostgreSQL 测试库。

    库未配置即失败，禁止以其他环境或离线存储代替。
    """
    url = sa.make_url(os.environ["INDUSTRIAL_TEST_PG_URL"])
    assert url.host in ("localhost", "127.0.0.1", "::1")
    engine = sa.create_engine(url, hide_parameters=True)
    try:
        yield _Fixture(engine)
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "extra",
    [
        {"bad_signature": True},
        {"jti": ""},
        {"roles": "admin"},
        {"exp": float("inf")},
        {"nbf": 4102444800},
        {"tenant": str(uuid4())},
    ],
)
def test_identity_rejection_is_audited_without_claims(fx: _Fixture, extra: dict) -> None:
    """TC-018-SECURITY-2 伪签名、跨租户或不完整凭据均需拒绝。

    审计使用未知主体标记，不信任未验签声明中的主体字段。
    """
    with pytest.raises(DomainError) as error:
        fx.client(**extra)
    assert error.value.code == ErrorCode.AUTH_INVALID
    (event,) = fx.events()
    assert not event["allowed"] and event["actor_id"] == UUID(int=0)
    assert fx.jti not in repr(event) and fx.key not in repr(event)


def test_manifest_lifecycle_role_digest_audit_and_cas(fx: _Fixture) -> None:
    """M04-FUNC 覆盖角色交集、摘要、审批期限、激活和旧 CAS。

    拒绝操作不得改写业务状态，所有审计均带已验证主体且没有原文。
    """
    draft = fx.draft()
    ref = draft.manifest_id
    client = fx.client()
    with pytest.raises(DomainError) as denied:
        fx.client(role="viewer").validate(ref)
    assert denied.value.code == ErrorCode.ACL_DENIED
    valid = client.validate(ref)
    for digest, expires in [
        ("mismatch", fx.expiry),
        (valid.content_digest, datetime.now(UTC) - timedelta(hours=1)),
    ]:
        with pytest.raises(DomainError) as approval:
            client.approve(ref, expected_digest=digest, expires_at=expires)
        assert approval.value.code == ErrorCode.APPROVAL_REQUIRED
    assert client.get(ref).state == ReleaseState.VALIDATED
    approved = fx.client(role="approver").approve(
        ref, expected_digest=valid.content_digest, expires_at=fx.expiry
    )
    assert approved.approved_by == fx.actor
    with pytest.raises(DomainError) as stale:
        client.publish(ref, expected_row_version=1)
    assert stale.value.code == ErrorCode.STALE_FENCE
    assert client.publish(ref, expected_row_version=0).manifest_id == ref
    assert client.resolve_published(ref).state == ReleaseState.PUBLISHED
    client.suspend(ref)
    with pytest.raises(DomainError):
        client.resolve_published(ref)
    client.resume(ref)
    client.revoke(ref)
    with pytest.raises(DomainError) as revoked:
        client.resolve_published(ref)
    assert revoked.value.code == ErrorCode.REVOKED
    events = fx.events()
    assert all(e["actor_id"] == fx.actor and e["trace_id"] == fx.trace for e in events)
    assert any(e["allowed"] and e["action"] == "release.publish" for e in events)
    assert any(not e["allowed"] and e["reason"] == "ACL_DENIED" for e in events)
    assert all(marker not in repr(events) for marker in (fx.key, fx.jti, "private-fixture-only"))


def test_acl_rechecked_on_pinned_dependency_and_revoked_token(fx: _Fixture) -> None:
    """TC-018-INTEGRATION-1 在途固定后逐个复查依赖的权限版本。

    复用同一个请求对象，验证更改 ACL 和撤销凭据会阻止下一次访问。
    """
    dep = fx.draft(key="dep")
    fx.publish(dep)
    root = fx.draft(
        dependencies=(
            ManifestDependency(resource_kind="agent", resource_key="dep", required_version="1"),
        )
    )
    fx.publish(root)
    client = fx.client()
    client.opt_in_agent("agent-a", root.manifest_id, expected_row_version=0)
    run = uuid4()
    client.pin_for_run(run, "agent-a", "agent", "fixture")
    assert client.resolve_for_run(run, "agent", "fixture").manifest_id == root.manifest_id
    with fx.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE resource_acl SET policy_revision=2 "
                "WHERE tenant_id=:tenant AND resource_id=:id"
            ),
            {"tenant": fx.tenant, "id": dep.manifest_id},
        )
    with pytest.raises(DomainError) as denied:
        client.resolve_for_run(run, "agent", "fixture")
    assert denied.value.code == ErrorCode.ACL_DENIED
    with fx.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO revocation_event(id,tenant_id,jti,reason) VALUES (:id,:t,:j,'fixture')"
            ),
            {"id": uuid4(), "t": fx.tenant, "j": fx.jti},
        )
    with pytest.raises(DomainError) as revoked:
        client.revoke(root.manifest_id)
    assert revoked.value.code == ErrorCode.REVOKED


def test_resolve_direct_dependency_requires_transitive_approval(fx: _Fixture) -> None:
    """TC-018-INTEGRATION-1：直接依赖集合不能过滤掉间接依赖的实时审批。

    测试引用同一租户下的三层独立清单，只有叶子审批过期。
    """
    leaf = fx.draft(key="leaf")
    fx.publish(leaf)
    middle = fx.draft(
        key="middle",
        dependencies=(
            ManifestDependency(resource_kind="agent", resource_key="leaf", required_version="1"),
        ),
    )
    fx.publish(middle)
    root = fx.draft(
        dependencies=(
            ManifestDependency(resource_kind="agent", resource_key="middle", required_version="1"),
        )
    )
    fx.publish(root)
    client = fx.client()
    with fx.engine.begin() as conn:
        items = client.resolve_dependencies(root.manifest_id, frozenset({"agent"}), conn=conn)
        assert [item.manifest_id for item in items] == [middle.manifest_id]
        conn.execute(
            sa.text("""
            UPDATE release_manifest SET approval_expires_at=clock_timestamp()
            WHERE tenant_id=:tenant AND id=:id
        """),
            dict(tenant=fx.tenant, id=leaf.manifest_id),
        )
    with pytest.raises(DomainError) as expired, fx.engine.begin() as conn:
        client.resolve_dependencies(root.manifest_id, frozenset({"agent"}), conn=conn)
    assert expired.value.code == ErrorCode.APPROVAL_REQUIRED


def test_failed_pg_audit_rolls_back_release(fx: _Fixture) -> None:
    """TC-018-NEG 用独立连接创建的临时约束触发真实数据库写入失败。

    仅当前测试连接看到临时审计表，断言发布状态与活跃指针均未提交。
    """
    manifest = fx.draft()
    client = fx.client()
    ref = manifest.manifest_id
    valid = client.validate(ref)
    client.approve(ref, expected_digest=valid.content_digest, expires_at=fx.expiry)

    # 仅在该池的下次事务里创建自动删除的临时表，避免改动公共表或其他测试。
    # 真正的 PG CHECK 失败会中止事务，不能被写入逻辑吞掉。
    def _fail_audit(conn: sa.Connection) -> None:
        conn.exec_driver_sql(
            "CREATE TEMP TABLE audit_event (LIKE public.audit_event INCLUDING ALL, "
            "CHECK (NOT allowed)) ON COMMIT DROP"
        )

    sa.event.listen(fx.engine, "begin", _fail_audit, once=True)
    with pytest.raises(DomainError):
        client.publish(ref, expected_row_version=0)
    assert client.get(ref).state == ReleaseState.APPROVED
    assert client.publish(ref, expected_row_version=0).row_version == 1


def test_config_schema_publication_and_scope(fx: _Fixture) -> None:
    """M04-EDGE 配置同样要求租户内授权，版本绑定不匹配时拒绝。

    同一个配置在授权后可以发布，凭据所属项目变化则无法读取。
    """
    client = fx.client()
    schema = ConfigSchema(
        schema_id="ui", version="1", fields={"label": ConfigFieldSpec(type="string")}
    )
    with pytest.raises(DomainError):
        client.register_config_schema(schema)
    fx.grant(fx.tenant)
    client.register_config_schema(schema)
    config = ConfigRevision(
        tenant_id=fx.tenant, config_key="profile", revision=1, config={"label": "x"}
    )
    ref = config.revision_id
    fx.grant(ref, version="1")
    client.save_config_revision(config)
    valid = client.validate_config_revision(ref, "ui", "1")
    client.approve_config_revision(ref, expected_digest=valid.content_digest, expires_at=fx.expiry)
    client.publish_config_revision(ref, expected_row_version=0)
    assert client.resolve_config("profile").revision_id == ref
    client.suspend_config_revision(ref)
    with pytest.raises(DomainError):
        client.resolve_config("profile")
    client.resume_config_revision(ref)
    assert client.rollback_config(ref, expected_row_version=1).row_version == 2
    fx.project = uuid4()
    with pytest.raises(DomainError) as denied:
        fx.client().resolve_config("profile")
    assert denied.value.code == ErrorCode.ACL_DENIED
    client.revoke_config_revision(ref)
    with pytest.raises(DomainError) as revoked:
        client.resolve_config("profile")
    assert revoked.value.code == ErrorCode.REVOKED


def test_rollout_and_rollback_require_admin_and_explicit_cas(fx: _Fixture) -> None:
    """M04-FUNC 管理员显式订阅、灰度、暂停、恢复、停止和回滚。

    验证灰度只作用于该智能体，错误的 CAS 和非管理者均不得切换版本。
    """
    first = fx.draft()
    fx.publish(first)
    second = fx.draft(version="2")
    fx.publish(second, expected=1)
    client = fx.client()
    client.opt_in_agent("A", first.manifest_id, expected_row_version=0)
    client.opt_in_agent("B", first.manifest_id, expected_row_version=0)
    rollout = client.start_rollout(
        second.manifest_id,
        "A",
        traffic_percent=100,
        observation_seconds=600,
        baseline_ref="fixture",
        rollback_condition="failed",
    )
    assert client.resolve_for_agent("A", "agent", "fixture").version == "2"
    assert client.resolve_for_agent("B", "agent", "fixture").version == "1"
    with pytest.raises(DomainError) as denied:
        fx.client(role="operator").pause_rollout(rollout.rollout_id, expected_row_version=1)
    assert denied.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(DomainError):
        client.complete_rollout(rollout.rollout_id, expected_row_version=1)
    with pytest.raises(DomainError) as stale:
        client.pause_rollout(rollout.rollout_id, expected_row_version=0)
    assert stale.value.code == ErrorCode.STALE_FENCE
    client.pause_rollout(rollout.rollout_id, expected_row_version=1)
    assert client.resolve_for_agent("A", "agent", "fixture").version == "1"
    client.resume_rollout(rollout.rollout_id, expected_row_version=2)
    client.report_baseline_result(rollout.rollout_id, passed=False, expected_row_version=3)
    assert client.resolve_for_agent("A", "agent", "fixture").version == "1"
    assert client.rollback(first.manifest_id, expected_row_version=2).row_version == 3
    assert client.resolve_active("agent", "fixture").version == "1"
    client.revoke(first.manifest_id)
    with pytest.raises(DomainError):
        client.rollback(first.manifest_id, expected_row_version=3)


def test_registry_reuses_connection_and_rollback_includes_read_audit(fx: _Fixture) -> None:
    """TC-018-INTEGRATION-1 注册表与版本解析共享同一个 PG 事务。

    回滚外层事务后，不得遗留提前提交的放行记录。
    """
    manifest = fx.draft()
    fx.publish(manifest)
    client = fx.client()
    before = len(fx.events())
    with fx.engine.connect() as conn:
        with pytest.raises(DomainError):
            client.resolve_published(manifest.manifest_id, conn=conn)
        with conn.begin() as tx:
            by_id = client.resolve_published(manifest.manifest_id, conn=conn)
            assert client.resolve_active("agent", "fixture", conn=conn) == by_id
            tx.rollback()
    assert len(fx.events()) == before


def test_missing_authorization_and_cross_scope_fail_closed(fx: _Fixture) -> None:
    """TC-018-SECURITY-2 不能使用空授权依赖、跨租户草稿或不匹配的资源版本。

    不存在与无权限必须以同一种错误返回，避免泄漏其他租户的元数据。
    """
    with pytest.raises(DomainError):
        GovernedReleases(fx.engine, None)
    draft = fx.draft()
    client = fx.client()
    fx.actor = uuid4()
    fx.grant(draft.manifest_id, version="2")
    wrong = fx.client()
    for ref in (draft.manifest_id, uuid4()):
        with pytest.raises(DomainError) as denied:
            wrong.get(ref)
        assert denied.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(DomainError) as scope:
        client.save(draft.model_copy(update={"tenant_id": uuid4()}))
    assert scope.value.code == ErrorCode.ACL_DENIED
    with fx.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO revocation_event(id,tenant_id,jti,reason) VALUES (:id,:t,:j,'fixture')"
            ),
            {"id": uuid4(), "t": fx.tenant, "j": fx.jti},
        )
    with pytest.raises(DomainError) as revoked:
        fx.client()
    assert revoked.value.code == ErrorCode.REVOKED
