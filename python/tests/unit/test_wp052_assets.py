"""WP-052 资产目录及版本范围离线反例。

仅验证结构、依赖和作用域，审批由独立数据库轨核对。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError
from industrial_ai.industry.assets.contracts import (
    Asset,
    AssetRevision,
    BundleSpec,
    Content,
    RegisterAsset,
    Resource,
    bundle_template,
    check_override,
    revision_digest,
)


def revision() -> AssetRevision:
    """为虚构的术语生成独立版本。

    不对应真实企业或审批。
    """
    asset = Asset(
        asset_id=uuid4(),
        tenant_id=uuid4(),
        project_id=uuid4(),
        row_version=1,
        kind="I01",
        scope_kind="industry",
        scope_id=uuid4(),
        asset_key="term",
    )
    body = Content(
        source_ref=uuid4(),
        source_version="1",
        card_ref=uuid4(),
        card_digest="a" * 64,
        valid_from=datetime.now(UTC),
        valid_to=datetime.now(UTC) + timedelta(hours=2),
    )
    return AssetRevision(
        asset=asset,
        revision_id=uuid4(),
        version=1,
        content=body,
        digest=revision_digest(asset, 1, body),
        manifest_id=uuid4(),
    )


def test_bundle_and_duplicate_keys() -> None:
    """同一术语即使来自不同范围，也不能依赖加入顺序替换。

    另一类的同名对象可独立绑定。
    """
    first, second = revision(), revision()
    spec = BundleSpec(bundle_key="private", version=1, revisions=(first.revision_id,))
    assert bundle_template(spec, (first,)).dependencies[0].resource_key == str(first.asset_id)
    with pytest.raises(DomainError):
        bundle_template(spec, (first.model_copy(update={"manifest_id": None}),))
    with pytest.raises(DomainError):
        bundle_template(
            spec.model_copy(update={"revisions": (first.revision_id, second.revision_id)}),
            (first, second),
        )


def test_explicit_scope_and_digest() -> None:
    """同层、跨租户和其他语义键均不能覆盖。

    管理行版本递增不改变原始审批摘要。
    """
    item = revision()
    original = item.asset
    body = item.content.model_copy(
        update={"dependencies": (item.revision_id,), "overrides": item.revision_id}
    )
    child = original.model_copy(update={"scope_kind": "project"})
    check_override(child, body, item)
    for diff in ({"scope_kind": "industry"}, {"tenant_id": uuid4()}, {"asset_key": "other"}):
        with pytest.raises(DomainError):
            check_override(child.model_copy(update=diff), body, item)
    assert (
        revision_digest(original.model_copy(update={"row_version": 3}), 1, item.content)
        == item.digest
    )
    assert revision_digest(child, 1, item.content) != item.digest


def test_no_implicit_overrides_or_floating_refs() -> None:
    """缺少依赖边和浮动版本都在发布前拒绝。

    禁止通过无效时间段登记永不过期的资产。
    """
    body = revision().content
    with pytest.raises(ValidationError):
        Content.model_validate(body.model_copy(update={"overrides": uuid4()}))
    with pytest.raises(ValidationError):
        Resource(kind="skill", resource_key="example", version="latest")
    with pytest.raises(ValidationError):
        Content.model_validate(body.model_copy(update={"valid_to": body.valid_from}))


@pytest.mark.parametrize("kind", [f"I{number:02d}" for number in range(1, 13)])
def test_asset_kinds_and_fixed_identity(kind) -> None:
    """TC-052-POS 目录覆盖十二类且批准摘要绑定归属、来源和卡片。

    任何引用的增改都应触发新摘要，不能沿用原始签核。
    """
    item = revision()
    asset = Asset.model_validate(item.asset.model_copy(update={"kind": kind}))
    checksum = revision_digest(asset, 1, item.content)
    assert asset.kind == kind
    assert checksum != revision_digest(
        asset.model_copy(update={"scope_id": uuid4()}), 1, item.content
    )
    assert checksum != revision_digest(asset, 2, item.content)
    for diff in (
        {"source_ref": uuid4()},
        {"source_version": "2"},
        {"card_ref": uuid4()},
        {"card_digest": "b" * 64},
        {"dependencies": (uuid4(),)},
    ):
        assert checksum != revision_digest(asset, 1, item.content.model_copy(update=diff))


@pytest.mark.parametrize("extra", [{"kind": "I13"}, {"run_state": "finished"}, {"approved": True}])
def test_registration_rejects_runtime_and_approval(extra) -> None:
    """TC-052-NEG 目录不接管运行状态和发布批准。

    未定义类型与试图通过登记提交的运行或审批字段统一拒绝。
    """
    command = dict(kind="I01", asset_key="terms", scope_kind="public", scope_id=uuid4())
    with pytest.raises(ValidationError):
        RegisterAsset.model_validate(command | extra)
