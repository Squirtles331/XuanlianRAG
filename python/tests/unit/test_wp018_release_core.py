"""WP-018 离线单测：config schema/ConfigRevision/全传递依赖固定/审批/CAS/回滚。

覆盖 TC-018-POS 与 TC-018-NEG 的离线正向与反例（无网络/无外部服务）：
- ConfigRevision 草稿→验证→审批→发布与实际 resolve，schema 类型/必填/
  枚举/范围/额外字段校验，审批摘要漂移与过期拒绝；
- 清单发布固定全部传递依赖（pinned_closure + closure_digest），缺失/循环/
  主版本不兼容/schema 不兼容/能力不匹配/未发布/已撤销依赖拒绝；
- 审批 digest 漂移、过期审批、撤销版本不可复用、回滚仅合法已发布版本；
- ReleaseError 的统一结构：冻结错误码 + retryable + correlation_id。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases import (
    ConfigFieldSpec,
    ConfigRevision,
    ConfigSchema,
    ManifestDependency,
    ReleaseError,
    ReleaseManifest,
    ReleaseService,
    ReleaseState,
    closure_digest,
)

pytestmark = pytest.mark.unit

TENANT = uuid4()
APPROVER = uuid4()
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _schema() -> ConfigSchema:
    """构造测试用配置 schema：必填 name、范围 steps、枚举 mode、数组 tags。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ConfigSchema(
        schema_id="agent-config",
        version="1",
        fields={
            "name": ConfigFieldSpec(type="string", required=True, pattern=r"[a-z][a-z0-9_-]*"),
            "steps": ConfigFieldSpec(type="integer", required=True, minimum=1, maximum=5),
            "mode": ConfigFieldSpec(type="string", enum=("safe", "fast")),
            "tags": ConfigFieldSpec(type="array", items_type="string"),
            "ratio": ConfigFieldSpec(type="number", minimum=0.0, maximum=1.0),
            "enabled": ConfigFieldSpec(type="boolean"),
            "meta": ConfigFieldSpec(type="object"),
        },
        overridable_fields=("name", "steps", "mode"),
    )


def _manifest(
    kind: str = "workflow",
    key: str = "main",
    version: str = "1.0.0",
    deps: tuple[ManifestDependency, ...] = (),
    config: dict | None = None,
    **extra,
) -> ReleaseManifest:
    """构造默认发布清单（可覆盖能力/schema 等扩展字段）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    payload = {
        "tenant_id": TENANT,
        "resource_kind": kind,
        "resource_key": key,
        "version": version,
        "config": config if config is not None else {"nodes": ["n01"]},
        "dependencies": deps,
    }
    payload.update(extra)
    return ReleaseManifest(**payload)


def _dep(key: str, version: str = "1.0.0", **extra) -> ManifestDependency:
    """构造默认 model 资源的精确版本依赖（可追加兼容性约束）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ManifestDependency(
        resource_kind="model", resource_key=key, required_version=version, **extra
    )


def _publish(service: ReleaseService, manifest: ReleaseManifest, *, expires_at=None):
    """保存→验证→审批→发布并返回最终清单与绑定。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    saved = service.save(manifest)
    validated = service.validate(saved.manifest_id)
    approved = service.approve(validated.manifest_id, APPROVER, expires_at, NOW)
    binding = service.publish(approved.manifest_id, now=NOW)
    return service.get(approved.manifest_id), binding


@pytest.mark.parametrize("stage", ["publish", "resolve", "leaf"])
def test_transitive_approval_deadline(stage):
    """M04-EDGE：间接依赖到期后不再允许发布、新绑定或继续解析。

    到期前先完成整条闭包，推进可信时钟到审批到期点，不改动清单正文。
    """
    clock = FrozenClock(NOW)
    service = ReleaseService(clock=clock)
    _publish(service, _manifest(kind="model", key="leaf"), expires_at=NOW + timedelta(seconds=30))
    leaf = ManifestDependency(resource_kind="model", resource_key="leaf", required_version="1.0.0")
    _publish(service, _manifest(kind="model", key="middle", deps=(leaf,)))
    mid = ManifestDependency(resource_kind="model", resource_key="middle", required_version="1.0.0")
    doc = service.save(_manifest(deps=(mid,)))
    service.validate(doc.manifest_id)
    service.approve(doc.manifest_id, APPROVER, NOW + timedelta(hours=1))
    if stage != "publish":
        service.publish(doc.manifest_id)
        assert service.resolve_active(TENANT, "workflow", "main").manifest_id == doc.manifest_id
    clock.advance(30)
    with pytest.raises(ReleaseError) as expired:
        if stage == "publish":
            service.publish(doc.manifest_id)
        elif stage == "leaf":
            service.resolve_active(TENANT, "model", "leaf")
        else:
            service.resolve_active(TENANT, "workflow", "main")
    assert expired.value.code == ErrorCode.APPROVAL_REQUIRED
    if stage == "publish":
        assert service.get_active_binding(TENANT, "workflow", "main") is None


def _assert_closed(service: ReleaseService, manifest_id):
    """断言清单处于可解析的 PUBLISHED 且摘要/闭包自洽。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    manifest = service.get(manifest_id)
    assert manifest.state == ReleaseState.PUBLISHED
    assert manifest.content_digest == manifest.compute_digest()
    assert manifest.closure_digest == closure_digest(manifest.pinned_closure)
    return manifest


# ----------------------------------------------------------------------
# ConfigRevision 与 config schema
# ----------------------------------------------------------------------
def test_config_revision_full_lifecycle_and_resolve() -> None:
    """POS：schema 注册→revision 草稿→类型校验→审批→发布→resolve_config。

    验证 schema 绑定（id/version/digest）在验证时写入，审批 digest 与发布
    绑定一致，resolve 返回同一 revision。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    schema = service.register_config_schema(TENANT, _schema())
    assert schema.schema_ref() == "agent-config@1"
    rev = service.save_config_revision(
        ConfigRevision(
            tenant_id=TENANT,
            config_key="agent-default",
            revision=1,
            config={"name": "alpha", "steps": 2, "mode": "safe", "tags": ["x"], "ratio": 0.5},
        )
    )
    assert rev.state == ReleaseState.DRAFT
    assert rev.content_digest == rev.compute_digest()
    validated = service.validate_config_revision(rev.revision_id, "agent-config", "1")
    assert validated.state == ReleaseState.VALIDATED
    assert validated.schema_id == "agent-config"
    assert validated.schema_digest == schema.compute_digest()
    approved = service.approve_config_revision(validated.revision_id, APPROVER, None, NOW)
    binding = service.publish_config_revision(approved.revision_id, now=NOW)
    assert binding.revision_digest == approved.content_digest
    active = service.resolve_config(TENANT, "agent-default")
    assert active.revision_id == rev.revision_id
    assert active.state == ReleaseState.PUBLISHED


def test_config_schema_rejects_missing_wrong_type_extra_and_range() -> None:
    """NEG：缺失必填/类型错误/未知字段/枚举与范围越界均 MODEL_SCHEMA_INVALID。

    逐项独立断言且错误为带 retryable=false 与 correlation_id 的 ReleaseError。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    service.register_config_schema(TENANT, _schema())
    bad_configs = [
        {"name": "alpha", "steps": 1, "mode": "safe", "unknown": 1},
        {"steps": 2},
        {"name": "alpha", "steps": "two"},
        {"name": "alpha", "steps": True},
        {"name": "alpha", "steps": 9},
        {"name": "alpha", "steps": 1, "mode": "turbo"},
        {"name": "ALPHA", "steps": 1},
        {"name": "alpha", "steps": 1, "tags": [1]},
        {"name": "alpha", "steps": 1, "ratio": 1.5},
    ]
    for index, config in enumerate(bad_configs):
        rev = service.save_config_revision(
            ConfigRevision(tenant_id=TENANT, config_key="bad", revision=index + 1, config=config)
        )
        with pytest.raises(ReleaseError) as exc:
            service.validate_config_revision(
                rev.revision_id, "agent-config", "1", correlation_id=f"cfg-{index}"
            )
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
        assert exc.value.retryable is False
        assert exc.value.correlation_id == f"cfg-{index}"
        assert exc.value.to_problem()["correlation_id"] == f"cfg-{index}"
        assert service.get_config_revision(rev.revision_id).state == ReleaseState.DRAFT


def test_config_revision_cannot_approve_or_publish_unvalidated() -> None:
    """NEG：未验证/未审批的配置 revision 不得审批或发布。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    service.register_config_schema(TENANT, _schema())
    rev = service.save_config_revision(
        ConfigRevision(
            tenant_id=TENANT, config_key="k", revision=1, config={"name": "a", "steps": 1}
        )
    )
    with pytest.raises(ReleaseError) as exc:
        service.approve_config_revision(rev.revision_id, APPROVER, None, NOW)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    validated = service.validate_config_revision(rev.revision_id, "agent-config", "1")
    with pytest.raises(ReleaseError) as exc2:
        service.publish_config_revision(validated.revision_id, now=NOW)
    assert exc2.value.code == ErrorCode.APPROVAL_REQUIRED


def test_config_revision_expiry_digest_drift_and_reject_draft_upgrade() -> None:
    """NEG：过期审批拒绝；审批后配置内容漂移导致 digest 不一致拒绝发布。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    schema = _schema()
    service.register_config_schema(TENANT, schema)
    rev = service.save_config_revision(
        ConfigRevision(
            tenant_id=TENANT, config_key="k", revision=1, config={"name": "a", "steps": 1}
        )
    )
    validated = service.validate_config_revision(rev.revision_id, "agent-config", "1")
    expired = service.approve_config_revision(
        validated.revision_id, APPROVER, NOW - timedelta(seconds=1), NOW
    )
    with pytest.raises(ReleaseError) as exc:
        service.publish_config_revision(expired.revision_id, now=NOW)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc.value.message

    rev2 = service.save_config_revision(
        ConfigRevision(
            tenant_id=TENANT, config_key="k", revision=2, config={"name": "a", "steps": 2}
        )
    )
    validated2 = service.validate_config_revision(rev2.revision_id, "agent-config", "1")
    approved2 = service.approve_config_revision(validated2.revision_id, APPROVER, None, NOW)
    service._config_revisions[approved2.revision_id] = approved2.model_copy(
        update={"config": {"name": "a", "steps": 3}}
    )
    with pytest.raises(ReleaseError) as exc2:
        service.publish_config_revision(approved2.revision_id, now=NOW)
    assert exc2.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "不一致" in exc2.value.message


def test_config_revision_revoked_not_reused_and_realtime_block() -> None:
    """NEG：已撤销配置 revision 不可复用、resolve 立即 REVOKED、不可回滚恢复。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    service.register_config_schema(TENANT, _schema())
    rev = service.save_config_revision(
        ConfigRevision(
            tenant_id=TENANT, config_key="k", revision=1, config={"name": "a", "steps": 1}
        )
    )
    validated = service.validate_config_revision(rev.revision_id, "agent-config", "1")
    approved = service.approve_config_revision(validated.revision_id, APPROVER, None, NOW)
    service.publish_config_revision(approved.revision_id, now=NOW)
    service.revoke_config_revision(approved.revision_id)
    with pytest.raises(ReleaseError) as exc:
        service.resolve_config(TENANT, "k")
    assert exc.value.code == ErrorCode.REVOKED
    with pytest.raises(ReleaseError) as exc2:
        service.save_config_revision(
            ConfigRevision(
                tenant_id=TENANT, config_key="k", revision=1, config={"name": "a", "steps": 1}
            )
        )
    assert exc2.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc3:
        service.rollback_config(TENANT, "k", 1)
    assert exc3.value.code == ErrorCode.REVOKED


def test_config_schema_immutable_and_protected_whitelist_denied() -> None:
    """NEG：schema 同版本不可变；受保护字段进入覆盖白名单被 ACL_DENIED 拒绝。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    schema = _schema()
    first = service.register_config_schema(TENANT, schema)
    assert service.register_config_schema(TENANT, schema).compute_digest() == first.compute_digest()
    altered = schema.model_copy(update={"allow_extra_fields": True})
    with pytest.raises(ReleaseError) as exc:
        service.register_config_schema(TENANT, altered)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT

    protected_fields = (
        "budget",
        "permissions",
        "data_classification",
        "audit",
        "external_api",
        "version",
    )
    for protected in protected_fields:
        bad_schema = ConfigSchema(
            schema_id="s",
            version=protected,
            fields={protected: ConfigFieldSpec(type="string")},
            overridable_fields=(protected,),
        )
        with pytest.raises(ReleaseError) as exc2:
            service.register_config_schema(TENANT, bad_schema)
        assert exc2.value.code == ErrorCode.ACL_DENIED
        assert exc2.value.retryable is False


def test_local_override_whitelist_and_protected_fields_denied() -> None:
    """NEG：私有覆盖仅白名单字段可改；受保护字段/非白名单 ACL_DENIED。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    service.register_config_schema(TENANT, _schema())
    assert service.validate_local_overrides(
        TENANT, "agent-config", "1", {"name": "beta", "steps": 3}
    ) == {"name": "beta", "steps": 3}
    for overrides in (
        {"budget": 999},
        {"security": {"allow": True}},
        {"data_classification": "D0"},
        {"audit": "off"},
        {"external_api": "any"},
        {"version": "9.9.9"},
        {"tags": ["not-whitelisted"]},
    ):
        with pytest.raises(ReleaseError) as exc:
            service.validate_local_overrides(TENANT, "agent-config", "1", overrides)
        assert exc.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(ReleaseError) as exc2:
        service.validate_local_overrides(TENANT, "agent-config", "1", {"steps": "three"})
    assert exc2.value.code == ErrorCode.MODEL_SCHEMA_INVALID


# ----------------------------------------------------------------------
# 全传递依赖固定 / 兼容性
# ----------------------------------------------------------------------
def _build_chain(service: ReleaseService):
    """构建 provider←embed←workflow 三层依赖并返回已发布的三张清单。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service.register_config_schema(
        TENANT,
        ConfigSchema(
            schema_id="provider-api",
            version="1",
            fields={"service": ConfigFieldSpec(type="string", required=True)},
        ),
    )
    service.register_config_schema(
        TENANT,
        ConfigSchema(
            schema_id="embed-api",
            version="2",
            fields={"model": ConfigFieldSpec(type="string", required=True)},
        ),
    )
    provider = _manifest(
        kind="model",
        key="provider",
        version="1.0.0",
        config={"service": "p"},
        schema_ref="provider-api@1",
        capabilities=("raw-vectors",),
    )
    provider, _ = _publish(service, provider)
    embed = _manifest(
        kind="model",
        key="embed",
        version="1.0.0",
        config={"model": "e"},
        schema_ref="embed-api@2",
        capabilities=("embed",),
        dependencies=(
            ManifestDependency(
                resource_kind="model",
                resource_key="provider",
                required_version="1.0.0",
                compatible_major=1,
                required_schema="provider-api@1",
                required_capabilities=("raw-vectors",),
            ),
        ),
    )
    embed, _ = _publish(service, embed)
    workflow = _manifest(
        kind="workflow",
        key="wf",
        version="1.0.0",
        config={"nodes": ["a"]},
        required_capabilities=("embed",),
        dependencies=(
            ManifestDependency(
                resource_kind="model",
                resource_key="embed",
                required_version="1.0.0",
                compatible_major=1,
                required_schema="embed-api@2",
                required_capabilities=("embed",),
            ),
        ),
    )
    workflow, _ = _publish(service, workflow)
    return provider, embed, workflow


def test_transitive_dependencies_fully_pinned_with_hashes() -> None:
    """POS：发布固定全部传递依赖（含深层 provider）及内容摘要；解析可用。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    provider, embed, workflow = _build_chain(service)
    pinned = {(p.resource_kind, p.resource_key, p.version): p for p in workflow.pinned_closure}
    assert set(pinned) == {("model", "provider", "1.0.0"), ("model", "embed", "1.0.0")}
    assert pinned[("model", "provider", "1.0.0")].manifest_id == provider.manifest_id
    assert pinned[("model", "embed", "1.0.0")].manifest_id == embed.manifest_id
    assert pinned[("model", "provider", "1.0.0")].content_digest == provider.content_digest
    assert workflow.closure_digest == closure_digest(workflow.pinned_closure)
    assert workflow.content_digest == workflow.compute_digest()
    active = service.resolve_active(TENANT, "workflow", "wf")
    assert active.manifest_id == workflow.manifest_id


def test_missing_transitive_dependency_refused() -> None:
    """NEG：深层传递依赖缺失同样拒绝验证（不仅直接依赖）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    leaf, _ = _publish(service, _manifest(kind="model", key="leaf", version="1.0.0"))
    mid = _manifest(
        kind="model",
        key="mid",
        version="1.0.0",
        dependencies=(_dep("leaf"),),
    )
    mid, _ = _publish(service, mid)
    top = _manifest(deps=(_dep("mid"),))
    saved = service.save(top)
    # 模拟深层依赖行丢失（草稿父清单仍引用已发布的 mid→leaf 链）。
    service._manifests.pop(leaf.manifest_id)
    with pytest.raises(ReleaseError) as exc:
        service.validate(saved.manifest_id)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert "缺失" in exc.value.message
    assert "leaf" in exc.value.message


def test_unpublished_draft_dependency_refused() -> None:
    """NEG：依赖仍为 DRAFT（未验证/未发布）时拒绝验证父清单。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    dep = service.save(_manifest(kind="model", key="llm", version="1.0.0"))
    parent = service.save(_manifest(deps=(_dep("llm"),)))
    with pytest.raises(ReleaseError) as exc:
        service.validate(parent.manifest_id)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert "未发布" in exc.value.message
    assert service.get(dep.manifest_id).state == ReleaseState.DRAFT


def test_incompatible_major_schema_and_capability_refused() -> None:
    """NEG：已发布依赖的主版本/schema/能力任一不匹配都拒绝验证。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    service.register_config_schema(
        TENANT, ConfigSchema(schema_id="llm-api", version="2", allow_extra_fields=True)
    )
    dep = _manifest(
        kind="model",
        key="llm",
        version="2.1.0",
        schema_ref="llm-api@2",
        capabilities=("chat",),
    )
    dep, _ = _publish(service, dep)
    cases = [
        _dep("llm", "2.1.0", compatible_major=1),
        _dep("llm", "2.1.0", required_schema="llm-api@1"),
        _dep("llm", "2.1.0", required_capabilities=("tool-calling",)),
    ]
    for index, dependency in enumerate(cases):
        parent = service.save(_manifest(key=f"case-{index}", deps=(dependency,)))
        with pytest.raises(ReleaseError) as exc:
            service.validate(parent.manifest_id)
        assert exc.value.code == ErrorCode.VERSION_CONFLICT
    # 清单级 required_capabilities 没有任何依赖提供 → 拒绝。
    bad = service.save(
        _manifest(
            key="case-cap",
            dependencies=(_dep("llm", "2.1.0"),),
            required_capabilities=("embed",),
        )
    )
    with pytest.raises(ReleaseError) as exc2:
        service.validate(bad.manifest_id)
    assert "能力" in exc2.value.message
    _ = dep


def test_revoked_dependency_refused_at_validation_publish_and_resolve() -> None:
    """NEG：依赖在验证前/审批后/活跃解析时被撤销都必须立即拒绝。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    dep, _ = _publish(service, _manifest(kind="model", key="llm", version="1.0.0"))
    # 1) 验证前已撤销。
    parent1 = service.save(
        _manifest(
            key="p1",
            deps=(_dep("llm"),),
        )
    )
    service.revoke(dep.manifest_id)
    with pytest.raises(ReleaseError) as exc:
        service.validate(parent1.manifest_id)
    assert exc.value.code == ErrorCode.REVOKED
    assert "撤销" in exc.value.message

    # 2) 审批后、发布前依赖被撤销（发布前重解析拒绝）。
    dep2, _ = _publish(service, _manifest(kind="model", key="llm2", version="1.0.0"))
    parent2 = service.save(
        _manifest(
            key="p2",
            deps=(_dep("llm2"),),
        )
    )
    validated = service.validate(parent2.manifest_id)
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    service.revoke(dep2.manifest_id)
    with pytest.raises(ReleaseError) as exc2:
        service.publish(approved.manifest_id, now=NOW)
    assert exc2.value.code == ErrorCode.REVOKED

    # 3) 活跃解析时深层依赖被撤销 → 实时 REVOKED（不等下次发布）。
    service2 = ReleaseService(clock=FrozenClock(NOW))
    provider, _embed, _workflow = _build_chain(service2)
    service2.revoke(provider.manifest_id)
    with pytest.raises(ReleaseError) as exc3:
        service2.resolve_active(TENANT, "workflow", "wf")
    assert exc3.value.code == ErrorCode.REVOKED
    assert "撤销" in exc3.value.message


def test_revoked_version_never_reused() -> None:
    """NEG：撤销后的版本不可再次登记（版本身份不可变，防撤销复用）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    manifest, _ = _publish(service, _manifest())
    service.revoke(manifest.manifest_id)
    with pytest.raises(ReleaseError) as exc:
        service.save(_manifest())
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert "不可复用" in exc.value.message
    with pytest.raises(ReleaseError) as exc2:
        service.rollback(TENANT, "workflow", "main", "1.0.0")
    assert exc2.value.code == ErrorCode.REVOKED
    assert service.get(manifest.manifest_id).state == ReleaseState.REVOKED


def test_expected_major_and_approval_drift_expiry_and_suspend() -> None:
    """NEG：expected_major 不符拒绝；过期审批拒绝；暂停后解析与回滚均拒绝。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    saved = service.save(_manifest(version="2.0.0"))
    with pytest.raises(ReleaseError) as exc:
        service.validate(saved.manifest_id, expected_major=1)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    validated = service.validate(saved.manifest_id, expected_major=2)
    approved = service.approve(validated.manifest_id, APPROVER, NOW - timedelta(minutes=1), NOW)
    with pytest.raises(ReleaseError) as exc2:
        service.publish(approved.manifest_id, now=NOW)
    assert exc2.value.code == ErrorCode.APPROVAL_REQUIRED
    assert "过期" in exc2.value.message

    manifest, _ = _publish(service, _manifest(key="other", version="1.0.0"))
    service.suspend(manifest.manifest_id)
    with pytest.raises(ReleaseError) as exc3:
        service.resolve_active(TENANT, "workflow", "other")
    assert exc3.value.code == ErrorCode.VERSION_CONFLICT
    assert "暂停" in exc3.value.message
    with pytest.raises(ReleaseError):
        service.rollback(TENANT, "workflow", "other", "1.0.0")
    resumed = service.resume(manifest.manifest_id)
    assert resumed.state == ReleaseState.PUBLISHED
    assert service.resolve_active(TENANT, "workflow", "other").manifest_id == manifest.manifest_id


def test_typed_error_carries_retryable_and_correlation_id() -> None:
    """合同：ReleaseError 保留 DomainError 字段并补齐 correlation_id/details。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    saved = service.save(_manifest())
    service.validate(saved.manifest_id)
    with pytest.raises(ReleaseError) as exc:
        service.publish(saved.manifest_id, correlation_id="trace-wp018")
    err = exc.value
    assert isinstance(err, DomainError)
    assert err.code == ErrorCode.APPROVAL_REQUIRED
    assert err.retryable is False
    assert err.correlation_id == "trace-wp018"
    problem = err.to_problem()
    assert problem["code"] == "APPROVAL_REQUIRED"
    assert problem["retryable"] is False
    assert problem["correlation_id"] == "trace-wp018"
    assert any(
        d.model_dump()["type"] == "correlation_id" and d.message == "trace-wp018"
        for d in err.details
    )


def test_rollback_cas_and_only_published_target() -> None:
    """NEG：回滚目标必须 PUBLISHED；携带过期 expected_row_version 拒绝覆盖。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    v1, binding1 = _publish(service, _manifest(version="1.0.0"))
    draft = service.save(_manifest(version="2.0.0"))
    with pytest.raises(ReleaseError) as exc:
        service.rollback(TENANT, "workflow", "main", "2.0.0")
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(ReleaseError) as exc2:
        service.rollback(TENANT, "workflow", "main", "1.0.0", expected_row_version=99)
    assert exc2.value.code == ErrorCode.STALE_FENCE
    current = service.get_active_binding(TENANT, "workflow", "main")
    assert current is not None and current.row_version == binding1.row_version
    rolled = service.rollback(
        TENANT, "workflow", "main", "1.0.0", expected_row_version=binding1.row_version
    )
    assert rolled.manifest_id == v1.manifest_id
    assert rolled.row_version == binding1.row_version + 1
    _ = draft


def test_manifest_validate_with_config_schema_and_required_capabilities() -> None:
    """POS/NEG：manifest.validate 接入已注册 schema 的类型/必填与能力校验。

    未注册 schema、缺失必填字段、缺少 schema 所需能力分别以冻结错误码拒绝。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    schema = _schema().model_copy(update={"required_capabilities": ("chat",)})
    service.register_config_schema(TENANT, schema)
    good = service.save(_manifest(config={"name": "alpha", "steps": 2}, capabilities=("chat",)))
    validated = service.validate(good.manifest_id, schema=schema)
    assert validated.state == ReleaseState.VALIDATED
    bad_config = service.save(_manifest(key="bad", config={"name": "alpha"}))
    with pytest.raises(ReleaseError) as exc:
        service.validate(bad_config.manifest_id, schema=schema)
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    no_cap = service.save(_manifest(key="nocap", config={"name": "alpha", "steps": 2}))
    with pytest.raises(ReleaseError) as exc2:
        service.validate(no_cap.manifest_id, schema=schema)
    assert exc2.value.code == ErrorCode.VERSION_CONFLICT
    assert "能力" in exc2.value.message
    unregistered = schema.model_copy(update={"version": "2"})
    with pytest.raises(ReleaseError) as exc3:
        service.validate(good.manifest_id, schema=unregistered)
    assert exc3.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_apply_local_overrides_merges_whitelist_and_rejects_protected() -> None:
    """POS/NEG：私有覆盖仅白名单合并生效；受保护字段拒绝且不改基线配置。

    合并结果重新通过 schema 校验；基线配置对象保持不被修改。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    service.register_config_schema(TENANT, _schema())
    base = {"name": "alpha", "steps": 2, "mode": "safe"}
    merged = service.apply_local_overrides(
        TENANT, "agent-config", "1", base, {"name": "beta", "steps": 3}
    )
    assert merged == {"name": "beta", "steps": 3, "mode": "safe"}
    assert base == {"name": "alpha", "steps": 2, "mode": "safe"}
    with pytest.raises(ReleaseError) as exc:
        service.apply_local_overrides(TENANT, "agent-config", "1", base, {"budget": 100000})
    assert exc.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(ReleaseError) as exc2:
        service.apply_local_overrides(TENANT, "agent-config", "1", base, {"tags": ["x"]})
    assert exc2.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(ReleaseError) as exc3:
        service.apply_local_overrides(TENANT, "agent-config", "1", {"name": "alpha"}, {})
    assert exc3.value.code == ErrorCode.MODEL_SCHEMA_INVALID
