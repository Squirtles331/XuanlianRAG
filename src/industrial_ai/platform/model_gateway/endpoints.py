"""M03 端点注册表与提供商目录（端点白名单/域名/区域解析 + 出站硬控制，WP-016）。

职责：
- EndpointRegistry：endpoint_ref → ProviderEndpoint 的批准端点真源。
  登记时经 OutboundGuard 硬校验（https 强制/私网·回环·保留 IP 拒绝/
  DNS 全地址校验），非法/未注册引用一律拒绝（PROVIDER_UNAVAILABLE），
  不猜测补全。
- ProviderCatalog：provider key → ProviderProfile；resolve(profile) 输出
  ResolvedProvider（端点/secret 引用/区域），网关与适配器只消费该结构。
- 内联路径（无 provider_ref 时用画像 api_endpoint）默认禁用（生产硬闸
  F9）：allow_inline=False 时 resolve 直接拒绝；from_profiles 合成目录
  亦须显式启用且 wildcard_purposes 显式声明（测试/单机基线专用）。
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
from industrial_ai.platform.model_gateway.egress_control import OutboundGuard


class EndpointRegistry:
    """批准端点注册表：endpoint_ref 为外发目的地唯一真源（登记即出站硬校验）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        endpoints: list[ProviderEndpoint] | None = None,
        *,
        guard: OutboundGuard | None = None,
    ) -> None:
        """初始化注册表（可选预置端点；缺省守卫为严格 fail-closed）。

        参数:
            endpoints: 初始端点记录列表（ref 唯一，重复注册以最后为准）。
            guard: 出站守卫（None 时用严格缺省：https 强制 + 私网拒绝 +
                真实 DNS 全地址校验）。
        """
        self._endpoints: dict[str, ProviderEndpoint] = {}
        self._guard = guard or OutboundGuard()
        for endpoint in endpoints or []:
            self.register(endpoint)

    @property
    def guard(self) -> OutboundGuard:
        """读取本注册表使用的出站守卫（目录/适配器复用同一守卫口径）。

        返回:
            OutboundGuard: 出站守卫。
        """
        return self._guard

    def register(self, endpoint: ProviderEndpoint) -> None:
        """登记端点记录（ref 覆盖语义；URL 先经出站硬校验，违规 fail-closed）。

        参数:
            endpoint: ProviderEndpoint（base_url 必须通过 https/公网校验）。

        异常:
            DomainError: EGRESS_DENIED——URL 未通过出站硬控制。
        """
        self._guard.check_url(endpoint.base_url)
        self._endpoints[endpoint.ref] = endpoint

    def resolve(self, ref: str) -> ProviderEndpoint:
        """按引用解析端点；未知引用 fail-closed 拒绝。

        参数:
            ref: 端点引用名。

        返回:
            ProviderEndpoint: 已批准端点记录。

        异常:
            DomainError: PROVIDER_UNAVAILABLE——引用未注册（不猜测补全；
                可回退到链上其他画像）。
        """
        endpoint = self._endpoints.get(ref)
        if endpoint is None:
            raise DomainError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"端点引用未注册: {ref}",
                retryable=True,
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
        *,
        allow_inline: bool = False,
        guard: OutboundGuard | None = None,
    ) -> None:
        """初始化目录（可选端点注册表与提供商画像；内联路径默认禁用）。

        参数:
            registry: 端点注册表（None 时自动创建，守卫缺省严格）。
            providers: provider key → ProviderProfile 初始映射。
            allow_inline: True 才允许无 provider_ref 的内联端点回退
                （仅测试/单机基线显式启用；生产硬闸默认 False）。
            guard: 出站守卫（None 时复用 registry 守卫或严格缺省）。
        """
        self._registry = registry or EndpointRegistry(guard=guard)
        self._guard = guard or self._registry.guard
        self._allow_inline = allow_inline
        self._providers: dict[str, ProviderProfile] = dict(providers or {})

    @property
    def guard(self) -> OutboundGuard:
        """读取目录使用的出站守卫（与注册表/适配器同口径）。

        返回:
            OutboundGuard: 出站守卫。
        """
        return self._guard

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
        2. 无 provider_ref → 内联画像端点（须 allow_inline=True，生产禁）。

        参数:
            profile: 模型画像。

        返回:
            ResolvedProvider: 端点 + secret 引用 + 提供商画像。

        异常:
            DomainError: PROVIDER_UNAVAILABLE——提供商停用/端点未注册/
                内联未启用（可回退到链上其他画像）。
            DomainError: EGRESS_DENIED——端点 URL 未通过出站硬控制。
        """
        provider = self.get(profile.provider_ref) if profile.provider_ref else None
        if provider is not None:
            # 生产路径：提供商必须启用，端点经注册表解析（目的地真源）。
            if not provider.enabled:
                raise DomainError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    f"提供商已停用: {profile.provider_ref}",
                    retryable=True,
                )
            endpoint = self._registry.resolve(provider.allowed_endpoint_ref)
            # 解析时再经守卫校验（防登记后篡改/守卫口径漂移，纵深防御）。
            self._guard.check_url(endpoint.base_url)
            return ResolvedProvider(
                endpoint=endpoint,
                secret_ref=provider.secret_ref,
                provider=provider,
            )
        # 内联路径：生产硬闸（F9）——未显式启用一律拒绝，防绕过审批。
        if not self._allow_inline:
            raise DomainError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "内联端点未启用（生产禁绕过审批）",
                retryable=True,
            )
        self._guard.check_url(profile.api_endpoint)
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
    def from_profiles(
        cls,
        profiles: list[ModelProfile],
        *,
        wildcard_purposes: bool = False,
        guard: OutboundGuard | None = None,
    ) -> "ProviderCatalog":
        """从画像列表合成内联目录（测试/单机基线显式启用；生产禁止）。

        合成目录的用途批准缺省为空集（fail-closed 拒绝一切用途），仅
        测试基线显式传 wildcard_purposes=True 才使用通配 "*"；端点 URL
        仍经出站守卫校验。

        参数:
            profiles: 模型画像列表。
            wildcard_purposes: True 才登记通配用途 "*"（仅测试基线）。
            guard: 出站守卫（None 时严格缺省）。

        返回:
            ProviderCatalog: 合成目录（端点引用 inline:<provider>）。
        """
        catalog = cls(guard=guard, allow_inline=True)
        purposes: tuple[str, ...] = ("*",) if wildcard_purposes else ()
        for profile in profiles:
            catalog.register(
                profile.provider,
                ProviderProfile(
                    provider_id=uuid4(),
                    allowed_endpoint_ref=f"inline:{profile.provider}",
                    secret_ref=profile.secret_ref or profile.provider,
                    region=profile.region,
                    approved_purposes=purposes,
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
