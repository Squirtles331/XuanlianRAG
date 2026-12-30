"""S02/WP-018 联合发布测试：生命周期/依赖/审批/CAS/回滚/撤销（离线轨）。

归属: tests/unit/test_releases.py；分层契约见 specs/02 与 specs/contracts。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError
from industrial_ai.platform.releases import (
    ManifestDependency,
    ReleaseManifest,
    ReleaseService,
    ReleaseState,
)

pytestmark = pytest.mark.unit

TENANT = uuid4()
APPROVER = uuid4()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _manifest(kind="workflow", key="main", version="1.0.0", deps=(), config=None):
    """构造清单基线。"""
    return ReleaseManifest(
        tenant_id=TENANT,
        resource_kind=kind,
        resource_key=key,
        version=version,
        config=config or {"nodes": ["n01"]},
        dependencies=tuple(deps),
    )


def _service_with_validated(manifest):
    """保存+验证清单的便捷服务。"""
    service = ReleaseService(clock=FrozenClock(NOW))
    saved = service.save(manifest)
    return service, service.validate(saved.manifest_id)


def test_full_lifecycle_publish_and_resolve() -> None:
    """POS：验证→审批→发布→活跃解析全链通过（digest 固定）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, validated = _service_with_validated(_manifest())
    approved = service.approve(validated.manifest_id, APPROVER, NOW + timedelta(hours=1), NOW)
    binding = service.publish(approved.manifest_id, now=NOW)
    assert binding.manifest_digest == approved.content_digest
    active = service.resolve_active(TENANT, "workflow", "main")
    assert active.manifest_id == approved.manifest_id


def test_publish_without_validation_refused() -> None:
    """NEG：未经验证不能审批/发布（未通过验证不能发布）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    saved = service.save(_manifest())
    with pytest.raises(DomainError):
        service.approve(saved.manifest_id, APPROVER, None, NOW)
    with pytest.raises(DomainError):
        service.publish(saved.manifest_id, now=NOW)


def test_publish_without_approval_refused() -> None:
    """NEG：已验证未审批不能发布。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, validated = _service_with_validated(_manifest())
    with pytest.raises(DomainError) as exc:
        service.publish(validated.manifest_id, now=NOW)
    assert exc.value.code.value == "APPROVAL_REQUIRED"


def test_expired_approval_refused() -> None:
    """NEG：过期审批拒绝发布。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, validated = _service_with_validated(_manifest())
    approved = service.approve(validated.manifest_id, APPROVER, NOW - timedelta(minutes=1), NOW)
    with pytest.raises(DomainError) as exc:
        service.publish(approved.manifest_id, now=NOW)
    assert "过期" in exc.value.message


def test_approval_digest_drift_refused() -> None:
    """NEG：审批后内容变更 → digest 漂移拒绝发布。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, validated = _service_with_validated(_manifest())
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    drifted = approved.model_copy(update={"config": {"nodes": ["n99"]}})
    service._manifests[approved.manifest_id] = drifted
    with pytest.raises(DomainError) as exc:
        service.publish(approved.manifest_id, now=NOW)
    assert exc.value.code.value == "APPROVAL_REQUIRED"
    assert "不一致" in exc.value.message


def test_missing_dependency_refused() -> None:
    """NEG：缺失依赖拒绝验证（发布链 fail-fast）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    saved = service.save(
        _manifest(
            deps=(
                ManifestDependency(
                    resource_kind="model",
                    resource_key="main-llm",
                    required_version="2.0.0",
                ),
            ),
        )
    )
    with pytest.raises(DomainError) as exc:
        service.validate(saved.manifest_id)
    assert "缺失" in exc.value.message


def test_circular_dependency_refused() -> None:
    """NEG：依赖循环拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    a = service.save(
        _manifest(
            kind="model",
            key="a",
            version="1.0.0",
            deps=(
                ManifestDependency(
                    resource_kind="model", resource_key="b", required_version="1.0.0"
                ),
            ),
        )
    )
    b = service.save(
        _manifest(
            kind="model",
            key="b",
            version="1.0.0",
            deps=(
                ManifestDependency(
                    resource_kind="model", resource_key="a", required_version="1.0.0"
                ),
            ),
        )
    )
    with pytest.raises(DomainError) as exc:
        service.validate(a.manifest_id)
    assert "循环" in exc.value.message
    _ = b


def test_incompatible_major_refused() -> None:
    """NEG：依赖主版本不兼容拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    dep = service.save(_manifest(kind="model", key="llm", version="2.1.0"))
    manifest = _manifest(
        deps=(
            ManifestDependency(
                resource_kind="model",
                resource_key="llm",
                required_version="2.1.0",
                compatible_major=1,
            ),
        )
    )
    saved = service.save(manifest)
    with pytest.raises(DomainError):
        service.validate(saved.manifest_id)
    _ = dep


def test_revoked_dependency_refused_at_publish() -> None:
    """NEG：审批后依赖被撤销 → 发布前重解析拒绝（安全停用实时生效）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    dep = service.save(_manifest(kind="model", key="llm", version="1.0.0"))
    service.validate(dep.manifest_id)
    service.approve(dep.manifest_id, APPROVER, None, NOW)
    service.publish(dep.manifest_id, now=NOW)
    manifest = _manifest(
        deps=(
            ManifestDependency(resource_kind="model", resource_key="llm", required_version="1.0.0"),
        )
    )
    saved = service.save(manifest)
    validated = service.validate(saved.manifest_id)
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    service.revoke(dep.manifest_id)
    with pytest.raises(DomainError) as exc:
        service.publish(approved.manifest_id, now=NOW)
    assert "撤销" in exc.value.message


def test_binding_cas_conflict_detected() -> None:
    """NEG：并发绑定 CAS fence 失效拒绝覆盖（v1 已发布后 v2 携过期 fence）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, validated = _service_with_validated(_manifest(version="1.0.0"))
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    service.publish(approved.manifest_id, now=NOW)
    saved_v2 = service.save(_manifest(version="2.0.0"))
    validated_v2 = service.validate(saved_v2.manifest_id)
    approved_v2 = service.approve(validated_v2.manifest_id, APPROVER, None, NOW)
    with pytest.raises(DomainError) as exc:
        service.publish(approved_v2.manifest_id, expected_row_version=99, now=NOW)
    assert exc.value.code.value == "STALE_FENCE"


def test_rollback_only_to_published_version() -> None:
    """NEG：回滚目标必须为合法已发布版本。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, validated = _service_with_validated(_manifest(version="1.0.0"))
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    service.publish(approved.manifest_id, now=NOW)
    draft = service.save(_manifest(version="2.0.0"))
    with pytest.raises(DomainError):
        service.rollback(TENANT, "workflow", "main", "2.0.0")
    binding = service.rollback(TENANT, "workflow", "main", "1.0.0")
    assert binding.manifest_id == approved.manifest_id
    _ = draft


def test_revoked_active_version_fails_resolution() -> None:
    """POS：安全停用实时生效——撤销后活跃引用立即失败（不因固定版本恢复）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service, validated = _service_with_validated(_manifest())
    approved = service.approve(validated.manifest_id, APPROVER, None, NOW)
    service.publish(approved.manifest_id, now=NOW)
    service.revoke(approved.manifest_id)
    with pytest.raises(DomainError) as exc:
        service.resolve_active(TENANT, "workflow", "main")
    assert exc.value.code.value == "REVOKED"


def test_schema_missing_field_refused() -> None:
    """NEG：配置缺失必需 schema 字段拒绝验证。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    saved = service.save(_manifest(config={"other": 1}))
    with pytest.raises(DomainError):
        service.validate(saved.manifest_id, schema_fields={"nodes"})


def test_duplicate_version_refused() -> None:
    """NEG：同键同版本重复登记拒绝（版本唯一）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    service.save(_manifest())
    with pytest.raises(DomainError) as exc:
        service.save(_manifest())
    assert exc.value.code.value == "VERSION_CONFLICT"
    _ = ReleaseState.DRAFT
