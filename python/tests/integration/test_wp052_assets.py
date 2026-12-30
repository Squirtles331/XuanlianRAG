"""WP-052 专用 PG 的资产、清单、依赖和逐项权限。

使用授权逻辑夹具验证 M04 和目录关联，不表示真实专业方法已经获批。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets.contracts import (
    AppendAsset,
    BindBundle,
    BundleSpec,
    Content,
    RegisterAsset,
    ReleaseAsset,
)
from industrial_ai.industry.assets.service import AssetCatalog, AssetPorts
from tests.integration.test_wp019_registry import fx as fx

pytestmark = pytest.mark.integration


def publish(fx, registry, key, refs=()):
    """通过真实目录及发布机制创建虚构发布。

    明确独立设置项目、草稿和来源授权。
    """
    definition = RegisterAsset(kind="I01", asset_key=key, scope_kind="project", scope_id=fx.project)
    asset = registry.create(definition, key)
    assert registry.create(definition, key) == asset
    fx.grant(asset.asset_id)
    content = Content(
        source_ref=uuid4(),
        source_version="1",
        card_ref=uuid4(),
        card_digest="a" * 64,
        valid_from=datetime.now(UTC) - timedelta(days=1),
        valid_to=fx.expiry,
        dependencies=refs,
    )
    fx.grant(content.source_ref)
    fx.grant(content.card_ref)
    data = AppendAsset(expected_revision=1, content=content)
    rev = registry.append(asset.asset_id, data, key)
    assert rev == registry.append(asset.asset_id, data, key)
    with pytest.raises(DomainError):
        registry.append(asset.asset_id, data, key + "stale")
    template = registry.validate(asset.asset_id, rev.revision_id)
    manifest = fx.manifest(template.model_dump(mode="json"))
    return registry.publish(
        asset.asset_id, ReleaseAsset(revision_id=rev.revision_id, manifest_id=manifest), key
    )


def test_published_dependency_and_revoke(fx) -> None:
    """TC-052-INTEGRATION-1 发布关联不得越过依赖撤权。

    两个业务资源使用同一企业项目，任一原始来源撤权即阻断当前订阅。
    """
    service = AssetCatalog(
        fx.engine,
        fx.access,
        AssetPorts(
            fx.m04,
            lambda c, a, r, op: r.scope_id == a.project_id,
            lambda *_: False,
            lambda c, a, r: r.kind == "I01",
        ),
    )
    base = publish(fx, service, "base")
    child = publish(fx, service, "child", (base.revision_id,))
    spec = BundleSpec(bundle_key="terms", version=1, revisions=(child.revision_id,))
    manifest = fx.manifest(service.validate_bundle(spec).model_dump(mode="json"))
    result = service.bind_bundle(BindBundle(spec=spec, manifest_id=manifest), "bundle")
    fx.grant(result.bundle_id)
    with fx.engine.begin() as conn:
        assert service.bundle(conn, result.bundle_id) == result
    fx.remove(base.content.source_ref)
    with pytest.raises(DomainError) as exc, fx.engine.begin() as conn:
        service.bundle(conn, result.bundle_id)
    assert exc.value.code == ErrorCode.ACL_DENIED
