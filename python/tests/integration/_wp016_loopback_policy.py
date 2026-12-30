"""WP-016 集成轨本地回环测试专用外发策略装配（测试侧，不修改 M01 实现）。

背景（跨 WP 装配适配）：已验收 WP-014 的 EgressPolicy 生产语义只允许
https 域名、端口 443，拒绝 IP 字面量；而 WP-016 集成轨需要用
127.0.0.1 随机端口的本地 HTTPServer 验证真实协议栈（往返/SSE/429/断流）。
本模块提供 EgressPolicy 的测试子类，仅额外放行本地回环 http 目的地，
等同于测试适配器既有 OutboundGuard(allow_insecure_loopback=True) 的
本地明文基线；不触碰生产实现，不放宽其余任何判定或断言。
"""

from urllib.parse import urlsplit

from industrial_ai.platform.security import EgressPolicy


class LocalLoopbackEgressPolicy(EgressPolicy):
    """仅额外放行本地真实 HTTP 测试服务的 EgressPolicy 测试子类。

    父类 evaluate 的授权/grant 版本/分级/用途/白名单/策略版本/审计判定
    全部照常执行；仅 URL 级目的地检查对 127.0.0.1 的 http 明文测试服务
    作最小放行（生产代码与生产装配不使用本子类）。
    """

    def _destination_host(self, destination: str) -> tuple[str | None, str | None]:
        """解析测试目的地：只额外放行 127.0.0.1 的本地明文 HTTP 测试服务。

        参数:
            destination: 待校验目的地 URL。

        返回:
            tuple: (归一化主机，失败原因)；本地回环测试服务返回
            ("127.0.0.1", None)，其余一律委托父类生产校验。
        """
        parsed = urlsplit(destination)
        if parsed.scheme == "http" and parsed.hostname == "127.0.0.1":
            return "127.0.0.1", None
        return super()._destination_host(destination)
