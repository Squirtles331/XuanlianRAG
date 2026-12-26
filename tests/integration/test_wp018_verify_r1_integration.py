"""DS-0058 STEP-036 WP-018 R3 终验（沿用 R1/R2 断言）（INTEGRATION 补充断言）。

A16 独立编写，在真实 PostgreSQL（独占 ds0058_wp018，0006 head）上复验
R1-03 PG I/O/DataError 类型化、R1-02 schema_digest 落库绑定、R1-04
config_schema 租户隔离（含列/索引）、R1-05 ID-only 租户作用域、R1-06
PG 默认时钟拒绝 now 覆盖、R1-09 PG 空 agent_key 类型化错误。
"""

import os
import sys
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.platform.releases import (
    ConfigFieldSpec,
    ConfigSchema,
    PgReleaseService,
    ReleaseError,
    ReleaseState,
    RolloutState,
)

_UNIT_DIR = Path(__file__).resolve().parents[1] / "unit"
if str(_UNIT_DIR) not in sys.path:
    sys.path.insert(0, str(_UNIT_DIR))

from _wp018_verify_support import (  # noqa: E402
    VERIFY_APPROVER,
    VERIFY_NOW,
    make_config_revision,
    make_manifest,
    make_schema,
    make_tenant,
    publish_manifest,
)

pytestmark = pytest.mark.integration

PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:5432/ds0058_wp018",
)
NOW = VERIFY_NOW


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


def _published(
    service: PgReleaseService, tenant, *, key="a16-r1-int-main", version="1.0.0", **extra
):
    """在真实 PG 上发布一份夹具清单并返回 PUBLISHED 清单。

    参数:
        service: PgReleaseService 实例。
        tenant: 独立验证租户。
        key/version: 资源键与版本。
        extra: 追加到 ReleaseManifest 的扩展字段。
    返回:
        ReleaseManifest: 持久化后的权威清单。
    """
    manifest = make_manifest(tenant, key=key, version=version, **extra)
    published, _binding = publish_manifest(service, manifest)
    return published


class _DataErrorEngine:
    """测试替身引擎：在事务边界注入 SQLAlchemy DataError 验证映射分支。"""

    def begin(self):
        """在事务边界抛出真实 SQLAlchemy DataError 实例。

        供 PgReleaseService 的异常映射分支验证使用（只读复验，不改实现）。
        """
        raise sa.exc.DataError("SELECT 1", {}, Exception("value too long for column"))


def test_tc018_integration_1_r1_pg_operational_error_maps_to_retryable_typed() -> None:
    """TC-018-INTEGRATION-1：真实 PG 连接失败的 OperationalError 映射为可重试 ReleaseError。

    不存在数据库名 → 连接失败；读/写入口均 DEPENDENCY_UNAVAILABLE、retryable=True、
    correlation_id 透传、__cause__ 保留原始 OperationalError。
    """
    tenant = make_tenant()
    absent = f"a16_ds0058_absent_{uuid4().hex[:10]}"
    bad_engine = sa.create_engine(
        f"postgresql+psycopg://postgres@localhost:5432/{absent}", pool_pre_ping=True
    )
    try:
        service = PgReleaseService(bad_engine, tenant_id=tenant, clock=FrozenClock(NOW))
        with pytest.raises(ReleaseError) as exc_read:
            service.get_active_binding(tenant, "workflow", "a16-r1-io")
        read_error = exc_read.value
        assert read_error.code == ErrorCode.DEPENDENCY_UNAVAILABLE
        assert read_error.retryable is True
        assert read_error.correlation_id
        assert isinstance(read_error.__cause__, sa.exc.OperationalError)

        with pytest.raises(ReleaseError) as exc_write:
            service.save(
                make_manifest(tenant, key="a16-r1-io"),
                correlation_id="a16-r1-io-w",
            )
        write_error = exc_write.value
        assert write_error.code == ErrorCode.DEPENDENCY_UNAVAILABLE
        assert write_error.retryable is True
        assert write_error.correlation_id == "a16-r1-io-w"
        assert isinstance(write_error.__cause__, sa.exc.OperationalError)
        assert isinstance(write_error, ReleaseError)
    finally:
        bad_engine.dispose()


def test_tc018_integration_1_r1_pg_data_error_maps_to_typed_release_error() -> None:
    """TC-018-INTEGRATION-1：DataError 在事务边界映射为 ReleaseError（非裸 DBAPI 异常）。

    在引擎边界注入 SQLAlchemy DataError；断言 MODEL_SCHEMA_INVALID、
    retryable=False、correlation_id 透传与 __cause__ 保留原始 DataError。
    """
    tenant = make_tenant()
    service = PgReleaseService(_DataErrorEngine(), tenant_id=tenant, clock=FrozenClock(NOW))
    with pytest.raises(ReleaseError) as exc:
        service.get_active_binding(tenant, "workflow", "a16-r1-data")
    error = exc.value
    assert error.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert error.retryable is False
    assert error.correlation_id
    assert isinstance(error.__cause__, sa.exc.DataError)


def test_tc018_integration_1_r1_pg_config_schema_tenant_isolated_and_columns() -> None:
    """TC-018-INTEGRATION-1：真实 PG 的 config_schema 按租户隔离（列/唯一索引/行）。

    断言 config_schema.tenant_id NOT NULL、唯一索引含 tenant_id；同名同版本
    可在两租户各自注册不同定义；A 的 schema 对 B 不可见，B 注册后仅按 B 定义校验。
    """
    engine = _engine()
    try:
        with engine.connect() as conn:
            columns = {
                row[0]: row[1]
                for row in conn.execute(
                    sa.text(
                        "SELECT column_name, is_nullable FROM information_schema.columns"
                        " WHERE table_name='config_schema'"
                    )
                )
            }
            assert "tenant_id" in columns
            assert columns["tenant_id"] == "NO"
            indexdef = conn.execute(
                sa.text(
                    "SELECT indexdef FROM pg_indexes WHERE tablename='config_schema'"
                    " AND indexname='ux_config_schema_tenant_version'"
                )
            ).scalar_one()
            assert "tenant_id" in indexdef and "schema_id" in indexdef
            manifest_columns = {
                row[0]
                for row in conn.execute(
                    sa.text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name='release_manifest'"
                    )
                )
            }
            assert "schema_digest" in manifest_columns

        tenant_a = make_tenant()
        tenant_b = make_tenant()
        service_a = PgReleaseService(engine, tenant_id=tenant_a, clock=FrozenClock(NOW))
        service_b = PgReleaseService(engine, tenant_id=tenant_b, clock=FrozenClock(NOW))
        schema_a = ConfigSchema(
            schema_id="a16-r1-pg-iso",
            version="1",
            fields={"only_a": ConfigFieldSpec(type="string", required=True)},
            overridable_fields=("only_a",),
        )
        schema_b = ConfigSchema(
            schema_id="a16-r1-pg-iso",
            version="1",
            fields={"only_b": ConfigFieldSpec(type="integer", required=True)},
            overridable_fields=("only_b",),
        )
        service_a.register_config_schema(tenant_a, schema_a)
        rev_b = service_b.save_config_revision(
            make_config_revision(
                tenant_b,
                config_key="a16-r1-pg-iso",
                revision=1,
                config={"only_b": 7},
            )
        )
        with pytest.raises(ReleaseError) as exc_invisible:
            service_b.validate_config_revision(rev_b.revision_id, "a16-r1-pg-iso", "1")
        assert exc_invisible.value.code == ErrorCode.MODEL_SCHEMA_INVALID

        service_b.register_config_schema(tenant_b, schema_b)
        validated_b = service_b.validate_config_revision(rev_b.revision_id, "a16-r1-pg-iso", "1")
        assert validated_b.schema_digest == schema_b.compute_digest()

        rev_a = service_a.save_config_revision(
            make_config_revision(
                tenant_a,
                config_key="a16-r1-pg-iso",
                revision=1,
                config={"only_a": "alpha"},
            )
        )
        validated_a = service_a.validate_config_revision(rev_a.revision_id, "a16-r1-pg-iso", "1")
        assert validated_a.schema_digest == schema_a.compute_digest()

        with engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT tenant_id, digest FROM config_schema"
                        " WHERE schema_id='a16-r1-pg-iso' AND version='1'"
                        " AND tenant_id IN (:ta, :tb)"
                    ),
                    {"ta": tenant_a, "tb": tenant_b},
                )
                .mappings()
                .all()
            )
        assert {str(row["tenant_id"]) for row in rows} == {
            str(tenant_a),
            str(tenant_b),
        }
        assert len({row["digest"] for row in rows}) == 2

        assert service_b.validate_local_overrides(
            tenant_b, "a16-r1-pg-iso", "1", {"only_b": 9}
        ) == {"only_b": 9}
        third = make_tenant()
        service_c = PgReleaseService(engine, tenant_id=third, clock=FrozenClock(NOW))
        with pytest.raises(ReleaseError) as exc_third:
            service_c.validate_local_overrides(third, "a16-r1-pg-iso", "1", {"only_b": 9})
        assert exc_third.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    finally:
        engine.dispose()


def test_tc018_integration_1_r1_pg_id_only_requires_tenant_scope() -> None:
    """TC-018-INTEGRATION-1：PG 门面 ID-only 必须绑定可信 tenant；跨租户按不存在拒绝。

    未绑定作用域：get/validate/publish/suspend/revoke/get_rollout/complete/
    cancel/get_config_revision 全部 ACL_DENIED（不查库、不泄露存在性）。
    绑定他租户：ID-only 访问本租户对象 → VERSION_CONFLICT；显式 tenant 不符
    → ACL_DENIED；所有者状态（清单/灰度/绑定）保持不变。
    """
    engine = _engine()
    try:
        owner = make_tenant()
        other = make_tenant()
        service = PgReleaseService(engine, tenant_id=owner, clock=FrozenClock(NOW))
        key = "a16-r1-scope"
        v1 = _published(service, owner, key=key, version="1.0.0")
        agent = "a16-r1-scope-agent"
        service.opt_in_agent(owner, agent, "workflow", key, v1.manifest_id, now=NOW)
        v2 = _published(service, owner, key=key, version="2.0.0")
        rollout = service.start_rollout(
            v2.manifest_id,
            agent,
            traffic_percent=100,
            observation_seconds=60,
            baseline_ref="eval:a16-r1",
            rollback_condition="regression>0.01",
            now=NOW,
        )
        schema = service.register_config_schema(owner, make_schema())
        revision = service.save_config_revision(
            make_config_revision(owner, config_key="a16-r1-scope-cfg")
        )
        _ = schema

        unbound = PgReleaseService(engine)
        for call in (
            lambda: unbound.get(v1.manifest_id),
            lambda: unbound.validate(v1.manifest_id),
            lambda: unbound.publish(v1.manifest_id),
            lambda: unbound.suspend(v1.manifest_id),
            lambda: unbound.revoke(v1.manifest_id),
            lambda: unbound.get_rollout(rollout.rollout_id),
            lambda: unbound.complete_rollout(rollout.rollout_id),
            lambda: unbound.cancel_rollout(rollout.rollout_id),
            lambda: unbound.get_config_revision(revision.revision_id),
        ):
            with pytest.raises(ReleaseError) as exc:
                call()
            assert exc.value.code == ErrorCode.ACL_DENIED

        foreign = PgReleaseService(engine, tenant_id=other, clock=FrozenClock(NOW))
        for call in (
            lambda: foreign.get(v1.manifest_id),
            lambda: foreign.validate(v1.manifest_id),
            lambda: foreign.publish(v1.manifest_id),
            lambda: foreign.suspend(v1.manifest_id),
            lambda: foreign.revoke(v1.manifest_id),
            lambda: foreign.get_rollout(rollout.rollout_id),
            lambda: foreign.complete_rollout(rollout.rollout_id),
            lambda: foreign.cancel_rollout(rollout.rollout_id),
            lambda: foreign.get_config_revision(revision.revision_id),
            lambda: foreign.publish_config_revision(revision.revision_id),
        ):
            with pytest.raises(ReleaseError) as exc_foreign:
                call()
            assert exc_foreign.value.code == ErrorCode.VERSION_CONFLICT
        with pytest.raises(ReleaseError) as exc_explicit:
            foreign.resolve_active(owner, "workflow", key)
        assert exc_explicit.value.code == ErrorCode.ACL_DENIED
        with pytest.raises(ReleaseError) as exc_explicit_binding:
            foreign.get_active_binding(owner, "workflow", key)
        assert exc_explicit_binding.value.code == ErrorCode.ACL_DENIED

        fresh = PgReleaseService(engine, tenant_id=owner, clock=FrozenClock(NOW))
        assert fresh.get(v1.manifest_id).state == ReleaseState.PUBLISHED
        assert fresh.get_rollout(rollout.rollout_id).state == RolloutState.OBSERVING
        assert fresh.resolve_active(owner, "workflow", key).manifest_id == v2.manifest_id
        assert fresh.get_agent_binding(owner, agent, "workflow", key).manifest_id == v1.manifest_id
    finally:
        engine.dispose()


def test_tc018_integration_1_r1_pg_schema_digest_bound_persisted_and_tamper_refused() -> None:
    """TC-018-INTEGRATION-1：schema_digest 真实落库并绑定；未注册 schema_ref 拒发。

    无 schema 入参也按 schema_ref 强制校验并写 schema_digest 列；新实例解析
    通过；未注册 schema_ref 拒发为 DRAFT；篡改库中 schema_digest 后解析拒绝。
    """
    engine = _engine()
    tenant = make_tenant()
    try:
        service = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        schema = ConfigSchema(
            schema_id="a16-r1-pg-schema",
            version="1",
            fields={"step_count": ConfigFieldSpec(type="integer", required=True)},
        )
        service.register_config_schema(tenant, schema)
        unregistered = service.save(
            make_manifest(
                tenant,
                key="a16-r1-pg-unregistered",
                config={"step_count": 1},
                schema_ref="a16-r1-pg-absent@1",
            )
        )
        with pytest.raises(ReleaseError) as exc_unregistered:
            service.validate(unregistered.manifest_id)
        assert exc_unregistered.value.code == ErrorCode.MODEL_SCHEMA_INVALID
        fresh_after_failure = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        assert fresh_after_failure.get(unregistered.manifest_id).state == ReleaseState.DRAFT

        saved = service.save(
            make_manifest(
                tenant,
                key="a16-r1-pg-schema",
                config={"step_count": 2},
                schema_ref="a16-r1-pg-schema@1",
            )
        )
        validated = service.validate(saved.manifest_id)
        assert validated.schema_digest == schema.compute_digest()
        approved = service.approve(validated.manifest_id, VERIFY_APPROVER, None, NOW)
        service.publish(approved.manifest_id, now=NOW)
        with engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT schema_digest, state FROM release_manifest WHERE id = :id"),
                    {"id": validated.manifest_id},
                )
                .mappings()
                .one()
            )
        assert row["schema_digest"] == schema.compute_digest()
        assert row["state"] == "published"

        fresh = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        assert (
            fresh.resolve_active(tenant, "workflow", "a16-r1-pg-schema").schema_digest
            == schema.compute_digest()
        )
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE release_manifest SET schema_digest = :bad WHERE id = :id"),
                {"bad": "0" * 64, "id": validated.manifest_id},
            )
        with pytest.raises(ReleaseError) as exc_tamper:
            fresh.resolve_active(tenant, "workflow", "a16-r1-pg-schema")
        assert exc_tamper.value.code == ErrorCode.VERSION_CONFLICT
    finally:
        engine.dispose()


def test_tc018_integration_1_r1_pg_default_clock_rejects_now_override() -> None:
    """TC-018-INTEGRATION-1：PG 门面默认 SystemClock 拒绝外部 now，正常无 now 路径可用。

    传入 VERIFY_NOW → MODEL_SCHEMA_INVALID 且审批/发布状态不变；不传 now 的
    真实时钟路径可完成审批与发布。
    """
    engine = _engine()
    tenant = make_tenant()
    try:
        service = PgReleaseService(engine, tenant_id=tenant)
        saved = service.save(make_manifest(tenant, key="a16-r1-pg-clock"))
        validated = service.validate(saved.manifest_id)
        with pytest.raises(ReleaseError) as exc_approve:
            service.approve(
                validated.manifest_id,
                VERIFY_APPROVER,
                None,
                now=NOW,
                correlation_id="a16-r1-pg-now-approve",
            )
        assert exc_approve.value.code == ErrorCode.MODEL_SCHEMA_INVALID
        assert exc_approve.value.correlation_id == "a16-r1-pg-now-approve"
        assert service.get(validated.manifest_id).state == ReleaseState.VALIDATED

        approved = service.approve(validated.manifest_id, VERIFY_APPROVER)
        assert approved.state == ReleaseState.APPROVED
        with pytest.raises(ReleaseError) as exc_publish:
            service.publish(approved.manifest_id, now=NOW)
        assert exc_publish.value.code == ErrorCode.MODEL_SCHEMA_INVALID
        assert service.get(approved.manifest_id).state == ReleaseState.APPROVED
        assert service.get_active_binding(tenant, "workflow", "a16-r1-pg-clock") is None
        binding = service.publish(approved.manifest_id)
        assert binding.manifest_id == approved.manifest_id
    finally:
        engine.dispose()


def test_tc018_integration_1_r1_pg_opt_in_agent_empty_key_is_typed_error() -> None:
    """TC-018-INTEGRATION-1：真实 PG 上 opt_in_agent 空/空白 agent_key 返回 ReleaseError。

    断言 MODEL_SCHEMA_INVALID、retryable=False、correlation_id 透传且不写
    agent_binding 行（不是裸 pydantic ValidationError）。
    """
    engine = _engine()
    tenant = make_tenant()
    try:
        service = PgReleaseService(engine, tenant_id=tenant, clock=FrozenClock(NOW))
        key = "a16-r1-pg-agentkey"
        v1 = _published(service, tenant, key=key, version="1.0.0")
        for bad in ("", "   "):
            with pytest.raises(ReleaseError) as exc:
                service.opt_in_agent(
                    tenant,
                    bad,
                    "workflow",
                    key,
                    v1.manifest_id,
                    now=NOW,
                    correlation_id="a16-r1-pg-agentkey",
                )
            assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
            assert exc.value.retryable is False
            assert exc.value.correlation_id == "a16-r1-pg-agentkey"
        with engine.connect() as conn:
            count = conn.execute(
                sa.text(
                    "SELECT count(*) FROM agent_binding WHERE tenant_id = :t AND resource_key = :k"
                ),
                {"t": tenant, "k": key},
            ).scalar_one()
        assert count == 0
    finally:
        engine.dispose()
