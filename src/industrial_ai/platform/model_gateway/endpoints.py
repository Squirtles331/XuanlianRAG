"""M03 端点注册表与提供商目录（端点白名单/域名/区域解析，WP-016）。

职责：
- EndpointRegistry：endpoint_ref → ProviderEndpoint 的批准端点真源。
  非法/未注册引用一律拒绝（PROVIDER_UNAVAILABLE），不猜测补全。
- ProviderCatalog：provider key → ProviderProfile；resolve(profile) 输出
  ResolvedProvider（端点/secret 引用/区域），网关与适配器只消费该结构。
- 无提供商目录时可用 from_profiles 合成内联画像（测试/单机基线），
  生产必须注入已发布的 ProviderProfile + 端点注册表。
"""
from uuid import uuid4

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway.contracts import (
    ModelProfile,
    ProviderEndpoint,
    ProviderProfile,
    ResolvedProvider,
)


class EndpointRegistry:
    """批准端点注册表：endpoint_ref 为外发目的地唯一真源。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, endpoints: list[ProviderEndpoint] | None = None) -> None:
        """初始化注册表（可选预置端点）。

        参数:
            endpoints: 初始端点记录列表（ref 唯一，重复注册以最后为准）。
        """
        self._endpoints: dict[str, ProviderEndpoint] = {}
        for endpoint in endpoints or []:
            self.register(endpoint)

    def register(self, endpoint: ProviderEndpoint) -> None:
        """登记端点记录（ref 覆盖语义：同一引用只保留最新记录）。

        参数: endpoint: ProviderEndpoint。异常与事务/幂等约束见模块级说明与冻结契约。
        """
        self._endpoints[endpoint.ref] = endpoint

    def resolve(self, ref: str) -> ProviderEndpoint:
        """按引用解析端点；未知引用 fail-closed 拒绝。

        参数:
            ref: 端点引用名。

        返回:
            ProviderEndpoint: 已批准端点记录。

        异常:
            DomainError: PROVIDER_UNAVAILABLE——引用未注册（不猜测补全）。
        """
        endpoint = self._endpoints.get(ref)
        if endpoint is None:
            raise DomainError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"端点引用未注册: {ref}",
                retryable=False,
            )
        return endpoint


class ProviderCatalog:
    """提供商目录：provider key → ProviderProfile 与端点解析。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        registry: EndpointRegistry | None = None,
        providers: dict[str, ProviderProfile] | None = None,
    ) -> None:
        """初始化目录（可选端点注册表与提供商画像）。

        参数:
            registry: 端点注册表（None 时自动创建空表）。
            providers: provider key → ProviderProfile 初始映射。
        """
        self._registry = registry or EndpointRegistry()
        self._providers: dict[str, ProviderProfile] = dict(providers or {})

    def register(self, key: str, provider: ProviderProfile) -> None:
        """登记提供商画像（key 为 provider_ref 解析键）。

        参数:
            key: 提供商键（与 ModelProfile.provider_ref 对齐）。
            provider: ProviderProfile 画像。
        """
        self._providers[key] = provider

    def get(self, key: str) -> ProviderProfile | None:
        """读取提供商画像（不存在返回 None，由调用方 fail-closed）。

        参数: key: str。返回: ProviderProfile | None。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return self._providers.get(key)

    def resolve(self, profile: ModelProfile) -> ResolvedProvider:
        """解析模型画像为可执行路由（端点/secret 引用/提供商）。

        解析优先级：
        1. provider_ref 在目录中 → 校验 enabled/端点引用/secret 引用；
        2. 无 provider_ref → 使用画像内联 api_endpoint（测试/单机基线）。

        参数:
            profile: 模型画像。

        返回:
            ResolvedProvider: 端点 + secret 引用 + 提供商画像。

        异常:
            DomainError: PROVIDER_UNAVAILABLE——提供商停用/端点未注册/无端点。
        """
        provider = self.get(profile.provider_ref) if profile.provider_ref else None
        if provider is not None:
            # 生产路径：提供商必须启用，端点经注册表解析（目的地真源）。
            if not provider.enabled:
                raise DomainError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    f"提供商已停用: {profile.provider_ref}",
                    retryable=False,
                )
            endpoint = self._registry.resolve(provider.allowed_endpoint_ref)
            return ResolvedProvider(
                endpoint=endpoint,
                secret_ref=provider.secret_ref,
                provider=provider,
            )
        # 内联路径：端点直接来自画像（仅本地测试/单机基线，无提供商元数据）。
        endpoint = ProviderEndpoint(
            ref=f"inline:{profile.provider}",
            base_url=profile.api_endpoint,
            region=profile.region,
        )
        return ResolvedProvider(
            endpoint=endpoint,
            secret_ref=profile.secret_ref or profile.provider,
            provider=None,
        )

    @classmethod
    def from_profiles(cls, profiles: list[ModelProfile]) -> "ProviderCatalog":
        """从画像列表合成内联目录（测试/单机基线；生产禁用以绕过审批）。

        参数:
            profiles: 模型画像列表。

        返回:
            ProviderCatalog: 合成目录（端点引用 inline:<provider>，用途通配）。
        """
        catalog = cls()
        for profile in profiles:
            catalog.register(
                profile.provider,
                ProviderProfile(
                    provider_id=uuid4(),
                    allowed_endpoint_ref=f"inline:{profile.provider}",
                    secret_ref=profile.secret_ref or profile.provider,
                    region=profile.region,
                    approved_purposes=("*",),
                    data_classes=profile.data_classes,
                ),
            )
            catalog._registry.register(
                ProviderEndpoint(
                    ref=f"inline:{profile.provider}",
                    base_url=profile.api_endpoint,
                    region=profile.region,
                )
            )
        return catalog
