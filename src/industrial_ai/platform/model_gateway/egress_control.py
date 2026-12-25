"""M03 出站硬控制（WP-016 整改 F3）：TLS 强制 / 私网·回环·保留 IP 拒绝 /
DNS rebinding / 出口代理白名单。

冻结契约 05 出站边界「TLS、禁止任意重定向、私网/IP/DNS rebinding 控制、
出口代理白名单和实际网络隔离」的代码级 fail-closed 落位：
- OutboundGuard.check_url：端点 URL scheme 必须 https；IP 字面量拒绝
  私网/回环/链路本地/保留/共享/组播/未指定地址；主机名经注入 resolver
  全地址校验——任一解析地址非公网即拒绝，解析失败/空结果拒绝
  （DNS rebinding 控制：校验所有解析结果，不信任单次解析）。
- 缺省拒绝：未注入 resolver 时使用 socket.getaddrinfo（真实 DNS，解析
  失败拒绝）；出口代理默认禁用（不读环境代理 trust_env=False），显式
  代理必须命中 allowlist，否则拒绝。
- allow_insecure_loopback=True 仅供离线本地基线（集成轨
  http://127.0.0.1 本地线程服务）显式启用；生产必须保持 False。
- 实际网络隔离与生产代理/Resolver 接线由 A13/A19 在生产接线前另行
  落地（本模块为代码级 fail-closed 组件，可注入缓存 resolver）。
"""
import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlsplit

from industrial_ai.contracts.errors import DomainError, ErrorCode

# IP 字面量/解析地址的统一类型（ipaddress.ip_address 的返回并集）。
_IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

# resolver 契约：host → 解析出的全部 IPv4/IPv6 地址（空列表 = 解析失败）。
HostResolver = Callable[[str], list[str]]


class OutboundGuard:
    """出站守卫：端点 URL 与出口代理的硬校验（scheme/IP 分类/DNS 全地址校验）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        *,
        allow_insecure_loopback: bool = False,
        resolver: HostResolver | None = None,
        allowed_proxy_hosts: frozenset[str] | None = None,
    ) -> None:
        """初始化守卫（全部缺省拒绝：https 强制、私网拒绝、代理白名单空=拒绝）。

        参数:
            allow_insecure_loopback: True 仅放行回环主机的 http 明文（离线
                本地基线显式启用；生产禁止）。
            resolver: 主机名 → 地址列表（None 时用 socket.getaddrinfo，
                解析失败拒绝——生产可注入带缓存/钉住的解析器）。
            allowed_proxy_hosts: 出口代理主机白名单（None=空集=拒绝一切代理）。
        """
        self._allow_loopback = allow_insecure_loopback
        self._resolver = resolver or self._system_resolve
        self._allowed_proxies = allowed_proxy_hosts or frozenset()

    @staticmethod
    def _system_resolve(host: str) -> list[str]:
        """系统 DNS 解析（失败返回空列表——调用方 fail-closed 拒绝）。

        参数:
            host: 主机名。

        返回:
            list[str]: 解析地址（去重；解析失败/无结果为空）。
        """
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except OSError:
            return []
        addresses: list[str] = []
        for info in infos:
            address = str(info[4][0])
            if address not in addresses:
                addresses.append(address)
        return addresses

    def check_url(self, url: str) -> None:
        """校验端点 URL（https 强制 + IP 分类 + DNS rebinding 控制），违规拒绝。

        参数:
            url: 端点基础 URL。

        异常:
            DomainError: EGRESS_DENIED——scheme 非 https / 私网·回环·链路
                本地·保留·组播·未指定地址 / 主机解析失败或含非公网地址。
        """
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        # TLS 强制：非 https 一律拒绝；仅离线本地基线显式启用回环明文。
        if parts.scheme != "https":
            if self._allow_loopback and self._is_loopback_host(host):
                return
            raise DomainError(
                ErrorCode.EGRESS_DENIED,
                "端点 URL 必须使用 https（TLS 强制）",
                retryable=False,
            )
        if self._is_loopback_host(host):
            if self._allow_loopback:
                return
            raise DomainError(
                ErrorCode.EGRESS_DENIED, "端点主机为回环地址", retryable=False
            )
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None:
            # IP 字面量：直接分类校验（私网/回环/链路本地/保留/共享/组播拒绝）。
            self._check_ip(address)
            return
        # 主机名：解析全部地址并逐项校验（DNS rebinding 控制：任一非公网即拒绝）。
        resolved = self._resolver(host)
        if not resolved:
            raise DomainError(
                ErrorCode.EGRESS_DENIED,
                "端点主机解析失败（DNS 控制拒绝）",
                retryable=False,
            )
        for item in resolved:
            try:
                resolved_ip = ipaddress.ip_address(str(item).split("%", 1)[0])
            except ValueError:
                raise DomainError(
                    ErrorCode.EGRESS_DENIED,
                    "端点主机解析结果非法",
                    retryable=False,
                ) from None
            self._check_ip(resolved_ip)

    def check_proxy(self, proxy_url: str) -> None:
        """校验出口代理（主机必须命中白名单，缺省拒绝）。

        参数:
            proxy_url: 代理 URL。

        异常:
            DomainError: EGRESS_DENIED——代理主机不在批准白名单。
        """
        host = (urlsplit(proxy_url).hostname or "").lower()
        if host not in self._allowed_proxies:
            raise DomainError(
                ErrorCode.EGRESS_DENIED,
                "出口代理未获批准（代理白名单缺省拒绝）",
                retryable=False,
            )

    def _check_ip(self, address: _IpAddress) -> None:
        """校验 IP 地址分类（回环仅离线基线放行，其余非公网一律拒绝）。

        参数:
            address: IP 地址对象。

        异常:
            DomainError: EGRESS_DENIED——回环/私网/链路本地/保留/组播/未指定地址。
        """
        if address.is_loopback:
            if self._allow_loopback:
                return
            raise DomainError(
                ErrorCode.EGRESS_DENIED, "端点地址为回环地址", retryable=False
            )
        if (
            address.is_private
            or address.is_link_local
            or address.is_reserved
            or address.is_multicast
            or address.is_unspecified
            or not address.is_global
        ):
            raise DomainError(
                ErrorCode.EGRESS_DENIED,
                "端点地址非公网（私网/保留地址拒绝）",
                retryable=False,
            )

    @staticmethod
    def _is_loopback_host(host: str) -> bool:
        """判定主机是否回环（localhost 域名族 + 回环 IP 字面量）。

        参数:
            host: 主机名（已小写；IP 字面量亦可）。

        返回:
            bool: 是否回环主机（防大小写/后缀变体与 IP 形式绕过）。
        """
        if host == "localhost" or host.endswith(".localhost"):
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False
