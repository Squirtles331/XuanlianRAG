"""M03 HTTPX 提供商适配器：OpenAI 兼容协议真实 HTTP 传输（WP-016/017）。

实现 M03-R01：
- 统一 OpenAI 兼容协议（chat/completions、embeddings、rerank）。
- secret 经注入密钥端口携带（Authorization 头），日志与响应不含 secret。
- 状态码分类：401/403 → PROVIDER_AUTH（不重试）；429 → RATE_LIMIT
  （可重试，按预算退避）；5xx/网络错误 → PROVIDER_UNAVAILABLE（可重试）。
- 超时按 profile 执行；流式由网关层处理（本适配器为非流式基线）。
"""
import time
from collections.abc import Callable
from typing import Any

import httpx

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway.contracts import ModelProfile


class SecretProvider:
    """密钥端口基线：注入函数 → 每次调用取最新密钥（不落盘/不入日志）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, resolver: Callable[[str], str | None] | None = None) -> None:
        """绑定密钥解析函数（生产从 secret 设施读取，测试注入内存值）。"""
        self._resolver = resolver

    def secret_for(self, provider: str) -> str | None:
        """读取提供商密钥（无授权返回 None → 网关拒绝调用）。

        参数: provider: str。 返回: str | None。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return self._resolver(provider) if self._resolver else None


class HttpxProviderAdapter:
    """HTTPX 适配器：真实 HTTP 传输（测试经 httpx.MockTransport 注入传输）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        secrets: SecretProvider,
        transport: httpx.BaseTransport | None = None,
        max_retries: int = 3,
        backoff_seconds: float = 0.2,
    ) -> None:
        """初始化适配器。

        参数:
            secrets: 密钥端口。
            transport: httpx 传输（生产 None=真实网络；测试注入 MockTransport
                或本地真实服务器传输——保持 I/O 边界真实）。
            max_retries: 429/瞬时网络错误的最大重试次数。
            backoff_seconds: 重试基础退避（指数递增）。
        """
        self._secrets = secrets
        self._transport = transport
        self._max_retries = max_retries
        self._backoff = backoff_seconds

    def execute(
        self, profile: ModelProfile, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """执行提供商调用（401/403 不重试；429/5xx/网络按预算退避重试）。

        参数: profile: ModelProfile, payload: dict[str, Any]。
        返回: dict[str, Any]。异常与事务/幂等约束见模块级说明与冻结契约。
        """
        api_key = self._secrets.secret_for(profile.provider)
        if api_key is None:
            raise DomainError(
                ErrorCode.PROVIDER_AUTH, f"提供商 {profile.provider} 无授权密钥"
            )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        last_error: DomainError | None = None
        for attempt in range(self._max_retries + 1):
            with httpx.Client(
                base_url=profile.api_endpoint,
                headers=headers,
                timeout=profile.timeout_seconds,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                path = self._endpoint_path(profile)
                try:
                    resp = client.post(path, json=payload)
                except (httpx.TransportError, httpx.HTTPError) as exc:
                    last_error = DomainError(
                        ErrorCode.PROVIDER_UNAVAILABLE,
                        f"网络错误: {type(exc).__name__}",
                    )
                    if attempt < self._max_retries:
                        time.sleep(self._backoff * (2**attempt))
                        continue
                    raise last_error from exc
            if resp.status_code in (401, 403):
                # 鉴权失败不重试（M03-R01：401/403/无授权不重试）。
                raise DomainError(
                    ErrorCode.PROVIDER_AUTH, "提供商鉴权失败（不重试）"
                )
            if resp.status_code == 429:
                last_error = DomainError(ErrorCode.RATE_LIMIT, "提供商限流")
                if attempt < self._max_retries:
                    time.sleep(self._backoff * (2**attempt))
                    continue
                raise last_error
            if resp.status_code >= 500:
                last_error = DomainError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    f"提供商服务端错误 {resp.status_code}",
                )
                if attempt < self._max_retries:
                    time.sleep(self._backoff * (2**attempt))
                    continue
                raise last_error
            if resp.status_code >= 400:
                raise DomainError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    f"提供商请求错误 {resp.status_code}",
                )
            return resp.json()
        raise last_error or DomainError(
            ErrorCode.PROVIDER_UNAVAILABLE, "提供商调用失败"
        )

    def _endpoint_path(self, profile: ModelProfile) -> str:
        """按能力类型映射 OpenAI 兼容端点路径。"""
        from industrial_ai.platform.model_gateway.contracts import ModelKind

        return {
            ModelKind.CHAT: "/chat/completions",
            ModelKind.JUDGE: "/chat/completions",
            ModelKind.EMBEDDING: "/embeddings",
            ModelKind.RERANKER: "/rerank",
        }.get(profile.kind, "/chat/completions")
