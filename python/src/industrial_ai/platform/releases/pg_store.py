"""M04 发布域 PostgreSQL 持久化服务（WP-018 集成轨真源）。

设计：
- ``PgReleaseService`` 每个公开操作在一个数据库事务内完成：把本租户的发布
  相关权威行装载进内存 ``ReleaseService``（同一套规则），调用其方法，再把
  变化写回；任何异常整体回滚，不产生半切换状态。
- 装载使用 ``SELECT ... FOR UPDATE`` 锁定本租户相关行；写回统一使用
  ``WHERE row_version = <装载时版本>`` 条件更新，并发事务中后写者 rowcount=0
  时抛出 ``STALE_FENCE``，绝不覆盖先写者（数据库级 CAS）。
- 新增表（迁移 0006）：config_schema/config_revision/config_binding/
  agent_binding/release_rollout/run_release_pin；既有 release_manifest 增补
  审批/schema/能力/闭包的可空列，兼容 0003 原始插入路径。
- ``revoke`` 提交后 best-effort 广播 Redis 撤销信号（派生通知）；解析仍每次
  读取 PG 权威状态，Redis 不可用不影响安全停用实时生效。
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy import Connection, Engine
from sqlalchemy import exc as sa_exc
from sqlalchemy.exc import IntegrityError

from industrial_ai.contracts.clock import Clock
from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.platform.releases.contracts import (
    ActiveBinding,
    AgentBinding,
    AgentImpact,
    AuthorizationProbe,
    ConfigBinding,
    ConfigRevision,
    ConfigSchema,
    ImpactReport,
    ManifestDependency,
    PinnedDependency,
    ReleaseManifest,
    ReleaseRollout,
    ReleaseState,
    RolloutState,
    RunReleasePin,
)
from industrial_ai.platform.releases.errors import ReleaseError
from industrial_ai.platform.releases.service import ReleaseService
from industrial_ai.platform.releases.signals import RevocationSignalChannel


def _jtext(value: Any) -> str:
    """将结构化值编码为 JSON 文本（绑定到 PG json 列时显式 CAST）。"""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _jvalue(value: Any, default: Any) -> Any:
    """把 PG json 列值还原为 Python 结构；NULL/不可解析时返回默认值。"""
    if value is None:
        return default
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return value


# ----------------------------------------------------------------------
# 行 → 合同对象
# ----------------------------------------------------------------------
def _manifest_from_row(row: Any) -> ReleaseManifest:
    """把 release_manifest 行还原为 ReleaseManifest（NULL 列按缺省语义）。"""
    dependencies = tuple(
        ManifestDependency.model_validate(item) for item in _jvalue(row["dependencies"], [])
    )
    pinned = tuple(
        PinnedDependency.model_validate(item) for item in _jvalue(row["pinned_closure"], [])
    )
    return ReleaseManifest(
        manifest_id=row["id"],
        tenant_id=row["tenant_id"],
        resource_kind=row["resource_kind"],
        resource_key=row["resource_key"],
        version=row["version"],
        config=_jvalue(row["config"], {}),
        dependencies=dependencies,
        state=ReleaseState(str(row["state"])),
        content_digest=row["content_digest"],
        approved_by=row["approved_by"],
        approved_digest=row["approved_digest"],
        approved_at=row["approved_at"],
        approval_expires_at=row["approval_expires_at"],
        row_version=row["row_version"],
        schema_ref=row["schema_ref"],
        schema_digest=row["schema_digest"],
        capabilities=tuple(_jvalue(row["capabilities"], [])),
        required_capabilities=tuple(_jvalue(row["required_capabilities"], [])),
        pinned_closure=pinned,
        closure_digest=row["closure_digest"] or "",
    )


def _manifest_params(manifest: ReleaseManifest) -> dict[str, Any]:
    """把 ReleaseManifest 编码为 INSERT/UPDATE 参数（JSON 列以文本传递）。"""
    return {
        "id": manifest.manifest_id,
        "tenant_id": manifest.tenant_id,
        "resource_kind": manifest.resource_kind,
        "resource_key": manifest.resource_key,
        "version": manifest.version,
        "content_digest": manifest.content_digest,
        "state": manifest.state.value,
        "config": _jtext(manifest.config),
        "dependencies": _jtext([d.model_dump(mode="json") for d in manifest.dependencies]),
        "approved_digest": manifest.approved_digest,
        "approved_by": manifest.approved_by,
        "approved_at": manifest.approved_at,
        "approval_expires_at": manifest.approval_expires_at,
        "schema_ref": manifest.schema_ref,
        "schema_digest": manifest.schema_digest,
        "capabilities": _jtext(list(manifest.capabilities)),
        "required_capabilities": _jtext(list(manifest.required_capabilities)),
        "pinned_closure": _jtext([p.model_dump(mode="json") for p in manifest.pinned_closure]),
        "closure_digest": manifest.closure_digest,
        "row_version": manifest.row_version,
    }


def _config_revision_from_row(row: Any) -> ConfigRevision:
    """把 config_revision 行还原为 ConfigRevision。"""
    return ConfigRevision(
        revision_id=row["id"],
        tenant_id=row["tenant_id"],
        config_key=row["config_key"],
        revision=row["revision"],
        config=_jvalue(row["config"], {}),
        state=ReleaseState(str(row["state"])),
        content_digest=row["content_digest"],
        schema_id=row["schema_id"],
        schema_version=row["schema_version"],
        schema_digest=row["schema_digest"],
        approved_by=row["approved_by"],
        approved_digest=row["approved_digest"],
        approved_at=row["approved_at"],
        approval_expires_at=row["approval_expires_at"],
        row_version=row["row_version"],
    )


def _config_revision_params(revision: ConfigRevision) -> dict[str, Any]:
    """把 ConfigRevision 编码为 INSERT/UPDATE 参数。"""
    return {
        "id": revision.revision_id,
        "tenant_id": revision.tenant_id,
        "config_key": revision.config_key,
        "revision": revision.revision,
        "state": revision.state.value,
        "config": _jtext(revision.config),
        "content_digest": revision.content_digest,
        "schema_id": revision.schema_id,
        "schema_version": revision.schema_version,
        "schema_digest": revision.schema_digest,
        "approved_by": revision.approved_by,
        "approved_digest": revision.approved_digest,
        "approved_at": revision.approved_at,
        "approval_expires_at": revision.approval_expires_at,
        "row_version": revision.row_version,
    }


@dataclass
class _Snapshot:
    """一次事务装载时各集合的原值快照（用于差异写回）。"""

    schemas: dict[tuple[UUID, str, str], ConfigSchema]
    manifests: dict[UUID, ReleaseManifest]
    config_revisions: dict[UUID, ConfigRevision]
    config_bindings: dict[tuple[UUID, str], ConfigBinding]
    bindings: dict[tuple[UUID, str, str], ActiveBinding]
    agent_bindings: dict[tuple[UUID, str, str, str], AgentBinding]
    rollouts: dict[UUID, ReleaseRollout]
    run_pins: dict[tuple[UUID, UUID, str, str], RunReleasePin]


def _take_snapshot(svc: ReleaseService) -> _Snapshot:
    """复制内存服务的各集合（模型不可变，浅拷贝字典足以做差异比较）。"""
    return _Snapshot(
        schemas=dict(svc._schemas),
        manifests=dict(svc._manifests),
        config_revisions=dict(svc._config_revisions),
        config_bindings=dict(svc._config_bindings),
        bindings=dict(svc._bindings),
        agent_bindings=dict(svc._agent_bindings),
        rollouts=dict(svc._rollouts),
        run_pins=dict(svc._run_pins),
    )


def _load_state(conn: Connection, svc: ReleaseService, tenant_id: UUID | None) -> None:
    """把指定租户的 schema 与发布权威行装载进内存服务并加行锁。

    所有 schema 查询带 ``tenant_id`` 过滤：租户间命名空间完全隔离，不能
    读取或抢占他租户注册的 schema。
    """
    if tenant_id is None:
        return
    stmt = sa.text("SELECT definition FROM config_schema WHERE tenant_id = :t")
    for row in conn.execute(stmt, {"t": tenant_id}).mappings():
        schema = ConfigSchema.model_validate(_jvalue(row["definition"], {}))
        svc._schemas[(tenant_id, schema.schema_id, schema.version)] = schema
    # M09 在取得任务幂等锁之前已校验发布，同一事务也可能重复装载。
    # 并发事务可能使用不同扫描路径，必须先按不可变主键排序再由数据库逐行锁定。
    # 保持所有调用的表顺序一致，不能等取锁之后才在 Python 中排序。
    stmt = sa.text("SELECT * FROM release_manifest WHERE tenant_id = :t ORDER BY id FOR UPDATE")
    for row in conn.execute(stmt, {"t": tenant_id}).mappings():
        manifest = _manifest_from_row(row)
        svc._manifests[manifest.manifest_id] = manifest
    stmt = sa.text("SELECT * FROM config_revision WHERE tenant_id = :t ORDER BY id FOR UPDATE")
    for row in conn.execute(stmt, {"t": tenant_id}).mappings():
        revision = _config_revision_from_row(row)
        svc._config_revisions[revision.revision_id] = revision
    stmt = sa.text("SELECT * FROM config_binding WHERE tenant_id = :t ORDER BY id FOR UPDATE")
    for row in conn.execute(stmt, {"t": tenant_id}).mappings():
        config_binding = ConfigBinding(
            tenant_id=row["tenant_id"],
            config_key=row["config_key"],
            revision_id=row["revision_id"],
            revision_digest=row["revision_digest"],
            row_version=row["row_version"],
        )
        svc._config_bindings[(config_binding.tenant_id, config_binding.config_key)] = config_binding
    stmt = sa.text("SELECT * FROM active_binding WHERE tenant_id = :t ORDER BY id FOR UPDATE")
    for row in conn.execute(stmt, {"t": tenant_id}).mappings():
        active_binding = ActiveBinding(
            tenant_id=row["tenant_id"],
            resource_kind=row["resource_kind"],
            resource_key=row["resource_key"],
            manifest_id=row["manifest_id"],
            manifest_digest=row["manifest_digest"],
            row_version=row["row_version"],
        )
        svc._bindings[
            (
                active_binding.tenant_id,
                active_binding.resource_kind,
                active_binding.resource_key,
            )
        ] = active_binding
    stmt = sa.text("SELECT * FROM agent_binding WHERE tenant_id = :t ORDER BY id FOR UPDATE")
    for row in conn.execute(stmt, {"t": tenant_id}).mappings():
        agent_binding = AgentBinding(
            tenant_id=row["tenant_id"],
            agent_key=row["agent_key"],
            resource_kind=row["resource_kind"],
            resource_key=row["resource_key"],
            manifest_id=row["manifest_id"],
            manifest_digest=row["manifest_digest"],
            row_version=row["row_version"],
        )
        agent_key = (
            agent_binding.tenant_id,
            agent_binding.agent_key,
            agent_binding.resource_kind,
            agent_binding.resource_key,
        )
        svc._agent_bindings[agent_key] = agent_binding
    stmt = sa.text("SELECT * FROM release_rollout WHERE tenant_id = :t ORDER BY id FOR UPDATE")
    for row in conn.execute(stmt, {"t": tenant_id}).mappings():
        rollout = ReleaseRollout(
            rollout_id=row["id"],
            tenant_id=row["tenant_id"],
            agent_key=row["agent_key"],
            resource_kind=row["resource_kind"],
            resource_key=row["resource_key"],
            manifest_id=row["manifest_id"],
            previous_manifest_id=row["previous_manifest_id"],
            previous_binding_row_version=row["previous_binding_row_version"],
            traffic_percent=row["traffic_percent"],
            baseline_ref=row["baseline_ref"],
            observation_seconds=row["observation_seconds"],
            rollback_condition=row["rollback_condition"],
            state=RolloutState(str(row["state"])),
            started_at=row["started_at"],
            observation_ends_at=row["observation_ends_at"],
            row_version=row["row_version"],
            rollback_blocked_reason=row["rollback_blocked_reason"],
        )
        svc._rollouts[rollout.rollout_id] = rollout
    stmt = sa.text("SELECT * FROM run_release_pin WHERE tenant_id = :t ORDER BY id FOR UPDATE")
    for row in conn.execute(stmt, {"t": tenant_id}).mappings():
        pin = RunReleasePin(
            tenant_id=row["tenant_id"],
            run_id=row["run_id"],
            agent_key=row["agent_key"],
            resource_kind=row["resource_kind"],
            resource_key=row["resource_key"],
            manifest_id=row["manifest_id"],
            manifest_digest=row["manifest_digest"],
            pinned_at=row["pinned_at"],
        )
        key = (pin.tenant_id, pin.run_id, pin.resource_kind, pin.resource_key)
        svc._run_pins[key] = pin


def _cas_failed(message: str) -> ReleaseError:
    """构造 row_version CAS 失败错误（不可重试：需重读最新版本后决策）。"""
    return ReleaseError(ErrorCode.STALE_FENCE, message, retryable=False)


def _flush_state(conn: Connection, svc: ReleaseService, snap: _Snapshot) -> None:
    """把内存服务的差异写回 PG：INSERT 新对象、UPDATE 变化对象（CAS 条件）。"""
    # 1. 配置 schema（按租户隔离、不可变、只插入）。
    for schema_key, schema in svc._schemas.items():
        if schema_key in snap.schemas:
            continue
        conn.execute(
            sa.text(
                "INSERT INTO config_schema (id, tenant_id, schema_id, version, digest,"
                " definition) VALUES (:id, :tenant_id, :schema_id, :version, :digest,"
                " CAST(:definition AS json))"
            ),
            {
                "id": uuid4(),
                "tenant_id": schema_key[0],
                "schema_id": schema.schema_id,
                "version": schema.version,
                "digest": schema.compute_digest(),
                "definition": _jtext(schema.model_dump(mode="json")),
            },
        )
    # 2. 清单：新插入或条件更新（WHERE row_version=装载时版本）。
    for manifest_id, manifest in svc._manifests.items():
        old = snap.manifests.get(manifest_id)
        if old is None:
            conn.execute(
                sa.text(
                    "INSERT INTO release_manifest (id, tenant_id, resource_kind,"
                    " resource_key, version, content_digest, state, config,"
                    " dependencies, approved_digest, row_version, approved_by,"
                    " approved_at, approval_expires_at, schema_ref, schema_digest,"
                    " capabilities, required_capabilities, pinned_closure,"
                    " closure_digest) VALUES ("
                    " :id, :tenant_id, :resource_kind, :resource_key, :version,"
                    " :content_digest, :state, CAST(:config AS json),"
                    " CAST(:dependencies AS json), :approved_digest, :row_version,"
                    " :approved_by, :approved_at, :approval_expires_at, :schema_ref,"
                    " :schema_digest, CAST(:capabilities AS json),"
                    " CAST(:required_capabilities AS json),"
                    " CAST(:pinned_closure AS json), :closure_digest)"
                ),
                _manifest_params(manifest),
            )
        elif manifest != old:
            result = conn.execute(
                sa.text(
                    "UPDATE release_manifest SET content_digest = :content_digest,"
                    " state = :state, config = CAST(:config AS json),"
                    " dependencies = CAST(:dependencies AS json),"
                    " approved_digest = :approved_digest, approved_by = :approved_by,"
                    " approved_at = :approved_at,"
                    " approval_expires_at = :approval_expires_at,"
                    " schema_ref = :schema_ref, schema_digest = :schema_digest,"
                    " capabilities = CAST(:capabilities AS json),"
                    " required_capabilities = CAST(:required_capabilities AS json),"
                    " pinned_closure = CAST(:pinned_closure AS json),"
                    " closure_digest = :closure_digest, row_version = :row_version"
                    " WHERE id = :id AND row_version = :old_row_version"
                ),
                {**_manifest_params(manifest), "old_row_version": old.row_version},
            )
            if result.rowcount != 1:
                raise _cas_failed("清单并发更新冲突（row_version CAS 失败），拒绝覆盖")
    # 3. 配置 revision：新插入或条件更新。
    for revision_id, revision in svc._config_revisions.items():
        old_rev = snap.config_revisions.get(revision_id)
        if old_rev is None:
            conn.execute(
                sa.text(
                    "INSERT INTO config_revision (id, tenant_id, config_key, revision,"
                    " state, config, content_digest, schema_id, schema_version,"
                    " schema_digest, approved_by, approved_digest, approved_at,"
                    " approval_expires_at, row_version) VALUES (:id, :tenant_id,"
                    " :config_key, :revision, :state, CAST(:config AS json),"
                    " :content_digest, :schema_id, :schema_version, :schema_digest,"
                    " :approved_by, :approved_digest, :approved_at,"
                    " :approval_expires_at, :row_version)"
                ),
                _config_revision_params(revision),
            )
        elif revision != old_rev:
            result = conn.execute(
                sa.text(
                    "UPDATE config_revision SET state = :state,"
                    " config = CAST(:config AS json), content_digest = :content_digest,"
                    " schema_id = :schema_id, schema_version = :schema_version,"
                    " schema_digest = :schema_digest, approved_by = :approved_by,"
                    " approved_digest = :approved_digest, approved_at = :approved_at,"
                    " approval_expires_at = :approval_expires_at,"
                    " row_version = :row_version"
                    " WHERE id = :id AND row_version = :old_row_version"
                ),
                {**_config_revision_params(revision), "old_row_version": old_rev.row_version},
            )
            if result.rowcount != 1:
                raise _cas_failed("配置 revision 并发更新冲突（row_version CAS 失败）")
    # 4. 配置绑定：CAS 切换。
    for config_binding_key, binding in svc._config_bindings.items():
        old_binding = snap.config_bindings.get(config_binding_key)
        if old_binding is None:
            conn.execute(
                sa.text(
                    "INSERT INTO config_binding (id, tenant_id, config_key, revision_id,"
                    " revision_digest, row_version) VALUES (:id, :tenant_id,"
                    " :config_key, :revision_id, :revision_digest, :row_version)"
                ),
                {
                    "id": uuid4(),
                    "tenant_id": binding.tenant_id,
                    "config_key": binding.config_key,
                    "revision_id": binding.revision_id,
                    "revision_digest": binding.revision_digest,
                    "row_version": binding.row_version,
                },
            )
        elif binding != old_binding:
            result = conn.execute(
                sa.text(
                    "UPDATE config_binding SET revision_id = :revision_id,"
                    " revision_digest = :revision_digest, row_version = :row_version"
                    " WHERE tenant_id = :tenant_id AND config_key = :config_key"
                    " AND row_version = :old_row_version"
                ),
                {
                    "tenant_id": binding.tenant_id,
                    "config_key": binding.config_key,
                    "revision_id": binding.revision_id,
                    "revision_digest": binding.revision_digest,
                    "row_version": binding.row_version,
                    "old_row_version": old_binding.row_version,
                },
            )
            if result.rowcount != 1:
                raise _cas_failed("配置绑定并发切换冲突（CAS fence 失效）")
    # 5. 租户级活跃绑定：CAS 切换。
    for active_key, active in svc._bindings.items():
        old_active = snap.bindings.get(active_key)
        if old_active is None:
            conn.execute(
                sa.text(
                    "INSERT INTO active_binding (id, tenant_id, resource_kind,"
                    " resource_key, manifest_id, manifest_digest, row_version) VALUES ("
                    " :id, :tenant_id, :resource_kind, :resource_key, :manifest_id,"
                    " :manifest_digest, :row_version)"
                ),
                {
                    "id": uuid4(),
                    "tenant_id": active.tenant_id,
                    "resource_kind": active.resource_kind,
                    "resource_key": active.resource_key,
                    "manifest_id": active.manifest_id,
                    "manifest_digest": active.manifest_digest,
                    "row_version": active.row_version,
                },
            )
        elif active != old_active:
            result = conn.execute(
                sa.text(
                    "UPDATE active_binding SET manifest_id = :manifest_id,"
                    " manifest_digest = :manifest_digest, row_version = :row_version"
                    " WHERE tenant_id = :tenant_id AND resource_kind = :resource_kind"
                    " AND resource_key = :resource_key AND row_version = :old_row_version"
                ),
                {
                    "tenant_id": active.tenant_id,
                    "resource_kind": active.resource_kind,
                    "resource_key": active.resource_key,
                    "manifest_id": active.manifest_id,
                    "manifest_digest": active.manifest_digest,
                    "row_version": active.row_version,
                    "old_row_version": old_active.row_version,
                },
            )
            if result.rowcount != 1:
                raise _cas_failed("绑定并发切换冲突（CAS fence 失效）")
    # 6. 逐 Agent 绑定：CAS 切换。
    for agent_binding_key, agent_binding in svc._agent_bindings.items():
        old_agent_binding = snap.agent_bindings.get(agent_binding_key)
        if old_agent_binding is None:
            conn.execute(
                sa.text(
                    "INSERT INTO agent_binding (id, tenant_id, agent_key, resource_kind,"
                    " resource_key, manifest_id, manifest_digest, row_version) VALUES ("
                    " :id, :tenant_id, :agent_key, :resource_kind, :resource_key,"
                    " :manifest_id, :manifest_digest, :row_version)"
                ),
                {
                    "id": uuid4(),
                    "tenant_id": agent_binding.tenant_id,
                    "agent_key": agent_binding.agent_key,
                    "resource_kind": agent_binding.resource_kind,
                    "resource_key": agent_binding.resource_key,
                    "manifest_id": agent_binding.manifest_id,
                    "manifest_digest": agent_binding.manifest_digest,
                    "row_version": agent_binding.row_version,
                },
            )
        elif agent_binding != old_agent_binding:
            result = conn.execute(
                sa.text(
                    "UPDATE agent_binding SET manifest_id = :manifest_id,"
                    " manifest_digest = :manifest_digest, row_version = :row_version"
                    " WHERE tenant_id = :tenant_id AND agent_key = :agent_key"
                    " AND resource_kind = :resource_kind AND resource_key = :resource_key"
                    " AND row_version = :old_row_version"
                ),
                {
                    "tenant_id": agent_binding.tenant_id,
                    "agent_key": agent_binding.agent_key,
                    "resource_kind": agent_binding.resource_kind,
                    "resource_key": agent_binding.resource_key,
                    "manifest_id": agent_binding.manifest_id,
                    "manifest_digest": agent_binding.manifest_digest,
                    "row_version": agent_binding.row_version,
                    "old_row_version": old_agent_binding.row_version,
                },
            )
            if result.rowcount != 1:
                raise _cas_failed("Agent 绑定并发切换冲突（CAS fence 失效）")
    # 7. 灰度：新插入或状态条件更新。
    for rollout_id, rollout in svc._rollouts.items():
        old_rollout = snap.rollouts.get(rollout_id)
        if old_rollout is None:
            conn.execute(
                sa.text(
                    "INSERT INTO release_rollout (id, tenant_id, agent_key,"
                    " resource_kind, resource_key, manifest_id, previous_manifest_id,"
                    " previous_binding_row_version, traffic_percent, baseline_ref,"
                    " observation_seconds, rollback_condition, state, started_at,"
                    " observation_ends_at, row_version, rollback_blocked_reason) VALUES ("
                    " :id, :tenant_id, :agent_key, :resource_kind, :resource_key,"
                    " :manifest_id, :previous_manifest_id, :previous_binding_row_version,"
                    " :traffic_percent, :baseline_ref, :observation_seconds,"
                    " :rollback_condition, :state, :started_at, :observation_ends_at,"
                    " :row_version, :rollback_blocked_reason)"
                ),
                _rollout_params(rollout),
            )
        elif rollout != old_rollout:
            result = conn.execute(
                sa.text(
                    "UPDATE release_rollout SET state = :state, row_version = :row_version,"
                    " rollback_blocked_reason = :rollback_blocked_reason"
                    " WHERE id = :id AND row_version = :old_row_version"
                ),
                {
                    **_rollout_params(rollout),
                    "old_row_version": old_rollout.row_version,
                },
            )
            if result.rowcount != 1:
                raise _cas_failed("灰度并发更新冲突（row_version CAS 失败）")
    # 8. 运行级固定：只插入（同一 run×资源固定一次，不可改写）。
    for pin_key, pin in svc._run_pins.items():
        if pin_key in snap.run_pins:
            continue
        conn.execute(
            sa.text(
                "INSERT INTO run_release_pin (id, tenant_id, run_id, agent_key,"
                " resource_kind, resource_key, manifest_id, manifest_digest, pinned_at)"
                " VALUES (:id, :tenant_id, :run_id, :agent_key, :resource_kind,"
                " :resource_key, :manifest_id, :manifest_digest, :pinned_at)"
            ),
            {
                "id": uuid4(),
                "tenant_id": pin.tenant_id,
                "run_id": pin.run_id,
                "agent_key": pin.agent_key,
                "resource_kind": pin.resource_kind,
                "resource_key": pin.resource_key,
                "manifest_id": pin.manifest_id,
                "manifest_digest": pin.manifest_digest,
                "pinned_at": pin.pinned_at,
            },
        )


def _rollout_params(rollout: ReleaseRollout) -> dict[str, Any]:
    """把 ReleaseRollout 编码为 INSERT/UPDATE 参数。"""
    return {
        "id": rollout.rollout_id,
        "tenant_id": rollout.tenant_id,
        "agent_key": rollout.agent_key,
        "resource_kind": rollout.resource_kind,
        "resource_key": rollout.resource_key,
        "manifest_id": rollout.manifest_id,
        "previous_manifest_id": rollout.previous_manifest_id,
        "previous_binding_row_version": rollout.previous_binding_row_version,
        "traffic_percent": rollout.traffic_percent,
        "baseline_ref": rollout.baseline_ref,
        "observation_seconds": rollout.observation_seconds,
        "rollback_condition": rollout.rollback_condition,
        "state": rollout.state.value,
        "started_at": rollout.started_at,
        "observation_ends_at": rollout.observation_ends_at,
        "row_version": rollout.row_version,
        "rollback_blocked_reason": rollout.rollback_blocked_reason,
    }


class PgReleaseService:
    """发布域的 PostgreSQL 持久化门面：与 ReleaseService 同签名同语义。

    每个方法在一个事务里装载本租户发布状态（行锁 + 内存规则执行 + CAS 写回）；
    并发冲突由数据库条件更新兜底为 ``STALE_FENCE``。可选 ``redis_url`` 用于
    ``revoke`` 成功后广播派生撤销信号（PG 永远为权威）。

    租户隔离：构造时绑定 ``tenant_id`` 后，本门面的 ID-only 方法与所有
    显式 tenant 方法均被限制在该可信作用域内；未绑定作用域时 ID-only 调用
    直接 ACL_DENIED（不再凭 UUID 跨租户读写）。生产装配必须绑定租户作用域。
    """

    def __init__(
        self,
        engine: Engine,
        *,
        authorization_probe: AuthorizationProbe | None = None,
        redis_url: str | None = None,
        clock: Clock | None = None,
        tenant_id: UUID | None = None,
    ) -> None:
        """绑定引擎/可信租户作用域/时钟与可选 Redis 信号通道，不建立长连接。

        参数:
            engine: SQLAlchemy 引擎（真实 PostgreSQL）。
            authorization_probe: 实时权限活检端口（生产必须注入真实 M01 实现）。
            redis_url: 可选 Redis 隔离库 URL，仅用于撤销派生通知。
            clock: 服务端可信时钟；缺省 SystemClock（不接受外部 now 覆盖）。
            tenant_id: 可信调用方租户；绑定后本门面仅能访问该租户对象，ID-only
                方法在未绑定作用域时会被拒绝（不会凭 UUID 反查租户）。
        """
        self._engine = engine
        self._authorization_probe = authorization_probe
        self._clock = clock
        self._tenant_scope = tenant_id
        self.last_signal_error: str | None = None
        self._signals: RevocationSignalChannel | None = None
        if redis_url:
            import redis as redis_lib

            client = redis_lib.Redis.from_url(
                redis_url, socket_connect_timeout=2, socket_timeout=2, decode_responses=True
            )
            self._signals = RevocationSignalChannel(client)

    @contextmanager
    def _session(
        self,
        *,
        tenant_id: UUID | None = None,
        manifest_id: UUID | None = None,
        revision_id: UUID | None = None,
        rollout_id: UUID | None = None,
        correlation_id: str | None = None,
    ) -> Iterator[ReleaseService]:
        """打开事务、装载可信租户状态并产出内存服务；异常统一映射 TypedError。

        - ID-only 访问必须先由构造时的 ``tenant_id`` 绑定可信租户；未绑定时
          直接 ``ACL_DENIED``（不查库、不泄露存在性）。查找条件带 tenant_id
          过滤，跨租户 ID 与不存在同样报 ``VERSION_CONFLICT``。
        - ``OperationalError``/连接/超时 → ``DEPENDENCY_UNAVAILABLE``（可重试，
          retryable=True）；``DataError`` → ``MODEL_SCHEMA_INVALID``（不可重试）；
          其它 ``DBAPIError``/``StatementError`` 同族映射；``IntegrityError`` →
          ``VERSION_CONFLICT``。均保留原始异常链 ``from exc`` 与 correlation_id。
        - 写路径不自动重放：I/O 失败后调用方必须重读最新 row_version 再决策；
          并发冲突由 CAS 返回 ``STALE_FENCE``，不做隐式重复写/假成功。
        """
        scope = self._tenant_scope
        if tenant_id is not None and scope is not None and tenant_id != scope:
            raise ReleaseError(
                ErrorCode.ACL_DENIED,
                "租户作用域不匹配，拒绝访问发布对象",
                correlation_id=correlation_id,
            )
        resolved = tenant_id if tenant_id is not None else scope
        if resolved is None and (
            manifest_id is not None or revision_id is not None or rollout_id is not None
        ):
            raise ReleaseError(
                ErrorCode.ACL_DENIED,
                "缺少可信租户作用域：ID-only 访问被拒绝（构造时绑定 tenant_id）",
                correlation_id=correlation_id,
            )
        try:
            with self._engine.begin() as conn:
                if manifest_id is not None:
                    found = conn.execute(
                        sa.text(
                            "SELECT tenant_id FROM release_manifest"
                            " WHERE id = :id AND tenant_id = :t"
                        ),
                        {"id": manifest_id, "t": resolved},
                    ).scalar_one_or_none()
                    if found is None:
                        raise ReleaseError(
                            ErrorCode.VERSION_CONFLICT,
                            "清单不存在",
                            correlation_id=correlation_id,
                        )
                elif revision_id is not None:
                    found = conn.execute(
                        sa.text(
                            "SELECT tenant_id FROM config_revision"
                            " WHERE id = :id AND tenant_id = :t"
                        ),
                        {"id": revision_id, "t": resolved},
                    ).scalar_one_or_none()
                    if found is None:
                        raise ReleaseError(
                            ErrorCode.VERSION_CONFLICT,
                            "配置 revision 不存在",
                            correlation_id=correlation_id,
                        )
                elif rollout_id is not None:
                    found = conn.execute(
                        sa.text(
                            "SELECT tenant_id FROM release_rollout"
                            " WHERE id = :id AND tenant_id = :t"
                        ),
                        {"id": rollout_id, "t": resolved},
                    ).scalar_one_or_none()
                    if found is None:
                        raise ReleaseError(
                            ErrorCode.VERSION_CONFLICT,
                            "灰度记录不存在",
                            correlation_id=correlation_id,
                        )
                svc = ReleaseService(
                    authorization_probe=self._authorization_probe, clock=self._clock
                )
                _load_state(conn, svc, resolved)
                snapshot = _take_snapshot(svc)
                yield svc
                _flush_state(conn, svc, snapshot)
        except ReleaseError:
            raise
        except IntegrityError as exc:
            raise ReleaseError(
                ErrorCode.VERSION_CONFLICT,
                "发布数据唯一约束冲突（并发写入或版本已存在）",
                correlation_id=correlation_id,
            ) from exc
        except sa_exc.DataError as exc:
            raise ReleaseError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "发布数据字段值超过存储约束（长度/类型），拒绝写入",
                correlation_id=correlation_id,
            ) from exc
        except (
            sa_exc.OperationalError,
            sa_exc.InterfaceError,
            sa_exc.TimeoutError,
            TimeoutError,
            OSError,
        ) as exc:
            raise ReleaseError(
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                "发布存储暂不可用（连接/超时）；可重试，写操作重试前需重读最新状态",
                correlation_id=correlation_id,
            ) from exc
        except sa_exc.DBAPIError as exc:
            raise ReleaseError(
                ErrorCode.DEPENDENCY_UNAVAILABLE,
                "发布存储访问失败（数据库错误），可重试",
                correlation_id=correlation_id,
            ) from exc
        except sa_exc.StatementError as exc:
            raise ReleaseError(
                ErrorCode.MODEL_SCHEMA_INVALID,
                "发布语句或参数非法",
                correlation_id=correlation_id,
            ) from exc

    def _announce(self, tenant_id: UUID, manifest_id: UUID) -> None:
        """best-effort 广播撤销信号；失败只记录类别，不改变已提交的撤销结果。"""
        if self._signals is None:
            return
        try:
            self._signals.announce(tenant_id, manifest_id)
        except Exception as exc:
            self.last_signal_error = type(exc).__name__

    # ------------------------------------------------------------------
    # 清单与租户级绑定（与 ReleaseService 同名同签名）
    # ------------------------------------------------------------------
    def save(
        self, manifest: ReleaseManifest, *, correlation_id: str | None = None
    ) -> ReleaseManifest:
        """持久化草稿清单（同键同版本/同 ID 已存在拒绝，row_version=1）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=manifest.tenant_id, correlation_id=correlation_id) as svc:
            return svc.save(manifest, correlation_id=correlation_id)

    def get(self, manifest_id: UUID, *, correlation_id: str | None = None) -> ReleaseManifest:
        """按 ID 读取持久化清单（实时读取，不缓存）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(manifest_id=manifest_id, correlation_id=correlation_id) as svc:
            return svc.get(manifest_id, correlation_id=correlation_id, tenant_id=self._tenant_scope)

    def validate(
        self,
        manifest_id: UUID,
        schema_fields: set[str] | None = None,
        expected_major: int | None = None,
        *,
        schema: ConfigSchema | None = None,
        correlation_id: str | None = None,
    ) -> ReleaseManifest:
        """持久化验证：schema/闭包固定后 CAS 写回 VALIDATED 与固定摘要。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(manifest_id=manifest_id, correlation_id=correlation_id) as svc:
            return svc.validate(
                manifest_id,
                schema_fields,
                expected_major,
                schema=schema,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def approve(
        self,
        manifest_id: UUID,
        approver_id: UUID,
        expires_at: datetime | None = None,
        now: datetime | None = None,
        *,
        correlation_id: str | None = None,
    ) -> ReleaseManifest:
        """持久化审批：绑定 digest 与有效期（仅 VALIDATED 可审批）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(manifest_id=manifest_id, correlation_id=correlation_id) as svc:
            return svc.approve(
                manifest_id,
                approver_id,
                expires_at,
                now,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def publish(
        self,
        manifest_id: UUID,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        *,
        correlation_id: str | None = None,
    ) -> ActiveBinding:
        """持久化发布：同事务 CAS 切换租户级 active_binding 并标记 PUBLISHED。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(manifest_id=manifest_id, correlation_id=correlation_id) as svc:
            return svc.publish(
                manifest_id,
                expected_row_version,
                now,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def resolve_active(
        self,
        tenant_id: UUID,
        resource_kind: str,
        resource_key: str,
        *,
        correlation_id: str | None = None,
    ) -> ReleaseManifest:
        """实时解析租户活跃版本（重读 PG 状态并校验撤销/闭包/活检）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.resolve_active(
                tenant_id, resource_kind, resource_key, correlation_id=correlation_id
            )

    def suspend(self, manifest_id: UUID, *, correlation_id: str | None = None) -> ReleaseManifest:
        """持久化暂停已发布清单（SUSPENDED）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(manifest_id=manifest_id, correlation_id=correlation_id) as svc:
            return svc.suspend(
                manifest_id,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def resume(self, manifest_id: UUID, *, correlation_id: str | None = None) -> ReleaseManifest:
        """持久化恢复已暂停清单（REVOKED 不可恢复）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(manifest_id=manifest_id, correlation_id=correlation_id) as svc:
            return svc.resume(
                manifest_id,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def revoke(self, manifest_id: UUID, *, correlation_id: str | None = None) -> ReleaseManifest:
        """持久化撤销（实时生效、不可逆）并 best-effort 广播 Redis 撤销信号。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(manifest_id=manifest_id, correlation_id=correlation_id) as svc:
            revoked = svc.revoke(
                manifest_id,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )
        self._announce(revoked.tenant_id, revoked.manifest_id)
        return revoked

    def rollback(
        self,
        tenant_id: UUID,
        resource_kind: str,
        resource_key: str,
        target_version: str,
        *,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ActiveBinding:
        """持久化租户级回滚（仅合法已发布目标；CAS 切换）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.rollback(
                tenant_id,
                resource_kind,
                resource_key,
                target_version,
                expected_row_version=expected_row_version,
                now=now,
                correlation_id=correlation_id,
            )

    def get_active_binding(
        self, tenant_id: UUID, resource_kind: str, resource_key: str
    ) -> ActiveBinding | None:
        """读取持久化租户级活跃绑定（只读事务）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id) as svc:
            return svc.get_active_binding(tenant_id, resource_kind, resource_key)

    # ------------------------------------------------------------------
    # 逐 Agent 绑定、灰度、运行固定
    # ------------------------------------------------------------------
    def opt_in_agent(
        self,
        tenant_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        manifest_id: UUID,
        *,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> AgentBinding:
        """持久化 Agent 显式 opt-in（CAS 切换 agent_binding）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.opt_in_agent(
                tenant_id,
                agent_key,
                resource_kind,
                resource_key,
                manifest_id,
                expected_row_version=expected_row_version,
                now=now,
                correlation_id=correlation_id,
            )

    def get_agent_binding(
        self, tenant_id: UUID, agent_key: str, resource_kind: str, resource_key: str
    ) -> AgentBinding | None:
        """读取持久化 Agent 活跃绑定。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id) as svc:
            return svc.get_agent_binding(tenant_id, agent_key, resource_kind, resource_key)

    def start_rollout(
        self,
        manifest_id: UUID,
        agent_key: str,
        *,
        traffic_percent: int,
        observation_seconds: int,
        baseline_ref: str,
        rollback_condition: str,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ReleaseRollout:
        """持久化启动逐 Agent 灰度（观察期/流量/基线与回滚条件落库）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(manifest_id=manifest_id, correlation_id=correlation_id) as svc:
            return svc.start_rollout(
                manifest_id,
                agent_key,
                traffic_percent=traffic_percent,
                observation_seconds=observation_seconds,
                baseline_ref=baseline_ref,
                rollback_condition=rollback_condition,
                now=now,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def get_rollout(self, rollout_id: UUID, *, correlation_id: str | None = None) -> ReleaseRollout:
        """按 ID 读取持久化灰度记录。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回。
        """
        with self._session(rollout_id=rollout_id, correlation_id=correlation_id) as svc:
            return svc.get_rollout(
                rollout_id,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def resolve_for_agent(
        self,
        tenant_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        *,
        traffic_key: str = "",
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ReleaseManifest:
        """解析 Agent 当前有效版本（显式绑定 + 观察中灰度流量分桶）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.resolve_for_agent(
                tenant_id,
                agent_key,
                resource_kind,
                resource_key,
                traffic_key=traffic_key,
                now=now,
                correlation_id=correlation_id,
            )

    def complete_rollout(
        self,
        rollout_id: UUID,
        *,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> AgentBinding:
        """完成观察期满的灰度：CAS 切换 Agent 绑定并把灰度置 COMPLETED。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(rollout_id=rollout_id, correlation_id=correlation_id) as svc:
            return svc.complete_rollout(
                rollout_id,
                expected_row_version=expected_row_version,
                now=now,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def cancel_rollout(
        self,
        rollout_id: UUID,
        *,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ReleaseRollout:
        """取消持久化灰度（ROLLED_BACK，Agent 绑定不变）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(rollout_id=rollout_id, correlation_id=correlation_id) as svc:
            return svc.cancel_rollout(
                rollout_id,
                expected_row_version=expected_row_version,
                now=now,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def pause_rollout(
        self,
        rollout_id: UUID,
        *,
        expected_row_version: int | None = None,
        correlation_id: str | None = None,
    ) -> ReleaseRollout:
        """暂停持久化灰度（PAUSED，不再向候选分流）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(rollout_id=rollout_id, correlation_id=correlation_id) as svc:
            return svc.pause_rollout(
                rollout_id,
                expected_row_version=expected_row_version,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def resume_rollout(
        self,
        rollout_id: UUID,
        *,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ReleaseRollout:
        """恢复已暂停灰度（观察期已结束拒绝）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(rollout_id=rollout_id, correlation_id=correlation_id) as svc:
            return svc.resume_rollout(
                rollout_id, now=now, correlation_id=correlation_id, tenant_id=self._tenant_scope
            )

    def report_baseline_result(
        self,
        rollout_id: UUID,
        passed: bool,
        *,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ReleaseRollout:
        """上报持久化灰度基线结果（失败 → AUTO_STOPPED 并记录回滚阻断原因）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(rollout_id=rollout_id, correlation_id=correlation_id) as svc:
            return svc.report_baseline_result(
                rollout_id,
                passed,
                now=now,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def rollback_agent(
        self,
        tenant_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        target_version: str,
        *,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> AgentBinding:
        """持久化逐 Agent 回滚（仅合法已发布目标，CAS 切换 agent_binding）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.rollback_agent(
                tenant_id,
                agent_key,
                resource_kind,
                resource_key,
                target_version,
                expected_row_version=expected_row_version,
                now=now,
                correlation_id=correlation_id,
            )

    def pin_for_run(
        self,
        tenant_id: UUID,
        run_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        *,
        traffic_key: str = "",
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ReleaseManifest:
        """为运行首次固定有效版本并持久化（重复调用幂等）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.pin_for_run(
                tenant_id,
                run_id,
                agent_key,
                resource_kind,
                resource_key,
                traffic_key=traffic_key,
                now=now,
                correlation_id=correlation_id,
            )

    def resolve_for_run(
        self,
        tenant_id: UUID,
        run_id: UUID,
        resource_kind: str,
        resource_key: str,
        *,
        now: datetime | None = None,
        correlation_id: str | None = None,
    ) -> ReleaseManifest:
        """解析运行固定版本（不重算灰度；仍实时校验撤销/闭包/活检）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.resolve_for_run(
                tenant_id,
                run_id,
                resource_kind,
                resource_key,
                now=now,
                correlation_id=correlation_id,
            )

    # ------------------------------------------------------------------
    # 影响分析
    # ------------------------------------------------------------------
    def analyze_impact(
        self, tenant_id: UUID, manifest_id: UUID, *, correlation_id: str | None = None
    ) -> ImpactReport:
        """对持久化候选清单做逐 Agent 独立受影响分析（只读事务）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.analyze_impact(tenant_id, manifest_id, correlation_id=correlation_id)

    def analyze_impact_for_agent(
        self,
        tenant_id: UUID,
        agent_key: str,
        resource_kind: str,
        resource_key: str,
        candidate_manifest_id: UUID,
        *,
        correlation_id: str | None = None,
    ) -> AgentImpact:
        """只针对单个 Agent 的持久化影响分析（只读事务）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.analyze_impact_for_agent(
                tenant_id,
                agent_key,
                resource_kind,
                resource_key,
                candidate_manifest_id,
                correlation_id=correlation_id,
            )

    # ------------------------------------------------------------------
    # ConfigSchema / ConfigRevision
    # ------------------------------------------------------------------
    def register_config_schema(
        self,
        tenant_id: UUID,
        schema: ConfigSchema,
        *,
        correlation_id: str | None = None,
    ) -> ConfigSchema:
        """持久化注册本租户不可变配置 schema（同 id+version 同摘要幂等）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.register_config_schema(tenant_id, schema, correlation_id=correlation_id)

    def save_config_revision(
        self, revision: ConfigRevision, *, correlation_id: str | None = None
    ) -> ConfigRevision:
        """持久化配置 revision 草稿（不可变身份，摘要现场重算）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=revision.tenant_id, correlation_id=correlation_id) as svc:
            return svc.save_config_revision(revision, correlation_id=correlation_id)

    def get_config_revision(
        self, revision_id: UUID, *, correlation_id: str | None = None
    ) -> ConfigRevision:
        """按 ID 读取持久化配置 revision。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(revision_id=revision_id, correlation_id=correlation_id) as svc:
            return svc.get_config_revision(
                revision_id,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def validate_config_revision(
        self,
        revision_id: UUID,
        schema_id: str,
        schema_version: str,
        *,
        correlation_id: str | None = None,
    ) -> ConfigRevision:
        """持久化验证配置 revision（写回 VALIDATED 与 schema 绑定）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(revision_id=revision_id, correlation_id=correlation_id) as svc:
            return svc.validate_config_revision(
                revision_id,
                schema_id,
                schema_version,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def approve_config_revision(
        self,
        revision_id: UUID,
        approver_id: UUID,
        expires_at: datetime | None = None,
        now: datetime | None = None,
        *,
        correlation_id: str | None = None,
    ) -> ConfigRevision:
        """持久化审批配置 revision（绑定 digest 与有效期）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(revision_id=revision_id, correlation_id=correlation_id) as svc:
            return svc.approve_config_revision(
                revision_id,
                approver_id,
                expires_at,
                now,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def publish_config_revision(
        self,
        revision_id: UUID,
        expected_row_version: int | None = None,
        now: datetime | None = None,
        *,
        correlation_id: str | None = None,
    ) -> ConfigBinding:
        """持久化发布配置 revision（CAS 切换 config_binding）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(revision_id=revision_id, correlation_id=correlation_id) as svc:
            return svc.publish_config_revision(
                revision_id,
                expected_row_version=expected_row_version,
                now=now,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def resolve_config(
        self,
        tenant_id: UUID,
        config_key: str,
        *,
        correlation_id: str | None = None,
    ) -> ConfigRevision:
        """实时解析持久化配置绑定（撤销/暂停即时拒绝）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.resolve_config(tenant_id, config_key, correlation_id=correlation_id)

    def suspend_config_revision(
        self, revision_id: UUID, *, correlation_id: str | None = None
    ) -> ConfigRevision:
        """持久化暂停已发布配置 revision。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(revision_id=revision_id, correlation_id=correlation_id) as svc:
            return svc.suspend_config_revision(
                revision_id,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def resume_config_revision(
        self, revision_id: UUID, *, correlation_id: str | None = None
    ) -> ConfigRevision:
        """持久化恢复已暂停配置 revision（REVOKED 不可恢复）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(revision_id=revision_id, correlation_id=correlation_id) as svc:
            return svc.resume_config_revision(
                revision_id,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def revoke_config_revision(
        self, revision_id: UUID, *, correlation_id: str | None = None
    ) -> ConfigRevision:
        """持久化撤销配置 revision（实时生效、不可逆）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(revision_id=revision_id, correlation_id=correlation_id) as svc:
            return svc.revoke_config_revision(
                revision_id,
                correlation_id=correlation_id,
                tenant_id=self._tenant_scope,
            )

    def rollback_config(
        self,
        tenant_id: UUID,
        config_key: str,
        target_revision: int,
        *,
        expected_row_version: int | None = None,
        correlation_id: str | None = None,
    ) -> ConfigBinding:
        """持久化配置回滚（仅合法已发布历史 revision，CAS 切换）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.rollback_config(
                tenant_id,
                config_key,
                target_revision,
                expected_row_version=expected_row_version,
                correlation_id=correlation_id,
            )

    def validate_local_overrides(
        self,
        tenant_id: UUID,
        schema_id: str,
        schema_version: str,
        overrides: dict[str, Any],
        *,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        """校验本租户 Agent 私有覆盖（受保护/非白名单 ACL_DENIED，值错拒绝）。

        参数/返回同 ReleaseService 同名方法；失败以 ReleaseError 返回；事务约束见类说明。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.validate_local_overrides(
                tenant_id,
                schema_id,
                schema_version,
                overrides,
                correlation_id=correlation_id,
            )

    def apply_local_overrides(
        self,
        tenant_id: UUID,
        schema_id: str,
        schema_version: str,
        base_config: dict[str, Any],
        overrides: dict[str, Any],
        *,
        correlation_id: str | None = None,
    ) -> dict[str, Any]:
        """合并本租户 Agent 私有覆盖并整体复核（白名单/受保护字段由内存规则拒绝）。

        参数/返回同 ReleaseService.apply_local_overrides；不改入参、返回新 dict。
        """
        with self._session(tenant_id=tenant_id, correlation_id=correlation_id) as svc:
            return svc.apply_local_overrides(
                tenant_id,
                schema_id,
                schema_version,
                base_config,
                overrides,
                correlation_id=correlation_id,
            )
