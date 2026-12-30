"""WP-018 R1 整改集成轨：真实 PG（隔离库 ds0042_wp018_r1）验证 R1-03/04/05/06。

覆盖：
- 迁移 0006 的 config_schema.tenant_id 与 release_manifest.schema_digest 列；
- config_schema 按租户隔离（跨租户不可见、同名异定义可各自注册）；
- PG 生产门面：ID-only 调用未绑定可信租户作用域 → ACL_DENIED；已绑定 T2
  的调用操作 T1 对象 → VERSION_CONFLICT，且状态/绑定/灰度/配置不变；
- PostgreSQL I/O（错误库名/连接失败）→ DEPENDENCY_UNAVAILABLE 可重试
  ReleaseError（含 correlation_id、保留 from exc）；
- 超长输入在边界以 MODEL_SCHEMA_INVALID 拒绝（不裸 DataError）；空 agent_key
  类型化；默认 SystemClock 下 now 不能覆盖服务端时间。
"""

import os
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
    PgReleaseService,
    ReleaseError,
    ReleaseManifest,
    ReleaseState,
    RolloutState,
)

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:5432/ds0042_wp018_r1",
)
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


def _svc(engine: sa.Engine, tenant: UUID, **kwargs) -> PgReleaseService:
    """构造绑定可信租户作用域与 FrozenClock 的 PgReleaseService。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return PgReleaseService(engine, clock=FrozenClock(NOW), tenant_id=tenant, **kwargs)


def _manifest(
    tenant: UUID,
    version: str = "1.0.0",
    key: str = KEY,
    schema_ref: str | None = None,
    config: dict | None = None,
    deps: tuple = (),
    **extra,
) -> ReleaseManifest:
    """构造 workflow 清单（带可选 schema_ref/config/deps/扩展字段）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ReleaseManifest(
        tenant_id=tenant,
        resource_kind=KIND,
        resource_key=key,
        version=version,
        config=config if config is not None else {"nodes": ["n01"]},
        schema_ref=schema_ref,
        dependencies=deps,
        **extra,
    )


def _publish(service: PgReleaseService, manifest: ReleaseManifest, approver: UUID):
    """保存→验证→审批→发布并返回 PUBLISHED 清单。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    saved = service.save(manifest)
    validated = service.validate(saved.manifest_id)
    approved = service.approve(validated.manifest_id, approver, None, NOW)
    service.publish(approved.manifest_id, now=NOW)
    return service.get(approved.manifest_id)


def test_r1_0006_has_tenant_scoped_schema_and_schema_digest_column() -> None:
    """R1-04：0006 的 config_schema 含 tenant_id，manifest 含 schema_digest。

    唯一索引为 (tenant_id, schema_id, version)；逐项断言独立执行。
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
        schema_cols = {
            row[0]
            for row in conn.execute(
                sa.text(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name = 'config_schema'"
                )
            )
        }
        manifest_cols = {
            row[0]
            for row in conn.execute(
                sa.text(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name = 'release_manifest'"
                )
            )
        }
        indexdef = conn.execute(
            sa.text(
                "SELECT indexdef FROM pg_indexes WHERE indexname ="
                " 'ux_config_schema_tenant_version'"
            )
        ).scalar_one_or_none()
    assert version == head
    assert {"tenant_id", "schema_id", "version"} <= schema_cols
    assert "schema_digest" in manifest_cols
    assert indexdef is not None and "tenant_id" in indexdef and "UNIQUE" in indexdef
    engine.dispose()


def test_r1_config_schema_tenant_isolated_on_real_pg() -> None:
    """R1-04：真实 PG 上跨租户 schema 不可见/不抢占；同名异定义各租户独立。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    engine = _engine()
    t1, t2 = uuid4(), uuid4()
    s1 = _svc(engine, t1)
    s2 = _svc(engine, t2)
    s1.register_config_schema(
        t1,
        ConfigSchema(
            schema_id="shared-pg",
            version="1",
            fields={"name": ConfigFieldSpec(type="string", required=True)},
        ),
    )
    rev2 = s2.save_config_revision(
        ConfigRevision(tenant_id=t2, config_key="k", revision=1, config={"name": "x"})
    )
    with pytest.raises(ReleaseError) as exc:
        s2.validate_config_revision(rev2.revision_id, "shared-pg", "1")
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    # t2 注册同名同版本、不同定义：允许（不撞 t1 的唯一键）。
    s2.register_config_schema(
        t2,
        ConfigSchema(
            schema_id="shared-pg",
            version="1",
            fields={"title": ConfigFieldSpec(type="string", required=True)},
        ),
    )
    rev2b = s2.save_config_revision(
        ConfigRevision(tenant_id=t2, config_key="k2", revision=1, config={"title": "ok"})
    )
    validated = s2.validate_config_revision(rev2b.revision_id, "shared-pg", "1")
    assert validated.schema_id == "shared-pg" and validated.schema_digest is not None
    # t1 自己的定义仍是 name，不受 t2 影响。
    rev1 = s1.save_config_revision(
        ConfigRevision(tenant_id=t1, config_key="k", revision=1, config={"title": "wrong"})
    )
    with pytest.raises(ReleaseError) as exc2:
        s1.validate_config_revision(rev1.revision_id, "shared-pg", "1")
    assert exc2.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    with engine.connect() as conn:
        rows = (
            conn.execute(
                sa.text(
                    "SELECT tenant_id FROM config_schema WHERE schema_id = 'shared-pg'"
                    " AND tenant_id IN (:a, :b)"
                ),
                {"a": t1, "b": t2},
            )
            .scalars()
            .all()
        )
    assert set(rows) == {t1, t2}
    engine.dispose()


def _setup_r1_scope_attack(engine: sa.Engine):
    """准备 T1 的 v1 活跃/v2 候选/v3 已审批/灰度进行中/配置已审批对象。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    t1, t2 = uuid4(), uuid4()
    approver = uuid4()
    s1 = _svc(engine, t1)
    # 配置 revision 1 已发布；revision 2 已审批未发布（供跨租户发布攻击）。
    schema = ConfigSchema(
        schema_id="cfg",
        version="1",
        fields={"name": ConfigFieldSpec(type="string", required=True)},
    )
    s1.register_config_schema(t1, schema)
    rev1 = s1.save_config_revision(
        ConfigRevision(tenant_id=t1, config_key="cfg", revision=1, config={"name": "a"})
    )
    v = s1.validate_config_revision(rev1.revision_id, "cfg", "1")
    a = s1.approve_config_revision(v.revision_id, approver, None, NOW)
    s1.publish_config_revision(a.revision_id, now=NOW)
    rev2 = s1.save_config_revision(
        ConfigRevision(tenant_id=t1, config_key="cfg", revision=2, config={"name": "b"})
    )
    v2r = s1.validate_config_revision(rev2.revision_id, "cfg", "1")
    approved_rev2 = s1.approve_config_revision(v2r.revision_id, approver, None, NOW)
    # 清单 v1 发布 + agent-a 绑定 + v2 发布 + v3 已审批 + 灰度 observing。
    v1 = _publish(s1, _manifest(t1, "1.0.0"), approver)
    s1.opt_in_agent(t1, "agent-a", KIND, KEY, v1.manifest_id, now=NOW)
    v2 = _publish(s1, _manifest(t1, "2.0.0"), approver)
    saved3 = s1.save(_manifest(t1, "3.0.0"))
    validated3 = s1.validate(saved3.manifest_id)
    approved3 = s1.approve(validated3.manifest_id, approver, None, NOW)
    rollout = s1.start_rollout(
        v2.manifest_id,
        "agent-a",
        traffic_percent=100,
        observation_seconds=60,
        baseline_ref="eval:v1",
        rollback_condition="regress>0",
        now=NOW,
    )
    return {
        "t1": t1,
        "t2": t2,
        "approver": approver,
        "s1": s1,
        "v1": v1,
        "v2": v2,
        "approved3": approved3,
        "rollout": rollout,
        "approved_rev2": approved_rev2,
    }


def test_r1_id_only_without_scope_denied_and_cross_tenant_ids_rejected() -> None:
    """R1-05：PG 门面 ID-only 未绑定作用域 ACL_DENIED；绑定 T2 访问 T1 对象拒绝不改状态。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    engine = _engine()
    ctx = _setup_r1_scope_attack(engine)
    t1, t2, s1 = ctx["t1"], ctx["t2"], ctx["s1"]
    v1, v2, approved3 = ctx["v1"], ctx["v2"], ctx["approved3"]
    rollout, approved_rev2 = ctx["rollout"], ctx["approved_rev2"]

    # 1) 未绑定 tenant 作用域的 PgReleaseService：所有 ID-only 入口直接 ACL_DENIED。
    unscoped = PgReleaseService(engine, clock=FrozenClock(NOW))
    unscoped_calls = [
        lambda: unscoped.get(v1.manifest_id),
        lambda: unscoped.validate(approved3.manifest_id),
        lambda: unscoped.approve(v1.manifest_id, uuid4(), None, NOW),
        lambda: unscoped.publish(approved3.manifest_id, now=NOW),
        lambda: unscoped.suspend(v1.manifest_id),
        lambda: unscoped.resume(v1.manifest_id),
        lambda: unscoped.revoke(v1.manifest_id),
        lambda: unscoped.start_rollout(
            v2.manifest_id,
            "agent-b",
            traffic_percent=10,
            observation_seconds=30,
            baseline_ref="eval",
            rollback_condition="r",
            now=NOW,
        ),
        lambda: unscoped.get_rollout(rollout.rollout_id),
        lambda: unscoped.complete_rollout(rollout.rollout_id, now=NOW + timedelta(seconds=61)),
        lambda: unscoped.cancel_rollout(rollout.rollout_id),
        lambda: unscoped.pause_rollout(rollout.rollout_id),
        lambda: unscoped.resume_rollout(rollout.rollout_id),
        lambda: unscoped.report_baseline_result(rollout.rollout_id, False, now=NOW),
        lambda: unscoped.get_config_revision(approved_rev2.revision_id),
        lambda: unscoped.validate_config_revision(approved_rev2.revision_id, "cfg", "1"),
        lambda: unscoped.approve_config_revision(approved_rev2.revision_id, uuid4(), None, NOW),
        lambda: unscoped.publish_config_revision(approved_rev2.revision_id, now=NOW),
        lambda: unscoped.suspend_config_revision(approved_rev2.revision_id),
        lambda: unscoped.resume_config_revision(approved_rev2.revision_id),
        lambda: unscoped.revoke_config_revision(approved_rev2.revision_id),
    ]
    for call in unscoped_calls:
        with pytest.raises(ReleaseError) as exc:
            call()
        assert exc.value.code == ErrorCode.ACL_DENIED
        assert exc.value.retryable is False

    # 2) 绑定 T2 作用的门面操作 T1 的 UUID：统一 VERSION_CONFLICT（不泄露存在性）。
    t2s = _svc(engine, t2)
    t2_calls = [
        lambda: t2s.get(v1.manifest_id),
        lambda: t2s.validate(approved3.manifest_id),
        lambda: t2s.publish(approved3.manifest_id, now=NOW),
        lambda: t2s.suspend(v1.manifest_id),
        lambda: t2s.revoke(v1.manifest_id),
        lambda: t2s.get_rollout(rollout.rollout_id),
        lambda: t2s.complete_rollout(rollout.rollout_id, now=NOW + timedelta(seconds=61)),
        lambda: t2s.cancel_rollout(rollout.rollout_id),
        lambda: t2s.get_config_revision(approved_rev2.revision_id),
        lambda: t2s.publish_config_revision(approved_rev2.revision_id, now=NOW),
        lambda: t2s.revoke_config_revision(approved_rev2.revision_id),
    ]
    for call in t2_calls:
        with pytest.raises(ReleaseError) as exc2:
            call()
        assert exc2.value.code == ErrorCode.VERSION_CONFLICT
    # 显式 tenant 方法在 T2-scoped 门面上传 T1 tenant → ACL_DENIED（作用域不匹配）。
    with pytest.raises(ReleaseError) as exc3:
        t2s.resolve_active(t1, KIND, KEY)
    assert exc3.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(ReleaseError) as exc4:
        t2s.opt_in_agent(t1, "agent-x", KIND, KEY, v1.manifest_id, now=NOW)
    assert exc4.value.code == ErrorCode.ACL_DENIED

    # 3) T1 状态完全未被跨租户攻击改动。
    check = s1.get(v1.manifest_id)
    assert check.state == ReleaseState.PUBLISHED
    active = s1.resolve_active(t1, KIND, KEY)
    # 共享默认活跃版本在 setup 中已由 v1→v2；跨租户攻击不得改变它。
    assert active.manifest_id == v2.manifest_id
    agent_view = s1.resolve_for_agent(t1, "agent-a", KIND, KEY, traffic_key="k", now=NOW)
    assert agent_view.manifest_id == v2.manifest_id  # 灰度 100% 命中候选
    assert s1.get_rollout(rollout.rollout_id).state == RolloutState.OBSERVING
    assert s1.get_config_revision(approved_rev2.revision_id).state == ReleaseState.APPROVED
    assert s1.get(approved3.manifest_id).state == ReleaseState.APPROVED
    engine.dispose()


def test_r1_db_io_failure_maps_to_retryable_release_error() -> None:
    """R1-03：错误库名/连接失败 → DEPENDENCY_UNAVAILABLE retryable=True + correlation_id。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    bad_url = PG_URL.rstrip("/") + "_r1_no_such_database"
    bad_engine = sa.create_engine(bad_url, pool_pre_ping=True)
    try:
        bad_tenant = uuid4()
        bad = PgReleaseService(bad_engine, tenant_id=bad_tenant, clock=FrozenClock(NOW))
        with pytest.raises(ReleaseError) as exc:
            bad.resolve_active(bad_tenant, KIND, KEY, correlation_id="cid-r1-io")
        err = exc.value
        assert err.code == ErrorCode.DEPENDENCY_UNAVAILABLE
        assert err.retryable is True
        assert err.correlation_id == "cid-r1-io"
        assert err.to_problem()["correlation_id"] == "cid-r1-io"
        assert isinstance(err.__cause__, sa.exc.OperationalError)
        # 写路径同样类型化（不自动重放，调用方需重读 row_version 后决策）。
        with pytest.raises(ReleaseError) as exc2:
            bad.save(_manifest(bad_tenant, "1.0.0"), correlation_id="cid-r1-io-w")
        assert exc2.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
        assert exc2.value.retryable is True
        assert exc2.value.correlation_id == "cid-r1-io-w"
    finally:
        bad_engine.dispose()


def test_r1_overlong_inputs_boundary_typed_errors_not_dataerror() -> None:
    """R1-03/R1-09：超长 resource_key/rollout 字段/空 agent_key 在边界转 MODEL_SCHEMA_INVALID。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    engine = _engine()
    tenant = uuid4()
    approver = uuid4()
    s = _svc(engine, tenant)
    bad_manifest = _manifest(tenant, "1.0.0", key="k" * 200)
    with pytest.raises(ReleaseError) as exc:
        s.save(bad_manifest, correlation_id="cid-r1-long")
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert exc.value.retryable is False
    assert exc.value.correlation_id == "cid-r1-long"
    v1 = _publish(s, _manifest(tenant, "1.0.0"), approver)
    s.opt_in_agent(tenant, "agent-a", KIND, KEY, v1.manifest_id, now=NOW)
    v2 = _publish(s, _manifest(tenant, "2.0.0"), approver)
    with pytest.raises(ReleaseError) as exc2:
        s.start_rollout(
            v2.manifest_id,
            "agent-a",
            traffic_percent=10,
            observation_seconds=30,
            baseline_ref="b" * 300,
            rollback_condition="r",
            now=NOW,
        )
    assert exc2.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    with pytest.raises(ReleaseError) as exc3:
        s.start_rollout(
            v2.manifest_id,
            "agent-a",
            traffic_percent=10,
            observation_seconds=30,
            baseline_ref="b",
            rollback_condition="r" * 600,
            now=NOW,
        )
    assert exc3.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    with pytest.raises(ReleaseError) as exc4:
        s.opt_in_agent(tenant, "", KIND, KEY, v1.manifest_id, now=NOW)
    assert exc4.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    # 确认没有产生任何灰度行 / 脏数据。
    with engine.connect() as conn:
        count = conn.execute(
            sa.text("SELECT count(*) FROM release_rollout WHERE tenant_id = :t"),
            {"t": tenant},
        ).scalar_one()
    assert count == 0
    engine.dispose()


def test_r1_pg_default_clock_rejects_now_override() -> None:
    """R1-06：PG 门面缺省 SystemClock 时 now 覆盖被拒；无 now 的真实时钟判过期。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    engine = _engine()
    tenant = uuid4()
    approver = uuid4()
    s = PgReleaseService(engine, tenant_id=tenant)  # 缺省 SystemClock
    saved = s.save(_manifest(tenant, "1.0.0"))
    validated = s.validate(saved.manifest_id)
    expired = s.approve(validated.manifest_id, approver, datetime.now(UTC) - timedelta(seconds=1))
    with pytest.raises(ReleaseError) as exc:
        s.publish(expired.manifest_id, now=NOW - timedelta(hours=1))
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert "now" in exc.value.message or "时钟" in exc.value.message
    with pytest.raises(ReleaseError) as exc2:
        s.publish(expired.manifest_id)
    assert exc2.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc2.value.message
    # 未产生 active_binding。
    assert s.get_active_binding(tenant, KIND, KEY) is None
    engine.dispose()
