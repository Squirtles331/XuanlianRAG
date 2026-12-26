"""S02/WP-016 出站硬控制测试（F3 整改：TLS 强制/私网·回环·保留 IP/DNS rebinding/代理白名单）。

覆盖 OutboundGuard 与端点注册表/适配器的出站 fail-closed 语义（A18 §4 F3）：
- scheme 非 https 拒绝（TLS 强制）；回环 http 仅离线基线显式放行；
- IP 字面量拒绝私网/回环/链路本地/共享/保留/组播/未指定地址；
- 主机名解析全部地址逐项校验（任一非公网即拒绝——DNS rebinding 控制）；
- 解析失败/空结果拒绝（fail-closed）；
- 出口代理白名单缺省拒绝，显式批准才放行；
- EndpointRegistry 登记即硬校验（非法端点登记被拒）。
"""

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    EndpointRegistry,
    OutboundGuard,
    ProviderEndpoint,
)

pytestmark = pytest.mark.unit


def _guard(resolved: list[str] | None = None) -> OutboundGuard:
    """构造注入 stub resolver 的守卫（resolved 为 llm.test 的解析结果）。

    参数:
        resolved: llm.test 的解析地址列表（None 表示解析失败空结果）。

    返回:
        OutboundGuard: stub 守卫。
    """
    return OutboundGuard(
        resolver=lambda host: resolved if (host == "llm.test" and resolved) else []
    )


def test_http_scheme_denied_tls_required() -> None:
    """NEG（F3）：端点 URL 非 https → EGRESS_DENIED（TLS 强制）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        OutboundGuard().check_url("http://llm.test/v1")
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_private_ip_literals_denied() -> None:
    """NEG（F3）：私网 IPv4 字面量拒绝（10/172.16/192.168/169.254/100.64）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for host in (
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
    ):
        with pytest.raises(DomainError) as exc:
            OutboundGuard().check_url(f"https://{host}/v1")
        assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_loopback_link_local_reserved_multicast_denied() -> None:
    """NEG（F3）：回环/链路本地/保留/组播/未指定地址拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for host in ("127.0.0.1", "[::1]", "[fe80::1]", "0.0.0.0", "224.0.0.1", "240.0.0.1"):
        with pytest.raises(DomainError) as exc:
            OutboundGuard().check_url(f"https://{host}/v1")
        assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_localhost_hostname_denied() -> None:
    """NEG（F3）：localhost 主机名（含大小写/后缀变体）拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for url in ("https://localhost/v1", "https://LOCALHOST/v1", "https://x.localhost/v1"):
        with pytest.raises(DomainError) as exc:
            OutboundGuard().check_url(url)
        assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_public_ip_literal_allowed() -> None:
    """POS（F3）：公网 IP 字面量 https 放行。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    OutboundGuard().check_url("https://93.184.216.34/v1")


def test_hostname_resolving_private_ip_denied() -> None:
    """NEG（F3）：主机名解析含私网地址 → 拒绝（DNS rebinding 控制）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        _guard(["93.184.216.34", "10.0.0.5"]).check_url("https://llm.test/v1")
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_hostname_unresolvable_denied() -> None:
    """NEG（F3）：主机名解析失败（空结果）→ 拒绝（fail-closed）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        _guard([]).check_url("https://llm.test/v1")
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_hostname_public_resolved_allowed() -> None:
    """POS（F3）：主机名解析全部为公网地址 → 放行。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    _guard(["93.184.216.34"]).check_url("https://llm.test/v1")


def test_allow_insecure_loopback_baseline_only() -> None:
    """POS/NEG（F3）：回环 http 仅离线基线显式启用；缺省（生产）拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError):
        OutboundGuard().check_url("http://127.0.0.1:8000/v1")
    baseline = OutboundGuard(allow_insecure_loopback=True)
    baseline.check_url("http://127.0.0.1:8000/v1")
    baseline.check_url("https://127.0.0.1/v1")


def test_proxy_allowlist_default_denies() -> None:
    """NEG（F3）：出口代理白名单缺省拒绝一切代理。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        OutboundGuard().check_proxy("http://proxy.corp:8080")
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_proxy_allowlist_approves_registered_host() -> None:
    """POS（F3）：代理主机命中白名单 → 放行。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    guard = OutboundGuard(allowed_proxy_hosts=frozenset({"proxy.corp"}))
    guard.check_proxy("http://proxy.corp:8080")
    with pytest.raises(DomainError):
        guard.check_proxy("http://other.proxy:8080")


def test_registry_rejects_unapproved_endpoint_at_register() -> None:
    """NEG（F3）：端点登记即出站硬校验（http/私网端点登记被拒）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    registry = EndpointRegistry(guard=OutboundGuard())
    with pytest.raises(DomainError) as exc:
        registry.register(ProviderEndpoint(ref="bad", base_url="http://llm.test/v1"))
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    with pytest.raises(DomainError) as exc:
        registry.register(ProviderEndpoint(ref="bad2", base_url="https://192.168.1.9/v1"))
    assert exc.value.code == ErrorCode.EGRESS_DENIED
