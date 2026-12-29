"""WP-018 集成轨测试：真实 PostgreSQL（隔离库 ds0042_wp018）+ 真实 Redis。

覆盖 TC-018-INTEGRATION-1（独立轨证据，不以离线轨代替）：
- 验证 0007 单 head 继承 0006，真实 PG 上的 ConfigRevision/清单/绑定/灰度/运行固定；
- 跨 PgReleaseService 实例读取（持久化而非内存）；
- 并发发布 CAS：两个事务同携 expected_row_version=1，只有一个成功、另一个
  STALE_FENCE 拒绝，数据库最终 row_version=2 且绑定只指向胜者；
- 全传递依赖固定（pinned_closure 落库）、撤销深层依赖实时阻断；
- 灰度持久化流量分桶、观察期满 CAS 扩量、在途运行固定旧版本不漂移；
- 真实 Redis 撤销信号（派生通知）+ 无 Redis 的实例仍按 PG 实时 REVOKED。

环境变量：INDUSTRIAL_TEST_PG_URL 指向独占隔离库（默认本任务 ds0042_wp018，已
alembic upgrade head）；INDUSTRIAL_TEST_REDIS_URL 指向隔离 db（默认 db11）。
不清理/不触碰其他库或他人数据；每个用例使用全新 uuid4 租户。
"""

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.platform.releases import (
    ConfigFieldSpec,
    ConfigRevision,
    ConfigSchema,
    ManifestDependency,
    PgReleaseService,
    ReleaseError,
    ReleaseManifest,
    ReleaseState,
    RolloutState,
)
from industrial_ai.platform.releases.signals import RevocationSignalChannel

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:5432/ds0042_wp018",
)
REDIS_URL = os.environ.get("INDUSTRIAL_TEST_REDIS_URL", "redis://localhost:6379/11")
KIND = "workflow"
KEY = "wf"


def _engine() -> sa.Engine:
    """连接隔离 PG；不可达显式失败（BLOCKED，不静默 skip）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    engine = sa.create_engine(PG_URL, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:
        pytest.fail(f"BLOCKED：真实 PostgreSQL 不可达（{type(exc).__name__}: {exc}）")
    return engine


def _svc(engine: sa.Engine, tenant: UUID, **kwargs):
    """构造绑定租户作用域与 FrozenClock(NOW) 的 PgReleaseService。

    参数: engine/tenant 与可选 kwargs（如 redis_url）；返回租户作用域门面。
    """
    return PgReleaseService(engine, clock=FrozenClock(NOW), tenant_id=tenant, **kwargs)


def _redis_client():
    """连接隔离 Redis db 并 PING；不可达显式失败（BLOCKED）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    import redis as redis_lib

    client = redis_lib.Redis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
    try:
        client.ping()
    except Exception as exc:
        pytest.fail(f"BLOCKED：真实 Redis 不可达（{type(exc).__name__}: {exc}）")
    return client


def _manifest(
    tenant: UUID,
    version: str = "1.0.0",
    key: str = KEY,
    kind: str = KIND,
    deps: tuple[ManifestDependency, ...] = (),
    config: dict | None = None,
    **extra,
) -> ReleaseManifest:
    """构造集成测试发布清单（默认 workflow/wf）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ReleaseManifest(
        tenant_id=tenant,
        resource_kind=kind,
        resource_key=key,
        version=version,
        config=config if config is not None else {"nodes": ["n01"]},
        dependencies=deps,
        **extra,
    )


def _dep(key: str, version: str = "1.0.0", **extra) -> ManifestDependency:
    """构造 model 资源精确版本依赖。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ManifestDependency(
        resource_kind="model", resource_key=key, required_version=version, **extra
    )


def _approved(service: PgReleaseService, manifest: ReleaseManifest, approver: UUID):
    """保存→验证→审批（返回 APPROVED 清单）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    saved = service.save(manifest)
    validated = service.validate(saved.manifest_id)
    return service.approve(validated.manifest_id, approver, None, NOW)


def _publish(service: PgReleaseService, manifest: ReleaseManifest, approver: UUID):
    """保存→验证→审批→发布并返回 PUBLISHED 清单。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    approved = _approved(service, manifest, approver)
    service.publish(approved.manifest_id, now=NOW)
    return service.get(approved.manifest_id)


def test_wp018_schema_single_head_preserves_0006_tables() -> None:
    """INTEGRATION：当前单 head 继承 0006，六张新表与 manifest 增补列存在。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    engine = _engine()
    cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    scripts = ScriptDirectory.from_config(cfg)
    head = scripts.get_current_head()
    assert head is not None
    assert "0007" in {node.revision for node in scripts.iterate_revisions(head, "base")}
    assert scripts.get_revision("0007").down_revision == "0006"
    with engine.connect() as conn:
        version = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
        tables = {
            row[0]
            for row in conn.execute(
                sa.text("SELECT tablename FROM pg_tables WHERE schemaname='public'")
            )
        }
        columns = {
            row[0]
            for row in conn.execute(
                sa.text(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name='release_manifest'"
                )
            )
        }
    assert version == head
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
    engine.dispose()


def test_pg_release_lifecycle_closure_and_revoke_persist_across_instances() -> None:
    """INTEGRATION：真实 PG 全生命周期/传递闭包/撤销跨新实例生效并回查落库。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    engine = _engine()
    tenant = uuid4()
    approver = uuid4()
    service = _svc(engine, tenant)

    # --- ConfigRevision + schema 持久化 ---
    service.register_config_schema(
        tenant,
        ConfigSchema(
            schema_id="agent-config",
            version="1",
            fields={
                "name": ConfigFieldSpec(type="string", required=True),
                "steps": ConfigFieldSpec(type="integer", required=True, minimum=1, maximum=5),
                "mode": ConfigFieldSpec(type="string", enum=("safe", "fast")),
            },
            overridable_fields=("name", "steps"),
        ),
    )
    rev = service.save_config_revision(
        ConfigRevision(
            tenant_id=tenant,
            config_key="agent-default",
            revision=1,
            config={"name": "alpha", "steps": 2, "mode": "safe"},
        )
    )
    validated = service.validate_config_revision(rev.revision_id, "agent-config", "1")
    approved_rev = service.approve_config_revision(validated.revision_id, approver, None, NOW)
    service.publish_config_revision(approved_rev.revision_id, now=NOW)
    fresh = _svc(engine, tenant)
    active_rev = fresh.resolve_config(tenant, "agent-default")
    assert active_rev.revision_id == rev.revision_id
    assert active_rev.state == ReleaseState.PUBLISHED
    assert active_rev.schema_digest is not None

    # --- 三层依赖：provider ← embed ← workflow（schema 按租户注册并强制绑定）---
    service.register_config_schema(
        tenant,
        ConfigSchema(
            schema_id="provider-api",
            version="1",
            fields={"service": ConfigFieldSpec(type="string", required=True)},
        ),
    )
    service.register_config_schema(
        tenant,
        ConfigSchema(
            schema_id="embed-api",
            version="2",
            fields={"model": ConfigFieldSpec(type="string", required=True)},
        ),
    )
    provider = _publish(
        service,
        _manifest(
            tenant,
            version="1.0.0",
            key="provider",
            kind="model",
            config={"service": "provider"},
            schema_ref="provider-api@1",
            capabilities=("raw",),
        ),
        approver,
    )
    _publish(
        service,
        _manifest(
            tenant,
            version="1.0.0",
            key="embed",
            kind="model",
            config={"model": "embed"},
            schema_ref="embed-api@2",
            capabilities=("embed",),
            deps=(
                _dep("provider", required_capabilities=("raw",), required_schema="provider-api@1"),
            ),
        ),
        approver,
    )
    workflow = _publish(
        service,
        _manifest(
            tenant,
            version="1.0.0",
            key=KEY,
            config={"nodes": ["n01"]},
            required_capabilities=("embed",),
            deps=(_dep("embed", required_capabilities=("embed",), required_schema="embed-api@2"),),
        ),
        approver,
    )
    fresh = _svc(engine, tenant)
    active = fresh.resolve_active(tenant, KIND, KEY)
    assert active.manifest_id == workflow.manifest_id
    assert {(p.resource_kind, p.resource_key, p.version) for p in active.pinned_closure} == {
        ("model", "provider", "1.0.0"),
        ("model", "embed", "1.0.0"),
    }
    assert active.content_digest == active.compute_digest()
    assert active.closure_digest == workflow.closure_digest

    # 原始行回查：固定闭包/摘要/审批 digest 真落库。
    with engine.connect() as conn:
        row = (
            conn.execute(
                sa.text(
                    "SELECT state, content_digest, approved_digest, pinned_closure,"
                    " closure_digest FROM release_manifest WHERE id = :id"
                ),
                {"id": workflow.manifest_id},
            )
            .mappings()
            .one()
        )
        binding_row = (
            conn.execute(
                sa.text(
                    "SELECT manifest_id, manifest_digest, row_version FROM active_binding"
                    " WHERE tenant_id = :t AND resource_kind = :k AND resource_key = :rk"
                ),
                {"t": tenant, "k": KIND, "rk": KEY},
            )
            .mappings()
            .one()
        )
        rev_row = conn.execute(
            sa.text("SELECT state FROM config_revision WHERE id = :id"),
            {"id": rev.revision_id},
        ).one()
    assert row["state"] == "published"
    assert row["content_digest"] == workflow.content_digest == row["approved_digest"]
    pinned_db = row["pinned_closure"]
    assert isinstance(pinned_db, list) and len(pinned_db) == 2
    assert row["closure_digest"] == workflow.closure_digest
    assert binding_row["manifest_id"] == workflow.manifest_id
    assert binding_row["manifest_digest"] == workflow.content_digest
    assert binding_row["row_version"] == 1
    assert rev_row[0] == "published"

    # 撤销深层 provider：任一新实例/活跃解析立即 REVOKED（实时读 PG）。
    fresh.revoke(provider.manifest_id)
    latest = _svc(engine, tenant)
    with pytest.raises(ReleaseError) as exc:
        latest.resolve_active(tenant, KIND, KEY)
    assert exc.value.code == ErrorCode.REVOKED
    assert "撤销" in exc.value.message
    # 已撤销 deep 依赖使 embed/workflow 无法被新验证使用；撤销状态落库。
    with engine.connect() as conn:
        state = conn.execute(
            sa.text("SELECT state FROM release_manifest WHERE id = :id"),
            {"id": provider.manifest_id},
        ).scalar_one()
    assert state == "revoked"

    # 撤销配置 revision → 新实例解析 REVOKED。
    fresh.revoke_config_revision(rev.revision_id)
    with pytest.raises(ReleaseError) as exc2:
        _svc(engine, tenant).resolve_config(tenant, "agent-default")
    assert exc2.value.code == ErrorCode.REVOKED
    engine.dispose()


def test_pg_concurrent_publish_cas_only_one_wins() -> None:
    """INTEGRATION：真实并发 publish 同携 expected_row_version=1 仅一个成功。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    engine = _engine()
    tenant = uuid4()
    approver = uuid4()
    setup = _svc(engine, tenant)
    v1 = _publish(setup, _manifest(tenant, "1.0.0"), approver)
    v2 = _approved(setup, _manifest(tenant, "2.0.0"), approver)
    v3 = _approved(setup, _manifest(tenant, "3.0.0"), approver)
    assert v1.state == ReleaseState.PUBLISHED

    barrier = threading.Barrier(2)

    def attempt(manifest_id: UUID):
        local_engine = sa.create_engine(PG_URL, pool_pre_ping=True)
        try:
            local = _svc(local_engine, tenant)
            barrier.wait(timeout=10)
            local.publish(manifest_id, expected_row_version=1, now=NOW)
            return ("ok", str(manifest_id))
        except ReleaseError as exc:
            return ("err", exc.code.value)
        finally:
            local_engine.dispose()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(attempt, v2.manifest_id), pool.submit(attempt, v3.manifest_id)]
        outcomes = [future.result(timeout=30) for future in futures]
    kinds = sorted(outcome[0] for outcome in outcomes)
    assert kinds == ["err", "ok"]
    error_codes = [outcome[1] for outcome in outcomes if outcome[0] == "err"]
    assert error_codes == ["STALE_FENCE"]

    # 最终绑定只指向唯一胜者，row_version 仅自增一次（无覆盖）。
    fresh = _svc(engine, tenant)
    final = fresh.get_active_binding(tenant, KIND, KEY)
    assert final is not None
    winner_ids = {outcome[1] for outcome in outcomes if outcome[0] == "ok"}
    assert str(final.manifest_id) in winner_ids
    assert final.row_version == 2
    with engine.connect() as conn:
        row = (
            conn.execute(
                sa.text(
                    "SELECT manifest_id, row_version FROM active_binding"
                    " WHERE tenant_id = :t AND resource_kind = :k AND resource_key = :rk"
                ),
                {"t": tenant, "k": KIND, "rk": KEY},
            )
            .mappings()
            .one()
        )
    assert row["row_version"] == 2 and str(row["manifest_id"]) in winner_ids
    # 胜者 PUBLISHED；败者仍停留在 APPROVED（未因失败污染状态）。
    states = {fresh.get(v2.manifest_id).state.value, fresh.get(v3.manifest_id).state.value}
    assert states == {"published", "approved"}
    engine.dispose()


def test_pg_agent_binding_cas_conflict_and_rollout_completion_fence() -> None:
    """INTEGRATION：Agent 绑定/灰度完成 CAS 失效拒绝且数据库行不被覆盖。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    engine = _engine()
    tenant = uuid4()
    approver = uuid4()
    service = _svc(engine, tenant)
    v1 = _publish(service, _manifest(tenant, "1.0.0"), approver)
    v2 = _publish(service, _manifest(tenant, "2.0.0"), approver)
    v3 = _publish(service, _manifest(tenant, "3.0.0"), approver)
    binding = service.opt_in_agent(tenant, "agent-a", KIND, KEY, v1.manifest_id, now=NOW)
    assert binding.row_version == 1
    with pytest.raises(ReleaseError) as exc:
        service.opt_in_agent(
            tenant, "agent-a", KIND, KEY, v2.manifest_id, expected_row_version=99, now=NOW
        )
    assert exc.value.code == ErrorCode.STALE_FENCE
    current = _svc(engine, tenant).get_agent_binding(tenant, "agent-a", KIND, KEY)
    assert current is not None and current.manifest_id == v1.manifest_id
    assert current.row_version == 1

    rollout = service.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:v1",
        rollback_condition="regress>0",
        now=NOW,
    )
    with pytest.raises(ReleaseError) as exc2:
        service.complete_rollout(
            rollout.rollout_id, expected_row_version=999, now=NOW + timedelta(seconds=61)
        )
    assert exc2.value.code == ErrorCode.STALE_FENCE
    current = _svc(engine, tenant).get_agent_binding(tenant, "agent-a", KIND, KEY)
    assert current is not None and current.manifest_id == v1.manifest_id
    assert _svc(engine, tenant).get_rollout(rollout.rollout_id).state == RolloutState.OBSERVING
    done = service.complete_rollout(
        rollout.rollout_id,
        expected_row_version=rollout.row_version,
        now=NOW + timedelta(seconds=61),
    )
    assert done.manifest_id == v2.manifest_id and done.row_version == 2
    assert _svc(engine, tenant).get_rollout(rollout.rollout_id).state == RolloutState.COMPLETED
    _ = v3
    engine.dispose()


def test_pg_rollout_pin_autostop_and_redis_revocation_signal() -> None:
    """INTEGRATION：持久化灰度分桶/影响分析/固定旧版/基准停止 + Redis 撤销信号。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    engine = _engine()
    redis_client = _redis_client()
    tenant = uuid4()
    approver = uuid4()
    service = _svc(engine, tenant, redis_url=REDIS_URL)
    v1 = _publish(service, _manifest(tenant, "1.0.0"), approver)
    service.opt_in_agent(tenant, "agent-a", KIND, KEY, v1.manifest_id, now=NOW)
    service.opt_in_agent(tenant, "agent-b", KIND, KEY, v1.manifest_id, now=NOW)
    v2 = _publish(service, _manifest(tenant, "2.0.0"), approver)
    rollout = service.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=50,
        observation_seconds=60,
        baseline_ref="eval:golden-v1",
        rollback_condition="regression>0.01",
        now=NOW,
    )
    assert rollout.state == RolloutState.OBSERVING
    # 新实例读取持久化灰度并按确定性流量分桶：两版本都能出现。
    fresh = _svc(engine, tenant)
    versions = {}
    for index in range(60):
        traffic_key = f"req-{index}"
        versions[traffic_key] = fresh.resolve_for_agent(
            tenant, "agent-a", KIND, KEY, traffic_key=traffic_key, now=NOW
        ).version
    assert set(versions.values()) == {"1.0.0", "2.0.0"}
    assert (
        fresh.resolve_for_agent(tenant, "agent-a", KIND, KEY, traffic_key="req-0", now=NOW).version
        == versions["req-0"]
    )
    # 共享升级不影响未进入灰度的 agent-b。
    assert fresh.resolve_for_agent(tenant, "agent-b", KIND, KEY).version == "1.0.0"
    report = fresh.analyze_impact(tenant, v2.manifest_id)
    by_agent = {impact.agent_key: impact for impact in report.agents}
    assert by_agent["agent-a"].status == "rollout_in_progress"
    assert by_agent["agent-a"].rollout_id == rollout.rollout_id
    assert by_agent["agent-b"].status == "unchanged_requires_opt_in"

    # 固定两个运行：一个命中 v1（旧），一个命中 v2（候选）。
    key_old = next(k for k, v in versions.items() if v == "1.0.0")
    key_new = next(k for k, v in versions.items() if v == "2.0.0")
    run_old, run_new = uuid4(), uuid4()
    pinned_old = fresh.pin_for_run(
        tenant, run_old, "agent-a", KIND, KEY, traffic_key=key_old, now=NOW
    )
    pinned_new = fresh.pin_for_run(
        tenant, run_new, "agent-a", KIND, KEY, traffic_key=key_new, now=NOW
    )
    assert pinned_old.manifest_id == v1.manifest_id
    assert pinned_new.manifest_id == v2.manifest_id
    with engine.connect() as conn:
        pin_rows = (
            conn.execute(
                sa.text(
                    "SELECT run_id, manifest_id, manifest_digest FROM run_release_pin"
                    " WHERE tenant_id = :t"
                ),
                {"t": tenant},
            )
            .mappings()
            .all()
        )
    assert {str(row["run_id"]) for row in pin_rows} == {str(run_old), str(run_new)}

    # 观察期未满拒绝；期满完成扩量（CAS）后新实例读到 v2。
    with pytest.raises(ReleaseError) as exc:
        fresh.complete_rollout(rollout.rollout_id, now=NOW + timedelta(seconds=59))
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    binding = fresh.complete_rollout(
        rollout.rollout_id,
        expected_row_version=rollout.row_version,
        now=NOW + timedelta(seconds=61),
    )
    assert binding.manifest_id == v2.manifest_id
    assert _svc(engine, tenant).get_rollout(rollout.rollout_id).state == RolloutState.COMPLETED
    assert (
        _svc(engine, tenant)
        .resolve_for_agent(tenant, "agent-a", KIND, KEY, traffic_key="any")
        .manifest_id
        == v2.manifest_id
    )
    # 在途固定旧版本不随扩量漂移。
    assert (
        _svc(engine, tenant).resolve_for_run(tenant, run_old, KIND, KEY).manifest_id
        == v1.manifest_id
    )
    assert (
        _svc(engine, tenant).resolve_for_run(tenant, run_new, KIND, KEY).manifest_id
        == v2.manifest_id
    )

    # 基准回归失败 → AUTO_STOPPED（另一个 Agent 的独立灰度，不影响 agent-a）。
    rollout_b = _svc(engine, tenant).start_rollout(
        v2.manifest_id,
        "agent-b",
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:golden-v1",
        rollback_condition="regression>0.01",
        now=NOW,
    )
    stopped = _svc(engine, tenant).report_baseline_result(rollout_b.rollout_id, False)
    assert stopped.state == RolloutState.AUTO_STOPPED
    assert stopped.rollback_blocked_reason is None
    assert (
        _svc(engine, tenant)
        .resolve_for_agent(tenant, "agent-b", KIND, KEY, traffic_key="any")
        .manifest_id
        == v1.manifest_id
    )

    # Redis 撤销信号：revoke 已提交 PG 后按隔离 db 真实写入集合并发布。
    service.revoke(v1.manifest_id)
    assert service.last_signal_error is None
    channel = RevocationSignalChannel(redis_client)
    assert channel.is_announced(tenant, v1.manifest_id) is True
    # 未配置 Redis 的新实例同样实时拒绝固定旧版本（PG 为权威）。
    for instance in (_svc(engine, tenant), service):
        with pytest.raises(ReleaseError) as exc2:
            instance.resolve_for_run(tenant, run_old, KIND, KEY)
        assert exc2.value.code == ErrorCode.REVOKED
    assert (
        _svc(engine, tenant).resolve_for_run(tenant, run_new, KIND, KEY).manifest_id
        == v2.manifest_id
    )
    redis_client.close()
    engine.dispose()


def test_pg_revoked_version_reuse_and_rollback_never_resurrect() -> None:
    """INTEGRATION：撤销版本不可复用/回滚恢复（落库）；合法回滚可切到旧版本。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    engine = _engine()
    tenant = uuid4()
    approver = uuid4()
    service = _svc(engine, tenant)
    v1 = _publish(service, _manifest(tenant, "1.0.0"), approver)
    v2 = _publish(service, _manifest(tenant, "2.0.0"), approver)
    service.revoke(v2.manifest_id)
    with pytest.raises(ReleaseError) as exc:
        service.save(_manifest(tenant, "2.0.0"))
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc2:
        service.rollback(tenant, KIND, KEY, "2.0.0")
    assert exc2.value.code == ErrorCode.REVOKED
    # v1 仍合法：回滚只切绑定，不复活 v2；绑定 row_version CAS 自增。
    before = service.get_active_binding(tenant, KIND, KEY)
    assert before is not None and before.manifest_id == v2.manifest_id
    binding = service.rollback(
        tenant, KIND, KEY, "1.0.0", expected_row_version=before.row_version, now=NOW
    )
    assert binding.manifest_id == v1.manifest_id
    assert binding.row_version == before.row_version + 1
    assert _svc(engine, tenant).resolve_active(tenant, KIND, KEY).manifest_id == v1.manifest_id
    assert _svc(engine, tenant).get(v2.manifest_id).state == ReleaseState.REVOKED
    engine.dispose()
