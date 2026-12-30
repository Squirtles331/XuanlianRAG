"""WP-052 专用 PG 的资产、清单、依赖和逐项权限。

使用授权逻辑夹具验证 M04 和目录关联，不表示真实专业方法已经获批。
"""

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from industrial_ai.bootstrap.app import create_app
from industrial_ai.bootstrap.settings import Settings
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
from industrial_ai.platform.releases.governed import GovernedReleases
from tests.integration.test_wp019_registry import _RegistryFixture
from tests.integration.test_wp019_registry import fx as fx

pytestmark = pytest.mark.integration


def test_asset_entry_uses_current_project_and_object_acl(fx):
    """验证应用内资产路由按身份和原始作用域授权。

    创建定义不自动开放读取权限，目录不会产生新的审批权。
    """
    settings = Settings(
        _env_file=None, environment="test", database_url=os.environ["INDUSTRIAL_TEST_PG_URL"]
    )

    def ports(engine, access):
        """仅允许指定项目的定义登记。

        禁止夹具在目录入口直接签发专业审批。
        """
        return AssetPorts(
            GovernedReleases(engine, access),
            lambda c, a, r, op: r.scope_id == a.project_id,
            lambda *args: False,
            lambda *args: False,
        )

    app = create_app(settings, agent_access=fx.authenticate, asset_ports=ports)
    with TestClient(app, headers={"Authorization": "Bearer " + fx.jti}) as client:
        target = "/api/v1/industrial-assets"
        payload = RegisterAsset(
            kind="I01", asset_key="testterm", scope_kind="project", scope_id=fx.project
        ).model_dump(mode="json")
        headers = {"Idempotency-Key": "create-asset"}
        result = client.post(target, json=payload, headers=headers)
        assert result.status_code == 201
        assert client.get(target).json() == []
        asset = result.json()["asset_id"]
        fx.grant(asset)
        assert client.get(target).json()[0]["asset_id"] == asset
        assert client.get("/api/v1/asset-bundles").json() == []
        fx.remove(fx.project)
        assert client.post(target, json=payload, headers=headers).status_code == 403


def catalog(fx, *, allowed=None, review=None):
    """绑定同一身份的 M04 与目录端口。

    只给本租户公共层和本项目的虚构资产开放范围。
    """
    return AssetCatalog(
        fx.engine,
        fx.access,
        AssetPorts(
            fx.m04,
            lambda c, a, r, op: r.scope_id in (a.project_id, fx.tenant),
            allowed or (lambda *_: False),
            review or (lambda c, a, r: r.kind == "I01"),
        ),
    )


def draft(fx, registry, key, refs=(), *, public=False, overrides=None):
    """通过真实目录创建虚构草稿。

    明确独立设置项目、草稿和来源授权。
    """
    definition = RegisterAsset(
        kind="I01",
        asset_key=key,
        scope_kind="public" if public else "project",
        scope_id=fx.tenant if public else fx.project,
    )
    key = definition.scope_kind + "-" + key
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
        overrides=overrides,
    )
    fx.grant(content.source_ref)
    fx.grant(content.card_ref)
    data = AppendAsset(expected_revision=1, content=content)
    rev = registry.append(asset.asset_id, data, key)
    assert rev == registry.append(asset.asset_id, data, key)
    with pytest.raises(DomainError) as exc:
        registry.append(asset.asset_id, data, key + "stale")
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    return rev


def publish(fx, registry, key, refs=(), **options):
    """使用 M04 独立审批并绑定固定清单。

    公共层和项目层同名定义各自使用独立幂等键。
    """
    rev = draft(fx, registry, key, refs, **options)
    template = registry.validate(rev.asset_id, rev.revision_id)
    manifest = fx.manifest(template.model_dump(mode="json"))
    return registry.publish(
        rev.asset_id,
        ReleaseAsset(revision_id=rev.revision_id, manifest_id=manifest),
        rev.asset.scope_kind + "-" + key,
    )


def test_published_dependency_and_revoke(fx) -> None:
    """TC-052-INTEGRATION-1 发布关联不得越过依赖撤权。

    两个业务资源使用同一企业项目，任一原始来源撤权即阻断当前订阅。
    """
    service = catalog(fx)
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


@pytest.mark.security
def test_public_scope_is_tenant_bound(fx) -> None:
    """TC-052-NEG 公共定义仍只允许在登记租户内读取。

    其他租户即使登记相同编号的 ACL 也不能读取或枚举原定义。
    """
    item = publish(fx, catalog(fx), "shared", public=True)
    foreign = _RegistryFixture(fx.engine)
    for ref in (item.asset_id, item.content.source_ref, item.content.card_ref, item.manifest_id):
        foreign.grant(ref)
    service = catalog(foreign)
    assert service.page(bundles=False, cursor=None, limit=5) == []
    with pytest.raises(DomainError) as exc, fx.engine.begin() as conn:
        service.resolve(conn, item.revision_id)
    assert exc.value.code == ErrorCode.ACL_DENIED


@pytest.mark.security
def test_draft_and_mismatched_approval(fx) -> None:
    """TC-052-NEG 禁止引用草稿、套用其他资产的批准或沿用撤签结果。

    拒绝绑定后原草稿仍须可验证，防止失败的事务写入发布标志。
    """
    service = catalog(fx)
    approved = publish(fx, service, "approved")
    item = draft(fx, service, "unapproved")
    with pytest.raises(DomainError) as exc:
        service.publish(
            item.asset_id,
            ReleaseAsset(revision_id=item.revision_id, manifest_id=approved.manifest_id),
            "wrong-release",
        )
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
    with pytest.raises(DomainError) as exc, fx.engine.begin() as conn:
        service.resolve(conn, item.revision_id)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
    assert service.validate(item.asset_id, item.revision_id).resource_key == str(item.asset_id)
    with pytest.raises(DomainError) as exc, fx.engine.begin() as conn:
        catalog(fx, review=lambda *_: False).resolve(conn, approved.revision_id)
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED


@pytest.mark.security
def test_override_revoked_before_resolve_and_replay(fx) -> None:
    """TC-052-NEG 已发布的下层覆盖不固化白名单权限。

    正常读取和原幂等键重放都应复核当前许可。
    """
    base = publish(fx, catalog(fx), "term", public=True)
    service = catalog(fx, allowed=lambda c, a, r, original: original == base)
    child = publish(fx, service, "term", (base.revision_id,), overrides=base.revision_id)
    with fx.engine.begin() as conn:
        assert service.resolve(conn, child.revision_id) == child
    restricted = catalog(fx)
    with pytest.raises(DomainError) as exc, fx.engine.begin() as conn:
        restricted.resolve(conn, child.revision_id)
    assert exc.value.code == ErrorCode.ACL_DENIED
    with pytest.raises(DomainError) as exc:
        restricted.append(
            child.asset_id,
            AppendAsset(expected_revision=1, content=child.content),
            "project-term",
        )
    assert exc.value.code == ErrorCode.ACL_DENIED


@pytest.mark.security
@pytest.mark.parametrize("operation", ["resolve", "validate", "validate_bundle", "bind_bundle"])
def test_dependency_revoked_during_review(fx, operation) -> None:
    """TC-052-INTEGRATION-1 读取依赖后、上层审核期间并发撤权。

    用第二个真实事务插入较新策略，既有授权行上的共享锁不会阻止策略生效。
    """
    service = catalog(fx)
    base = publish(fx, service, "base")
    child = publish(fx, service, "child", (base.revision_id,))
    spec = BundleSpec(bundle_key="package", version=1, revisions=(child.revision_id,))
    manifest = fx.manifest(service.validate_bundle(spec).model_dump(mode="json"))
    revoked = []

    def revoke_on_review(conn, access, revision):
        """在业务端口调用的确定时点提交更高版本的拒绝策略。

        只更新当前夹具中的依赖来源，不影响项目或清单权限。
        """
        if revision.revision_id == child.revision_id and not revoked:
            with fx.engine.begin() as separate:
                separate.execute(
                    text(
                        "INSERT INTO resource_acl(id,tenant_id,project_id,resource_id,"
                        "subject_id,actions,policy_revision) VALUES (:id,:t,:p,:r,:a,'[]',2)"
                    ),
                    dict(
                        id=uuid4(), t=fx.tenant, p=fx.project, r=base.content.source_ref, a=fx.actor
                    ),
                )
            revoked.append(base.content.source_ref)
        return True

    restricted = catalog(fx, review=revoke_on_review)
    with pytest.raises(DomainError) as exc:
        if operation == "validate":
            restricted.validate(child.asset_id, child.revision_id)
        elif operation == "validate_bundle":
            restricted.validate_bundle(spec)
        elif operation == "bind_bundle":
            restricted.bind_bundle(BindBundle(spec=spec, manifest_id=manifest), "blocked")
        else:
            with fx.engine.begin() as conn:
                restricted.resolve(conn, child.revision_id)
    assert revoked == [base.content.source_ref]
    assert exc.value.code == ErrorCode.ACL_DENIED
    with fx.engine.begin() as conn:
        assert not conn.scalar(
            text("SELECT count(*) FROM asset_bundle WHERE tenant_id=:tenant"),
            {"tenant": fx.tenant},
        )
