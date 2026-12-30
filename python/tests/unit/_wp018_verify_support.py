"""DS-0043 STEP-036 WP-018 独立验证共享辅助（A16 自写）。

本模块仅服务 DS-0043 独立验证测试：不复用 A13 的测试夹具或断言；
租户/清单键/版本取值由 A16 独立选定，期望值来自冻结规格 M04 与
specs/contracts/05 的联合发布语义。离线轨不触网、不依赖外部服务。
"""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from industrial_ai.platform.releases import (
    ActiveBinding,
    ConfigFieldSpec,
    ConfigRevision,
    ConfigSchema,
    ManifestDependency,
    ReleaseManifest,
    ReleaseService,
)

# 独立验证专用固定时刻（UTC，带时区），避免依赖真实系统时钟。
VERIFY_NOW = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
# 独立验证专用审批人（固定 UUID，由 A16 选定，不对应任何真实主体）。
VERIFY_APPROVER = UUID("a16a16a1-6000-4000-8000-000000000036")


def make_tenant() -> UUID:
    """生成一个全新的独立验证租户标识。

    返回:
        UUID: 每次调用都不同的租户主键，用于隔离用例数据。
    """
    return uuid4()


def make_schema(*, with_capabilities: bool = False) -> ConfigSchema:
    """构造独立验证用的配置 schema（类型/枚举/范围/数组/对象全覆盖）。

    参数:
        with_capabilities: 是否在 schema 上声明所需能力。
    返回:
        ConfigSchema: 未注册的 schema 定义（由调用方显式注册）。
    """
    extra = {"required_capabilities": ("verify-config-v1",)} if with_capabilities else {}
    return ConfigSchema(
        schema_id="a16-verify-agent-config",
        version="1",
        fields={
            "display_name": ConfigFieldSpec(
                type="string", required=True, pattern=r"[A-Za-z][A-Za-z0-9 _-]{0,31}"
            ),
            "max_steps": ConfigFieldSpec(type="integer", required=True, minimum=1, maximum=12),
            "mode": ConfigFieldSpec(type="string", enum=("strict", "balanced")),
            "threshold": ConfigFieldSpec(type="number", minimum=0.0, maximum=1.0),
            "labels": ConfigFieldSpec(type="array", items_type="string"),
            "nested": ConfigFieldSpec(type="object"),
            "trace": ConfigFieldSpec(type="boolean"),
        },
        overridable_fields=("display_name", "max_steps", "mode"),
        **extra,
    )


def make_open_schema(schema_id: str, version: str) -> ConfigSchema:
    """构造仅用于 schema_ref 绑定的最小宽松 schema（无必填字段、允许额外字段）。

    参数:
        schema_id: schema 标识（不含 @version）。
        version: schema 版本。
    返回:
        ConfigSchema: 可注册的宽松 schema；配置仍会经过递归受保护语义键检查。
    """
    return ConfigSchema(schema_id=schema_id, version=version, fields={}, allow_extra_fields=True)


def make_config_revision(
    tenant: UUID,
    *,
    revision: int = 1,
    config_key: str = "verify-config",
    config: dict | None = None,
) -> ConfigRevision:
    """构造一份合法的配置 revision 草稿。

    参数:
        tenant: 租户主键。
        revision: revision 序号（>=1）。
        config_key: 配置键。
        config: 配置值；缺省使用满足 make_schema 的合法取值。
    返回:
        ConfigRevision: 未登记的草稿对象。
    """
    payload = (
        config
        if config is not None
        else {
            "display_name": "Verify Agent",
            "max_steps": 4,
            "mode": "strict",
            "threshold": 0.75,
            "labels": ["alpha", "beta"],
            "nested": {"key": "value"},
            "trace": True,
        }
    )
    return ConfigRevision(
        tenant_id=tenant, config_key=config_key, revision=revision, config=payload
    )


def make_manifest(
    tenant: UUID,
    *,
    kind: str = "workflow",
    key: str = "verify-main",
    version: str = "1.0.0",
    deps: tuple[ManifestDependency, ...] = (),
    config: dict | None = None,
    **extra: object,
) -> ReleaseManifest:
    """构造默认 workflow 清单（可覆盖资源种类、依赖与能力等扩展字段）。

    参数:
        tenant: 租户主键。
        kind/key/version: 资源种类、资源键与精确版本。
        deps: 直接依赖声明元组。
        config: 配置映射；缺省为独立的虚构值。
        extra: 追加到 ReleaseManifest 的扩展字段（能力/schema_ref 等）。
    返回:
        ReleaseManifest: 未登记的草稿清单对象。
    """
    return ReleaseManifest(
        tenant_id=tenant,
        resource_kind=kind,
        resource_key=key,
        version=version,
        config=config if config is not None else {"stage": "verify", "sequence": [7, 11]},
        dependencies=deps,
        **extra,
    )


def make_dependency(
    key: str,
    version: str = "1.0.0",
    *,
    kind: str = "model",
    **extra: object,
) -> ManifestDependency:
    """构造一条精确版本依赖（可追加主版本/schema/能力约束）。

    参数:
        key: 被依赖资源键。
        version: 被依赖资源的精确版本（禁止浮动范围）。
        kind: 被依赖资源种类。
        extra: 追加的兼容性约束字段。
    返回:
        ManifestDependency: 依赖声明对象。
    """
    return ManifestDependency(
        resource_kind=kind, resource_key=key, required_version=version, **extra
    )


def publish_manifest(
    service: ReleaseService,
    manifest: ReleaseManifest,
    *,
    now: datetime = VERIFY_NOW,
    approver: UUID = VERIFY_APPROVER,
    expires_at: datetime | None = None,
    expected_row_version: int | None = None,
) -> tuple[ReleaseManifest, ActiveBinding]:
    """对清单执行 保存→验证→审批→发布 并返回发布后清单与活跃绑定。

    参数:
        service: ReleaseService 或具备同名方法的 PgReleaseService。
        manifest: 待发布清单。
        now: 审批与发布使用的固定时刻。
        approver: 审批人 UUID。
        expires_at: 审批有效期（None 表示不过期）。
        expected_row_version: 发布 CAS 期望的绑定行版本。
    返回:
        tuple: (PUBLISHED 清单, ActiveBinding 绑定)。
    """
    saved = service.save(manifest)
    validated = service.validate(saved.manifest_id)
    approved = service.approve(validated.manifest_id, approver, expires_at, now)
    binding = service.publish(
        approved.manifest_id,
        expected_row_version=expected_row_version,
        now=now,
    )
    return service.get(approved.manifest_id), binding
