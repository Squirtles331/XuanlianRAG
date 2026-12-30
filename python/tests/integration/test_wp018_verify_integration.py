"""DS-0058（R3 终验；源自 DS-0053/DS-0048/DS-0043）STEP-036 WP-018 独立验证（INTEGRATION 轨）。

独立编写，期望值取自冻结规格 M04-R01/R02、specs/contracts/05 与
execution/TEST_CASES.json。在显式指定的独占 PostgreSQL 和 Redis 上验证两连接并发 CAS、
missing refs、撤销复用、在途固定版本、权限活检；以本轨真实执行结果为准，
不以离线/合同轨代替。
"""

import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
import sqlalchemy as sa

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.platform.releases import (
    PgReleaseService,
    ReleaseError,
    ReleaseManifest,
    ReleaseState,
    closure_digest,
)
from industrial_ai.platform.releases.signals import RevocationSignalChannel

_UNIT_DIR = Path(__file__).resolve().parents[1] / "unit"
if str(_UNIT_DIR) not in sys.path:
    sys.path.insert(0, str(_UNIT_DIR))

from _wp018_verify_support import VERIFY_APPROVER as APPROVER  # noqa: E402
from _wp018_verify_support import VERIFY_NOW as NOW  # noqa: E402
from _wp018_verify_support import (  # noqa: E402
    make_config_revision,
    make_dependency,
    make_manifest,
    make_schema,
    make_tenant,
    publish_manifest,
)

pytestmark = pytest.mark.integration

# 独占隔离库/独立 Redis db；默认值与运行环境变量一致，避免误连他人数据。
PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:5432/ds0058_wp018",
)
REDIS_URL = os.environ.get("INDUSTRIAL_TEST_REDIS_URL", "redis://localhost:16412/0")


def _engine() -> sa.Engine:
    """连接独占隔离 PostgreSQL 库并探活；不可达显式失败（BLOCKED，不静默 skip）。

    返回:
        sa.Engine: 指向隔离库的 SQLAlchemy 引擎。
    """
    engine = sa.create_engine(PG_URL, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:
        engine.dispose()
        pytest.fail(f"BLOCKED: 真实 PostgreSQL 不可达（{type(exc).__name__}: {exc}）")
    return engine


def _redis_client():
    """连接隔离 Redis db 并 PING；不可达显式失败（BLOCKED，不静默 skip）。

    返回:
        redis.Redis: 指向当前测试实例的真实客户端。
    """
    import redis as redis_lib

    client = redis_lib.Redis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
    try:
        client.ping()
    except Exception as exc:
        pytest.fail(f"BLOCKED: 真实 Redis 不可达（{type(exc).__name__}: {exc}）")
    return client


def _published(
    service: PgReleaseService,
    tenant,
    *,
    kind: str = "workflow",
    key: str = "verify-int-main",
    version: str = "1.0.0",
    deps=(),
    **extra: object,
) -> ReleaseManifest:
    """在真实 PG 上发布一份夹具清单并返回 PUBLISHED 清单。

    参数:
        service: PgReleaseService 实例。
        tenant: 独立验证租户。
        kind/key/version: 资源种类、键与版本。
        deps: 直接依赖声明元组。
        extra: 追加到 ReleaseManifest 的扩展字段。
    返回:
        ReleaseManifest: 持久化后的权威清单。
    """
    manifest = make_manifest(tenant, kind=kind, key=key, version=version, deps=tuple(deps), **extra)
    published, _binding = publish_manifest(service, manifest)
    return published


def test_tc018_integration_1_real_pg_and_redis_environment_fingerprint() -> None:
    """TC-018-INTEGRATION-1：确认真实 PostgreSQL 独占库（0007 继承 0006）与独占 Redis。

    独立断言数据库方言/版本、当前库名、alembic 单 head、六张 WP-018 新表
    存在、Redis PING 成功且端点和库均与本次测试指定的隔离实例匹配。
    """
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    scripts = ScriptDirectory.from_config(cfg)
    head = scripts.get_current_head()
    assert head is not None
    assert "0007" in {node.revision for node in scripts.iterate_revisions(head, "base")}
    assert scripts.get_revision("0007").down_revision == "0006"
    engine = _engine()
    try:
        assert engine.dialect.name == "postgresql"
        with engine.connect() as conn:
            version_text = conn.execute(sa.text("SELECT version()")).scalar_one()
            assert "PostgreSQL" in version_text
            database_name = conn.execute(sa.text("SELECT current_database()")).scalar_one()
            expected = sa.engine.make_url(PG_URL)
            assert expected.host in {"127.0.0.1", "localhost", "::1"}
            assert database_name == expected.database
            assert database_name == "ds0058_wp018" or "test" in database_name
            alembic_version = conn.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            assert alembic_version == head
            tables = {
                row[0]
                for row in conn.execute(
                    sa.text("SELECT tablename FROM pg_tables WHERE schemaname='public'")
                )
            }
            assert {
                "release_manifest",
                "active_binding",
                "config_schema",
                "config_revision",
                "config_binding",
                "agent_binding",
                "release_rollout",
                "run_release_pin",
            } <= tables
            columns = {
                row[0]
                for row in conn.execute(
                    sa.text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name='release_manifest'"
                    )
                )
            }
            assert {
                "approved_by",
                "approved_at",
                "approval_expires_at",
                "schema_ref",
                "capabilities",
                "required_capabilities",
                "pinned_closure",
                "closure_digest",
            } <= columns
        client = _redis_client()
        try:
            assert client.ping() is True
            endpoint = urlsplit(REDIS_URL)
            assert endpoint.hostname in {"127.0.0.1", "localhost", "::1"}
            options = client.connection_pool.connection_kwargs
            assert options["host"] == endpoint.hostname and options["port"] == endpoint.port
            assert options["db"] == 0
        finally:
            client.close()
    finally:
        engine.dispose()


def test_tc018_integration_1_pg_config_revision_lifecycle_and_revoke_realtime() -> None:
    """TC-018-INTEGRATION-1：真实 PG 上配置 revision 全链跨实例持久化与撤销实时性。

    独立断言 config_revision/config_binding 原始行、新实例 resolve、
    撤销后新实例立即 REVOKED。
    """
    engine = _engine()
    tenant = make_tenant()
    try:
        schema = make_schema()
        service = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        service.register_config_schema(tenant, schema)
        saved = service.save_config_revision(make_config_revision(tenant))
        validated = service.validate_config_revision(
            saved.revision_id, schema.schema_id, schema.version
        )
        approved = service.approve_config_revision(
            validated.revision_id,
            APPROVER,
            NOW + timedelta(hours=1),
            NOW,
        )
        binding = service.publish_config_revision(
            approved.revision_id, expected_row_version=0, now=NOW
        )
        assert binding.row_version == 1
        assert binding.revision_digest == approved.content_digest

        fresh = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        active = fresh.resolve_config(tenant, "verify-config")
        assert active.revision_id == saved.revision_id
        assert active.state == ReleaseState.PUBLISHED
        assert active.schema_digest == schema.compute_digest()
        assert active.content_digest == active.compute_digest()
        with engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT state, content_digest, schema_digest FROM config_revision"
                        " WHERE id = :id"
                    ),
                    {"id": saved.revision_id},
                )
                .mappings()
                .one()
            )
            binding_row = (
                conn.execute(
                    sa.text(
                        "SELECT revision_id, row_version FROM config_binding"
                        " WHERE tenant_id = :t AND config_key = :k"
                    ),
                    {"t": tenant, "k": "verify-config"},
                )
                .mappings()
                .one()
            )
        assert row["state"] == "published"
        assert row["content_digest"] == approved.content_digest
        assert row["schema_digest"] == schema.compute_digest()
        assert binding_row["revision_id"] == saved.revision_id
        assert binding_row["row_version"] == 1

        fresh.revoke_config_revision(saved.revision_id)
        with pytest.raises(ReleaseError) as exc:
            PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW)).resolve_config(
                tenant, "verify-config"
            )
        assert exc.value.code == ErrorCode.REVOKED
        with engine.connect() as conn:
            state = conn.execute(
                sa.text("SELECT state FROM config_revision WHERE id = :id"),
                {"id": saved.revision_id},
            ).scalar_one()
        assert state == "revoked"
    finally:
        engine.dispose()


def test_tc018_integration_1_pg_concurrent_publish_cas_only_one_winner() -> None:
    """TC-018-INTEGRATION-1：真实两连接/两线程对同一 binding 发布，旧 fence 失败。

    两个独立引擎带同一 expected_row_version=1 并发发布 v2/v3：恰一个成功，
    另一个 STALE_FENCE；最终 active_binding 行 row_version=2 只指向胜者，
    败者仍 APPROVED，之后携旧 fence 再发布仍失败。
    """
    engine = _engine()
    tenant = make_tenant()
    key = "verify-int-cas"
    try:
        setup = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        v1 = _published(setup, tenant, key=key, version="1.0.0")
        first = setup.get_active_binding(tenant, "workflow", key)
        assert first is not None
        assert first.row_version == 1
        assert first.manifest_id == v1.manifest_id
        approved: list[ReleaseManifest] = []
        for version in ("2.0.0", "3.0.0"):
            saved = setup.save(make_manifest(tenant, key=key, version=version))
            validated = setup.validate(saved.manifest_id)
            approved.append(setup.approve(validated.manifest_id, APPROVER, None, NOW))

        barrier = threading.Barrier(2)

        def attempt(manifest_id) -> tuple[str, str, str | None]:
            """单线程使用独立引擎与连接，等待屏障后发布同一 binding。"""
            local_engine = sa.create_engine(PG_URL, pool_pre_ping=True)
            try:
                local = PgReleaseService(local_engine, tenant_id=tenant, clock=FrozenClock(NOW))
                barrier.wait(timeout=15)
                local.publish(manifest_id, expected_row_version=1, now=NOW)
                return ("ok", str(manifest_id), None)
            except ReleaseError as exc:
                return ("err", str(manifest_id), exc.code.value)
            except Exception as exc:
                return ("other", str(manifest_id), f"{type(exc).__name__}: {exc}")
            finally:
                local_engine.dispose()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(attempt, m.manifest_id) for m in approved]
            outcomes = [future.result(timeout=60) for future in futures]
        assert sorted(outcome[0] for outcome in outcomes) == ["err", "ok"], outcomes
        errors = [outcome for outcome in outcomes if outcome[0] == "err"]
        assert [item[2] for item in errors] == ["STALE_FENCE"]
        winner = next(outcome[1] for outcome in outcomes if outcome[0] == "ok")

        fresh = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        final = fresh.get_active_binding(tenant, "workflow", key)
        assert final is not None
        assert str(final.manifest_id) == winner
        assert final.row_version == 2
        states = {fresh.get(m.manifest_id).state.value for m in approved}
        assert states == {"published", "approved"}
        with engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT manifest_id, row_version FROM active_binding"
                        " WHERE tenant_id = :t AND resource_kind = 'workflow'"
                        " AND resource_key = :k"
                    ),
                    {"t": tenant, "k": key},
                )
                .mappings()
                .one()
            )
        assert str(row["manifest_id"]) == winner
        assert row["row_version"] == 2

        loser = next(m for m in approved if str(m.manifest_id) != winner)
        with pytest.raises(ReleaseError) as exc_late:
            fresh.publish(loser.manifest_id, expected_row_version=1, now=NOW)
        assert exc_late.value.code == ErrorCode.STALE_FENCE
        still = PgReleaseService(
            engine, tenant_id=tenant, clock=FrozenClock(NOW)
        ).get_active_binding(tenant, "workflow", key)
        assert still is not None
        assert str(still.manifest_id) == winner
        assert still.row_version == 2
    finally:
        engine.dispose()


def test_tc018_integration_1_pg_concurrent_config_and_agent_binding_cas() -> None:
    """TC-018-INTEGRATION-1：真实两线程并发切换 config_binding / agent_binding。

    同一 config_key 的两份已审批 revision 同携 expected=0 并发发布，仅一份
    成功（另一 STALE_FENCE）；同一 Agent 对两个版本并发 opt-in 亦仅一份
    成功，落库 row_version=1 只指向唯一胜者。
    """
    engine = _engine()
    try:
        # --- config_binding 并发 CAS ---
        tenant = make_tenant()
        schema = make_schema()
        setup = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        setup.register_config_schema(tenant, schema)
        revisions = []
        for revision in (1, 2):
            saved = setup.save_config_revision(make_config_revision(tenant, revision=revision))
            validated = setup.validate_config_revision(
                saved.revision_id, schema.schema_id, schema.version
            )
            revisions.append(
                setup.approve_config_revision(validated.revision_id, APPROVER, None, NOW)
            )
        barrier = threading.Barrier(2)

        def attempt_config(revision_id) -> tuple[str, str]:
            """单线程使用独立引擎并携 expected_row_version=0 并发发布配置。"""
            local_engine = sa.create_engine(PG_URL, pool_pre_ping=True)
            try:
                local = PgReleaseService(local_engine, tenant_id=tenant, clock=FrozenClock(NOW))
                barrier.wait(timeout=15)
                local.publish_config_revision(revision_id, expected_row_version=0, now=NOW)
                return ("ok", str(revision_id))
            except ReleaseError as exc:
                return (exc.code.value, str(revision_id))
            finally:
                local_engine.dispose()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(attempt_config, rev.revision_id) for rev in revisions]
            config_outcomes = [future.result(timeout=60) for future in futures]
        config_kinds = sorted(outcome[0] for outcome in config_outcomes)
        assert config_kinds == ["STALE_FENCE", "ok"], config_outcomes
        winner_revision = next(outcome[1] for outcome in config_outcomes if outcome[0] == "ok")
        assert PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW)).resolve_config(
            tenant, "verify-config"
        ).revision_id == (
            next(rev.revision_id for rev in revisions if str(rev.revision_id) == winner_revision)
        )
        with engine.connect() as conn:
            binding = (
                conn.execute(
                    sa.text(
                        "SELECT revision_id, row_version FROM config_binding"
                        " WHERE tenant_id = :t AND config_key = :k"
                    ),
                    {"t": tenant, "k": "verify-config"},
                )
                .mappings()
                .one()
            )
        assert str(binding["revision_id"]) == winner_revision
        assert binding["row_version"] == 1

        # --- agent_binding 并发 CAS ---
        other = make_tenant()
        agent = "verify-int-cas-agent"
        setup2 = PgReleaseService(engine, tenant_id=other, clock=FrozenClock(NOW))
        manifests = [
            _published(setup2, other, key="verify-int-agent-cas", version="1.0.0"),
            _published(setup2, other, key="verify-int-agent-cas", version="2.0.0"),
        ]
        barrier2 = threading.Barrier(2)

        def attempt_agent(manifest_id) -> tuple[str, str]:
            """单线程使用独立引擎并携 expected_row_version=0 并发 opt-in。"""
            local_engine = sa.create_engine(PG_URL, pool_pre_ping=True)
            try:
                local = PgReleaseService(local_engine, tenant_id=other, clock=FrozenClock(NOW))
                barrier2.wait(timeout=15)
                local.opt_in_agent(
                    other,
                    agent,
                    "workflow",
                    "verify-int-agent-cas",
                    manifest_id,
                    expected_row_version=0,
                    now=NOW,
                )
                return ("ok", str(manifest_id))
            except ReleaseError as exc:
                return (exc.code.value, str(manifest_id))
            finally:
                local_engine.dispose()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(attempt_agent, m.manifest_id) for m in manifests]
            agent_outcomes = [future.result(timeout=60) for future in futures]
        assert sorted(outcome[0] for outcome in agent_outcomes) == [
            "STALE_FENCE",
            "ok",
        ], agent_outcomes
        winner_agent = next(outcome[1] for outcome in agent_outcomes if outcome[0] == "ok")
        final_agent = PgReleaseService(
            engine, tenant_id=other, clock=FrozenClock(NOW)
        ).get_agent_binding(other, agent, "workflow", "verify-int-agent-cas")
        assert final_agent is not None
        assert str(final_agent.manifest_id) == winner_agent
        assert final_agent.row_version == 1
    finally:
        engine.dispose()


def test_tc018_integration_1_pg_missing_refs_refused_and_no_partial_write() -> None:
    """TC-018-INTEGRATION-1：真实 PG 上缺失引用/未注册 schema/循环依赖拒发且不落库。

    独立断言失败后数据库原始行仍为 DRAFT、row_version=1、无闭包/绑定；
    不产生任何部分写入。
    """
    engine = _engine()
    tenant = make_tenant()
    key = "verify-int-missing"
    try:
        service = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        saved = service.save(
            make_manifest(
                tenant,
                key=key,
                deps=(make_dependency("verify-int-absent", "4.4.4"),),
            )
        )
        with pytest.raises(ReleaseError) as exc:
            service.validate(saved.manifest_id, correlation_id="a16-int-missing")
        assert exc.value.code == ErrorCode.VERSION_CONFLICT
        assert "缺失" in exc.value.message
        assert "verify-int-absent" in exc.value.message
        assert exc.value.correlation_id == "a16-int-missing"

        fresh = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        after = fresh.get(saved.manifest_id)
        assert after.state == ReleaseState.DRAFT
        assert after.row_version == 1
        assert after.pinned_closure == ()
        assert after.content_digest == saved.content_digest
        assert fresh.get_active_binding(tenant, "workflow", key) is None
        with engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT state, row_version, pinned_closure, closure_digest"
                        " FROM release_manifest WHERE id = :id"
                    ),
                    {"id": saved.manifest_id},
                )
                .mappings()
                .one()
            )
        assert row["state"] == "draft"
        assert row["row_version"] == 1
        assert not row["pinned_closure"]
        assert row["closure_digest"] in (None, "")

        valid = fresh.save(make_manifest(tenant, key="verify-int-missing-schema"))
        with pytest.raises(ReleaseError) as exc_schema:
            fresh.validate(valid.manifest_id, schema=make_schema())
        assert exc_schema.value.code == ErrorCode.MODEL_SCHEMA_INVALID
        assert (
            PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
            .get(valid.manifest_id)
            .state
            == ReleaseState.DRAFT
        )

        first = fresh.save(
            make_manifest(
                tenant,
                kind="model",
                key="verify-int-cycle-a",
                deps=(make_dependency("verify-int-cycle-b"),),
            )
        )
        second = fresh.save(
            make_manifest(
                tenant,
                kind="model",
                key="verify-int-cycle-b",
                deps=(make_dependency("verify-int-cycle-a"),),
            )
        )
        with pytest.raises(ReleaseError) as exc_cycle:
            fresh.validate(first.manifest_id)
        assert exc_cycle.value.code == ErrorCode.VERSION_CONFLICT
        assert "循环" in exc_cycle.value.message
        assert (
            PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
            .get(first.manifest_id)
            .state
            == ReleaseState.DRAFT
        )
        assert (
            PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
            .get(second.manifest_id)
            .state
            == ReleaseState.DRAFT
        )
    finally:
        engine.dispose()


def test_tc018_integration_1_pg_revoked_version_not_reused_or_resurrected() -> None:
    """TC-018-INTEGRATION-1：真实 PG 上撤销版本不可复用/恢复/回滚/再订阅。

    独立断言 save/resume/rollback/rollback_agent/opt_in_agent/resolve_active
    全部拒绝且数据库 state=revoked；合法回滚到 v1 后 v2 仍 REVOKED。
    """
    engine = _engine()
    tenant = make_tenant()
    key = "verify-int-revoked"
    try:
        service = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        v1 = _published(service, tenant, key=key, version="1.0.0")
        v2 = _published(service, tenant, key=key, version="2.0.0")
        agent = "verify-int-revoked-agent"
        service.opt_in_agent(tenant, agent, "workflow", key, v1.manifest_id, now=NOW)
        service.revoke(v2.manifest_id)
        fresh = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        assert fresh.get(v2.manifest_id).state == ReleaseState.REVOKED
        with pytest.raises(ReleaseError) as exc_save:
            fresh.save(make_manifest(tenant, key=key, version="2.0.0"))
        assert exc_save.value.code == ErrorCode.VERSION_CONFLICT
        with pytest.raises(ReleaseError) as exc_rollback:
            fresh.rollback(tenant, "workflow", key, "2.0.0")
        assert exc_rollback.value.code == ErrorCode.REVOKED
        with pytest.raises(ReleaseError) as exc_resume:
            fresh.resume(v2.manifest_id)
        assert exc_resume.value.code == ErrorCode.REVOKED
        with pytest.raises(ReleaseError) as exc_optin:
            fresh.opt_in_agent(tenant, agent, "workflow", key, v2.manifest_id, now=NOW)
        assert exc_optin.value.code == ErrorCode.REVOKED
        with pytest.raises(ReleaseError) as exc_rollback_agent:
            fresh.rollback_agent(tenant, agent, "workflow", key, "2.0.0")
        assert exc_rollback_agent.value.code == ErrorCode.REVOKED
        with pytest.raises(ReleaseError) as exc_active:
            fresh.resolve_active(tenant, "workflow", key)
        assert exc_active.value.code == ErrorCode.REVOKED

        legal = fresh.rollback(tenant, "workflow", key, "1.0.0", now=NOW)
        assert legal.manifest_id == v1.manifest_id
        latest = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        assert latest.get(v2.manifest_id).state == ReleaseState.REVOKED
        assert latest.resolve_active(tenant, "workflow", key).manifest_id == v1.manifest_id
        with engine.connect() as conn:
            state = conn.execute(
                sa.text("SELECT state FROM release_manifest WHERE id = :id"),
                {"id": v2.manifest_id},
            ).scalar_one()
        assert state == "revoked"
    finally:
        engine.dispose()


def test_tc018_integration_1_pg_inflight_pin_fixed_across_upgrade_and_rollout() -> None:
    """TC-018-INTEGRATION-1：真实 PG 上在途固定不随共享升级/灰度扩量漂移。

    独立断言 run_release_pin 落库两条固定记录、跨新实例仍解析到首次版本，
    重复 pin 幂等；撤销 v1 后旧 run 立即 REVOKED，新 run（v2）不受影响。
    """
    engine = _engine()
    tenant = make_tenant()
    key = "verify-int-pin"
    try:
        service = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        v1 = _published(service, tenant, key=key, version="1.0.0")
        service.opt_in_agent(tenant, "agent-a", "workflow", key, v1.manifest_id, now=NOW)
        service.opt_in_agent(tenant, "agent-b", "workflow", key, v1.manifest_id, now=NOW)
        run_old = uuid4()
        assert (
            service.pin_for_run(tenant, run_old, "agent-a", "workflow", key, now=NOW).manifest_id
            == v1.manifest_id
        )
        v2 = _published(service, tenant, key=key, version="2.0.0")
        assert (
            service.resolve_for_run(tenant, run_old, "workflow", key).manifest_id == v1.manifest_id
        )
        rollout = service.start_rollout(
            v2.manifest_id,
            "agent-a",
            traffic_percent=100,
            observation_seconds=60,
            baseline_ref="eval:a16-int-v1",
            rollback_condition="regression>0.01",
            now=NOW,
        )
        run_new = uuid4()
        assert (
            service.pin_for_run(tenant, run_new, "agent-a", "workflow", key, now=NOW).manifest_id
            == v2.manifest_id
        )
        done = service.complete_rollout(
            rollout.rollout_id,
            expected_row_version=rollout.row_version,
            now=NOW + timedelta(seconds=61),
        )
        assert done.manifest_id == v2.manifest_id
        assert done.row_version == 2

        fresh = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        assert fresh.resolve_for_run(tenant, run_old, "workflow", key).manifest_id == v1.manifest_id
        assert fresh.resolve_for_run(tenant, run_new, "workflow", key).manifest_id == v2.manifest_id
        assert (
            fresh.resolve_for_agent(tenant, "agent-b", "workflow", key).manifest_id
            == v1.manifest_id
        )
        repinned = fresh.pin_for_run(
            tenant,
            run_old,
            "agent-a",
            "workflow",
            key,
            traffic_key="changed-after-completion",
            now=NOW + timedelta(hours=1),
        )
        assert repinned.manifest_id == v1.manifest_id
        with engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT run_id, manifest_id FROM run_release_pin WHERE tenant_id = :t"),
                    {"t": tenant},
                )
                .mappings()
                .all()
            )
        by_run = {str(row["run_id"]): str(row["manifest_id"]) for row in rows}
        assert by_run[str(run_old)] == str(v1.manifest_id)
        assert by_run[str(run_new)] == str(v2.manifest_id)

        fresh.revoke(v1.manifest_id)
        with pytest.raises(ReleaseError) as exc_old:
            PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW)).resolve_for_run(
                tenant, run_old, "workflow", key
            )
        assert exc_old.value.code == ErrorCode.REVOKED
        assert (
            PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
            .resolve_for_run(tenant, run_new, "workflow", key)
            .manifest_id
            == v2.manifest_id
        )
    finally:
        engine.dispose()


def test_tc018_integration_1_pg_permission_biopsy_denies_pinned_run_and_agent() -> None:
    """TC-018-INTEGRATION-1：真实 PG 上权限活检优先于固定版本（跨实例生效）。

    注入权限活检探针：允许时固定运行可解析；拒绝/一般异常时 resolve_for_run、
    resolve_for_agent、resolve_active 均 ACL_DENIED，数据库清单仍 PUBLISHED；
    恢复允许后再次可解析。
    """
    engine = _engine()
    tenant = make_tenant()
    key = "verify-int-probe"
    gate = {"allow": True, "boom": False, "calls": 0}

    def probe(tenant_id, resource_kind, resource_key, manifest) -> bool:
        """可切换的实时权限活检探针（统计调用次数并支持异常注入）。"""
        gate["calls"] += 1
        if gate["boom"]:
            raise RuntimeError("probe backend unavailable")
        return bool(gate["allow"])

    try:
        service = PgReleaseService(
            engine, authorization_probe=probe, tenant_id=tenant, clock=FrozenClock(NOW)
        )
        v1 = _published(service, tenant, key=key, version="1.0.0")
        agent = "verify-int-probe-agent"
        service.opt_in_agent(tenant, agent, "workflow", key, v1.manifest_id, now=NOW)
        run_id = uuid4()
        assert (
            service.pin_for_run(tenant, run_id, agent, "workflow", key, now=NOW).manifest_id
            == v1.manifest_id
        )
        assert (
            service.resolve_for_run(tenant, run_id, "workflow", key).manifest_id == v1.manifest_id
        )

        gate["allow"] = False
        denied = PgReleaseService(
            engine, authorization_probe=probe, tenant_id=tenant, clock=FrozenClock(NOW)
        )
        for call in (
            lambda: denied.resolve_for_run(tenant, run_id, "workflow", key),
            lambda: denied.resolve_for_agent(tenant, agent, "workflow", key),
            lambda: denied.resolve_active(tenant, "workflow", key),
        ):
            with pytest.raises(ReleaseError) as exc:
                call()
            assert exc.value.code == ErrorCode.ACL_DENIED
        assert (
            PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
            .get(v1.manifest_id)
            .state
            == ReleaseState.PUBLISHED
        )

        gate["boom"] = True
        with pytest.raises(ReleaseError) as exc_boom:
            denied.resolve_for_run(tenant, run_id, "workflow", key)
        assert exc_boom.value.code == ErrorCode.ACL_DENIED
        assert exc_boom.value.retryable is False

        gate["boom"] = False
        gate["allow"] = True
        allowed = PgReleaseService(
            engine, authorization_probe=probe, tenant_id=tenant, clock=FrozenClock(NOW)
        )
        assert (
            allowed.resolve_for_run(tenant, run_id, "workflow", key).manifest_id == v1.manifest_id
        )
        assert gate["calls"] >= 4
        with engine.connect() as conn:
            state = conn.execute(
                sa.text("SELECT state FROM release_manifest WHERE id = :id"),
                {"id": v1.manifest_id},
            ).scalar_one()
        assert state == "published"
    finally:
        engine.dispose()


def test_tc018_integration_1_pg_deep_closure_persisted_and_dependency_revoke_blocks() -> None:
    """TC-018-INTEGRATION-1：真实 PG 落库全传递闭包摘要；深层依赖撤销立即阻断。

    独立断言 pinned_closure JSON 含两层依赖及 digest，新实例解析可用；
    撤销最深层依赖后 resolve_active 与固定 run 均 REVOKED（父清单仍 PUBLISHED）。
    """
    engine = _engine()
    tenant = make_tenant()
    key = "verify-int-closure"
    try:
        service = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        leaf = _published(service, tenant, kind="model", key="verify-int-leaf", version="1.0.0")
        mid = _published(
            service,
            tenant,
            kind="model",
            key="verify-int-mid",
            version="1.0.0",
            deps=(make_dependency("verify-int-leaf"),),
        )
        top = _published(
            service,
            tenant,
            key=key,
            version="1.0.0",
            deps=(make_dependency("verify-int-mid"),),
        )
        fresh = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        active = fresh.resolve_active(tenant, "workflow", key)
        assert {(p.resource_kind, p.resource_key, p.version) for p in active.pinned_closure} == {
            ("model", "verify-int-leaf", "1.0.0"),
            ("model", "verify-int-mid", "1.0.0"),
        }
        digests = {p.resource_key: p.content_digest for p in active.pinned_closure}
        assert digests["verify-int-leaf"] == leaf.content_digest
        assert digests["verify-int-mid"] == mid.content_digest
        assert active.closure_digest == closure_digest(active.pinned_closure)
        agent = "verify-int-closure-agent"
        fresh.opt_in_agent(tenant, agent, "workflow", key, top.manifest_id, now=NOW)
        run_id = uuid4()
        fresh.pin_for_run(tenant, run_id, agent, "workflow", key, now=NOW)
        with engine.connect() as conn:
            raw = (
                conn.execute(
                    sa.text(
                        "SELECT pinned_closure, closure_digest FROM release_manifest WHERE id = :id"
                    ),
                    {"id": top.manifest_id},
                )
                .mappings()
                .one()
            )
        assert len(raw["pinned_closure"]) == 2
        assert raw["closure_digest"] == top.closure_digest

        fresh.revoke(leaf.manifest_id)
        latest = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        for call in (
            lambda: latest.resolve_active(tenant, "workflow", key),
            lambda: latest.resolve_for_run(tenant, run_id, "workflow", key),
        ):
            with pytest.raises(ReleaseError) as exc:
                call()
            assert exc.value.code == ErrorCode.REVOKED
        assert latest.get(top.manifest_id).state == ReleaseState.PUBLISHED
    finally:
        engine.dispose()


def test_tc018_integration_1_redis_revocation_signal_is_derived_pg_is_authority() -> None:
    """TC-018-INTEGRATION-1：真实 Redis 记录撤销派生信号；PG 始终是授权真源。

    独立断言撤销后 Redis 集合成员出现；删除该派生键后无 Redis 的新实例仍
    按 PG 实时 REVOKED（固定 run 与 active 解析）。
    """
    engine = _engine()
    redis_client = _redis_client()
    tenant = make_tenant()
    key = "verify-int-redis"
    try:
        service = PgReleaseService(
            engine, redis_url=REDIS_URL, tenant_id=tenant, clock=FrozenClock(NOW)
        )
        v1 = _published(service, tenant, key=key, version="1.0.0")
        agent = "verify-int-redis-agent"
        service.opt_in_agent(tenant, agent, "workflow", key, v1.manifest_id, now=NOW)
        run_id = uuid4()
        service.pin_for_run(tenant, run_id, agent, "workflow", key, now=NOW)
        service.revoke(v1.manifest_id)
        assert service.last_signal_error is None
        channel = RevocationSignalChannel(redis_client)
        assert channel.is_announced(tenant, v1.manifest_id) is True
        assert (
            bool(redis_client.sismember(channel.revoked_set_key(tenant), str(v1.manifest_id)))
            is True
        )

        # 派生信号被删除也不影响 PG 权威：无 Redis 实例仍按实时行状态拒绝。
        redis_client.delete(channel.revoked_set_key(tenant))
        assert channel.is_announced(tenant, v1.manifest_id) is False
        no_redis = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        with pytest.raises(ReleaseError) as exc_run:
            no_redis.resolve_for_run(tenant, run_id, "workflow", key)
        assert exc_run.value.code == ErrorCode.REVOKED
        with pytest.raises(ReleaseError) as exc_active:
            no_redis.resolve_active(tenant, "workflow", key)
        assert exc_active.value.code == ErrorCode.REVOKED
        with engine.connect() as conn:
            state = conn.execute(
                sa.text("SELECT state FROM release_manifest WHERE id = :id"),
                {"id": v1.manifest_id},
            ).scalar_one()
        assert state == "revoked"
    finally:
        redis_client.close()
        engine.dispose()


def test_tc018_integration_1_pg_expired_approval_refused_without_binding() -> None:
    """TC-018-INTEGRATION-1：真实 PG 上过期审批拒绝发布且不写活跃绑定。

    独立断言 APPROVAL_REQUIRED、数据库清单仍 APPROVED、active_binding 不存在。
    """
    engine = _engine()
    tenant = make_tenant()
    key = "verify-int-expired"
    try:
        service = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        saved = service.save(make_manifest(tenant, key=key))
        validated = service.validate(saved.manifest_id)
        approved = service.approve(validated.manifest_id, APPROVER, NOW - timedelta(seconds=1), NOW)
        with pytest.raises(ReleaseError) as exc:
            service.publish(approved.manifest_id, now=NOW)
        assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
        assert "过期" in exc.value.message
        fresh = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        assert fresh.get(approved.manifest_id).state == ReleaseState.APPROVED
        assert fresh.get_active_binding(tenant, "workflow", key) is None
        with engine.connect() as conn:
            state = conn.execute(
                sa.text("SELECT state FROM release_manifest WHERE id = :id"),
                {"id": approved.manifest_id},
            ).scalar_one()
            count = conn.execute(
                sa.text(
                    "SELECT count(*) FROM active_binding"
                    " WHERE tenant_id = :t AND resource_kind = 'workflow'"
                    " AND resource_key = :k"
                ),
                {"t": tenant, "k": key},
            ).scalar_one()
        assert state == "approved"
        assert count == 0
    finally:
        engine.dispose()
