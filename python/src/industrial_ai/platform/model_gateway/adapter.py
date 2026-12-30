"""M03 HTTPX 提供商适配器：OpenAI 兼容协议真实 HTTP 传输（WP-016）。

实现 M03-R01/R02 与 05 契约重试/流式规则：
- 错误分类矩阵：401/403 → PROVIDER_AUTH（配置/权限异常，禁重试）；
  429 → RATE_LIMIT（尊重 Retry-After，带解析上限与总退避预算，超预算
  立即失败）；5xx/网络错误 → PROVIDER_UNAVAILABLE（有限指数退避+抖动）；
  超时/连接断开可诊断（details.type=timeout/disconnect）；
  4xx 其他 → PROVIDER_UNAVAILABLE（明显请求错误，禁重试）；
  3xx → PROVIDER_UNAVAILABLE（重定向被拒：follow_redirects=False，
  与 M01 RedirectGuard 语义一致）；非法 JSON/响应格式 →
  MODEL_SCHEMA_INVALID（禁重试）；取消 → EFFECT_UNKNOWN（费用未知对账）。
- 流式：SSE 逐行解析（data:/[DONE]/注释行），断流/超时抛 StreamInterrupted，
  由网关产出 partial 事件；首输出前可受控重试，首输出后绝不换模型续流。
- 出站硬控制（F3）：每次拨号前经 OutboundGuard 校验端点 URL（https
  强制/私网·回环·保留 IP 拒绝/DNS 全地址校验）与出口代理白名单；
  trust_env=False 不读环境代理，显式代理未获批准即拒绝。
- 中间尝试对账（F6）：非流式重试被放弃的每次尝试经 on_attempt 回调
  上报网关登记（未知费用可追溯）；流式 429 尊重 Retry-After（F7），
  退避秒数随错误 details 交给网关首输出前重试循环。
- secret 经 SecretProvider 按 secret_ref 运行时注入（不落盘/不入日志），
  Authorization 头只发给已批准端点；日志/错误不含 secret 与 payload 原文。
- 时钟/睡眠/抖动均可注入（测试固定时钟，不依赖真实墙钟）。
"""

import email.utils
import json
import math
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx

from industrial_ai.contracts.errors import ErrorCode, ErrorDetail
from industrial_ai.platform.model_gateway.contracts import (
    GatewayError,
    ModelProfile,
    ProviderProtocol,
    ResolvedProvider,
)
from industrial_ai.platform.model_gateway.egress_control import OutboundGuard
from industrial_ai.platform.model_gateway.embedding_rerank import (
    resolve_endpoint_path,
)
from industrial_ai.platform.model_gateway.schema_validation import unique_object


class SecretProvider:
    """密钥端口基线：注入解析函数 → 每次调用取最新密钥（不落盘/不入日志）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, resolver: Callable[[str], str | None] | None = None) -> None:
        """绑定密钥解析函数（生产从 secret 设施读取，测试注入内存值）。

        参数:
            resolver: secret_ref → 密钥值；None 表示无授权（网关拒绝调用）。
        """
        self._resolver = resolver

    def secret_for(self, ref: str) -> str | None:
        """读取提供商密钥（无授权返回 None → 网关拒绝调用）。

        参数: ref: str。返回: str | None。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return self._resolver(ref) if self._resolver else None


class StreamInterrupted(Exception):
    """流中断异常：断流/超时（携带原因，网关据此产出 partial 事件）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, reason: str) -> None:
        """构造流中断（reason: timeout/disconnect）。

        参数:
            reason: 中断原因（可诊断，不含 payload 原文）。
        """
        super().__init__(reason)
        self.reason = reason


class HttpxProviderAdapter:
    """HTTPX 适配器：真实 HTTP 传输（测试经 MockTransport/本地 HTTPServer 注入）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        secrets: SecretProvider,
        transport: httpx.BaseTransport | None = None,
        max_retries: int = 3,
        backoff_seconds: float = 0.2,
        max_retry_after_seconds: float = 30.0,
        retry_time_budget_seconds: float = 120.0,
        clock: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        jitter: Callable[[], float] | None = None,
        *,
        egress_guard: OutboundGuard | None = None,
        proxy: str | None = None,
    ) -> None:
        """初始化适配器（重试预算与时间源全部可注入；出站硬控制缺省严格）。

        参数:
            secrets: 密钥端口（secret_ref → 密钥）。
            transport: httpx 传输（生产 None=真实网络；测试注入 MockTransport
                或本地真实服务器传输——保持 I/O 边界真实）。
            max_retries: 429/瞬时错误的最大重试次数。
            backoff_seconds: 指数退避基础间隔。
            max_retry_after_seconds: Retry-After 解析上限（超出按上限退避）。
            retry_time_budget_seconds: 总退避时间预算（超出立即失败，不带无限重试）。
            clock: 单调时钟（None 时用 time.monotonic）。
            sleep_fn: 睡眠函数（None 时用 time.sleep）。
            jitter: 抖动源（None 时用 random.random；测试注入常数保持确定性）。
            egress_guard: 出站守卫（None 时严格缺省：https 强制/私网拒绝/
                真实 DNS 校验）；每次拨号前校验端点与代理。
            proxy: 出口代理 URL（None=不使用任何代理；显式代理必须命中
                守卫白名单——不读环境代理 trust_env=False，fail-closed）。
        """
        import random as _random

        self._secrets = secrets
        self._transport = transport
        self._max_retries = max_retries
        self._backoff = backoff_seconds
        self._max_retry_after = max_retry_after_seconds
        self._retry_budget = retry_time_budget_seconds
        self._clock = clock or time.monotonic
        self._sleep = sleep_fn or time.sleep
        self._jitter = jitter or _random.random
        self._guard = egress_guard or OutboundGuard()
        self._proxy = proxy

    def execute(
        self,
        profile: ModelProfile,
        resolved: ResolvedProvider,
        payload: dict[str, Any],
        *,
        correlation_id: UUID | None = None,
        should_cancel: Callable[[], bool] | None = None,
        on_attempt: Callable[[int, str], None] | None = None,
    ) -> dict[str, Any]:
        """执行提供商非流式调用（出站硬控制 + 错误分类 + 预算内退避重试）。

        参数:
            profile: 模型画像（超时/能力）。
            resolved: 路由解析结果（端点/secret 引用）。
            payload: OpenAI 兼容请求体（不含端点/密钥）。
            correlation_id: 关联 ID（错误与审计贯穿）。
            should_cancel: 取消探针（返回 True 时中止，费用未知）。
            on_attempt: 中间尝试回调（F6）——每次被放弃的尝试
                (attempt_no, outcome) 触发（未知费用登记对账）。

        返回:
            dict: 提供商响应 JSON（合法 JSON，格式已校验）。

        异常:
            GatewayError: 按分类矩阵抛出（可重试性已标注）。
        """
        headers = self._build_headers(resolved.secret_ref, correlation_id)
        # 出站硬控制（F3）：端点 URL 与出口代理在拨号前校验（每次尝试前）。
        self._guard.check_url(resolved.endpoint.base_url)
        if self._proxy is not None:
            self._guard.check_proxy(self._proxy)
        deadline = self._clock() + self._retry_budget
        attempt = 0
        while True:
            # 取消探针：每次尝试前轮询（费用未知 → EFFECT_UNKNOWN 进入对账）。
            if should_cancel is not None and should_cancel():
                raise GatewayError(
                    ErrorCode.EFFECT_UNKNOWN,
                    "调用已取消，费用未知",
                    correlation_id,
                    retryable=False,
                )
            try:
                with httpx.Client(
                    base_url=resolved.endpoint.base_url,
                    headers=headers,
                    timeout=httpx.Timeout(profile.timeout_seconds),
                    transport=self._transport,
                    follow_redirects=False,
                    trust_env=False,
                    proxy=self._proxy,
                ) as client:
                    resp = client.post(
                        self._endpoint_path(profile, resolved, correlation_id),
                        json=payload,
                    )
            except httpx.TimeoutException as exc:
                # 超时可诊断、可重试（预算内）。
                last_error = GatewayError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    "提供商调用超时",
                    correlation_id,
                    details=[ErrorDetail(type="timeout", message="request_timeout")],
                    retryable=True,
                )
                if not self._retry_or_fail(attempt, deadline):
                    raise last_error from exc
                if on_attempt is not None:
                    on_attempt(attempt + 1, "timeout")
                attempt += 1
                continue
            except httpx.TransportError as exc:
                # 连接断开等瞬时网络错误可重试（预算内）。
                last_error = GatewayError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    "提供商网络错误",
                    correlation_id,
                    details=[ErrorDetail(type="disconnect", message="network_error")],
                    retryable=True,
                )
                if not self._retry_or_fail(attempt, deadline):
                    raise last_error from exc
                if on_attempt is not None:
                    on_attempt(attempt + 1, "network")
                attempt += 1
                continue
            status = resp.status_code
            if status in (401, 403):
                # 鉴权/配置异常：禁重试（M03-R01）。
                raise GatewayError(
                    ErrorCode.PROVIDER_AUTH,
                    "提供商鉴权失败（不重试）",
                    correlation_id,
                    retryable=False,
                )
            if status == 429:
                # 尊重 Retry-After：解析上限封顶，退避超预算立即失败。
                delay = self._retry_after_delay(resp)
                if attempt >= self._max_retries or self._clock() + delay > deadline:
                    raise GatewayError(
                        ErrorCode.RATE_LIMIT,
                        "提供商限流（退避预算耗尽）",
                        correlation_id,
                        retryable=True,
                    )
                if on_attempt is not None:
                    on_attempt(attempt + 1, "rate_limit")
                self._sleep(delay)
                attempt += 1
                continue
            if status >= 500:
                last_error = GatewayError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    f"提供商服务端错误 {status}",
                    correlation_id,
                    retryable=True,
                )
                if not self._retry_or_fail(attempt, deadline):
                    raise last_error
                if on_attempt is not None:
                    on_attempt(attempt + 1, "server_error")
                attempt += 1
                continue
            if 300 <= status < 400:
                # 重定向被拒（禁跨主机重定向，与 M01 RedirectGuard 对齐）。
                raise GatewayError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    "提供商重定向被拒（禁跨主机重定向）",
                    correlation_id,
                    details=[ErrorDetail(type="redirect_refused", message=str(status))],
                    retryable=False,
                )
            if status >= 400:
                # 明显请求错误（参数/schema 不支持）：拒绝，禁重试。
                raise GatewayError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    f"提供商请求错误 {status}",
                    correlation_id,
                    details=[ErrorDetail(type="bad_request", message=str(status))],
                    retryable=False,
                )
            # 2xx：校验响应为合法 JSON，非法格式可诊断且禁重试。
            try:
                return resp.json(object_pairs_hook=unique_object)
            except (ValueError, httpx.DecodingError, RecursionError, OverflowError):
                raise GatewayError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "提供商响应格式非法",
                    correlation_id,
                    details=[ErrorDetail(type="malformed_response", message="json")],
                    retryable=False,
                ) from None

    def stream(
        self,
        profile: ModelProfile,
        resolved: ResolvedProvider,
        payload: dict[str, Any],
        *,
        correlation_id: UUID | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """执行提供商流式调用：SSE 逐行解析，断流/超时抛 StreamInterrupted。

        重试语义由网关控制（首输出前可受控重试）；本方法只负责单次流
        传输与解析，首输出后中断绝不静默续接（StreamInterrupted 上抛）。

        参数:
            profile: 模型画像（超时/能力）。
            resolved: 路由解析结果（端点/secret 引用）。
            payload: OpenAI 兼容请求体（不含端点/密钥）。
            correlation_id: 关联 ID（错误与审计贯穿）。
            should_cancel: 取消探针（返回 True 时中止，费用未知）。

        返回:
            Iterator[dict]: {"event": delta|done, "data": {...}}。

        异常:
            GatewayError: 状态码分类同 execute（由网关决定重试/回退）。
            StreamInterrupted: 断流（disconnect）/超时（timeout）。
        """
        headers = self._build_headers(resolved.secret_ref, correlation_id)
        # 出站硬控制（F3）：端点 URL 与出口代理在建立流前校验。
        self._guard.check_url(resolved.endpoint.base_url)
        if self._proxy is not None:
            self._guard.check_proxy(self._proxy)
        try:
            with (
                httpx.Client(
                    base_url=resolved.endpoint.base_url,
                    headers=headers,
                    timeout=httpx.Timeout(profile.timeout_seconds),
                    transport=self._transport,
                    follow_redirects=False,
                    trust_env=False,
                    proxy=self._proxy,
                ) as client,
                client.stream(
                    "POST", self._endpoint_path(profile, resolved, correlation_id), json=payload
                ) as resp,
            ):
                # 首输出前状态码分类：非 2xx 直接上抛（网关决定重试/回退）。
                self._check_stream_status(resp, correlation_id)
                for raw_line in resp.iter_lines():
                    # 取消探针：逐块轮询（费用未知 → EFFECT_UNKNOWN 对账）。
                    if should_cancel is not None and should_cancel():
                        raise GatewayError(
                            ErrorCode.EFFECT_UNKNOWN,
                            "调用已取消，费用未知",
                            correlation_id,
                            retryable=False,
                        )
                    event = self._parse_sse_line(raw_line, correlation_id)
                    if event is not None:
                        yield event
                        if event["event"] == "done":
                            # 协议结束帧之后的内容不得再改变正文、用量或结束原因。
                            return
        except httpx.ReadTimeout as exc:
            # 流中/建立阶段读超时：断流语义（网关产出 partial 标识）。
            raise StreamInterrupted("timeout") from exc
        except httpx.TransportError as exc:
            # 连接断开（含流建立阶段）：断流语义（网关产出 partial 标识）。
            raise StreamInterrupted("disconnect") from exc

    def _build_headers(self, secret_ref: str, correlation_id: UUID | None) -> dict[str, str]:
        """构造请求头：secret 经注入端口取最新值（None → 拒绝调用）。

        参数:
            secret_ref: secret 引用。
            correlation_id: 关联 ID（仅用于错误关联，不写入请求头）。

        返回:
            dict: Authorization + Content-Type 头。

        异常:
            GatewayError: PROVIDER_AUTH——无授权密钥（fail-closed）。
        """
        api_key = self._secrets.secret_for(secret_ref)
        if api_key is None:
            raise GatewayError(
                ErrorCode.PROVIDER_AUTH,
                "提供商无授权密钥",
                correlation_id,
                retryable=False,
            )
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    def _check_stream_status(self, resp: httpx.Response, correlation_id: UUID | None) -> None:
        """流式首响应状态码分类（非 2xx 上抛，禁自动重试）。

        参数:
            resp: httpx 响应。
            correlation_id: 关联 ID。

        异常:
            GatewayError: 按分类矩阵抛出（可重试性已标注）。
        """
        status = resp.status_code
        if status in (401, 403):
            raise GatewayError(
                ErrorCode.PROVIDER_AUTH,
                "提供商鉴权失败（不重试）",
                correlation_id,
                retryable=False,
            )
        if status == 429:
            # F7：流式 429 尊重 Retry-After——解析并以 details 携带退避秒数
            # （本层不睡眠，由网关首输出前重试循环按该秒数退避）。
            raw_retry_after = resp.headers.get("Retry-After")
            delay = self._retry_after_delay(resp)
            details = (
                [ErrorDetail(type="retry_after", message=f"{delay:.3f}")]
                if raw_retry_after is not None
                else None
            )
            raise GatewayError(
                ErrorCode.RATE_LIMIT,
                "提供商限流",
                correlation_id,
                retryable=True,
                details=details,
            )
        if status >= 500:
            raise GatewayError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"提供商服务端错误 {status}",
                correlation_id,
                retryable=True,
            )
        if 300 <= status < 400:
            raise GatewayError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "提供商重定向被拒（禁跨主机重定向）",
                correlation_id,
                details=[ErrorDetail(type="redirect_refused", message=str(status))],
                retryable=False,
            )
        if status >= 400:
            raise GatewayError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"提供商请求错误 {status}",
                correlation_id,
                details=[ErrorDetail(type="bad_request", message=str(status))],
                retryable=False,
            )

    def _parse_sse_line(self, raw: str, correlation_id: UUID | None) -> dict[str, Any] | None:
        """解析单行 SSE：data:/[DONE]/注释行；非法 data 载荷显式失败。

        参数:
            raw: 原始行（已去除换行）。
            correlation_id: 关联 ID。

        返回:
            dict | None: {"event": "delta"|"done", "data": {...}}；注释/空白 → None。

        异常:
            GatewayError: MODEL_SCHEMA_INVALID——data 载荷非 JSON（可诊断，禁重试）。
        """
        line = raw.strip()
        if not line or line.startswith(":"):
            return None
        if line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                return {"event": "done", "data": {}}
            try:
                parsed = json.loads(data, object_pairs_hook=unique_object)
                if not isinstance(parsed, dict):
                    raise ValueError("流式响应必须为对象")
            except (ValueError, RecursionError, OverflowError):
                raise GatewayError(
                    ErrorCode.MODEL_SCHEMA_INVALID,
                    "流式响应格式非法",
                    correlation_id,
                    details=[ErrorDetail(type="malformed_sse", message="data_json")],
                    retryable=False,
                ) from None
            return {"event": "delta", "data": parsed}
        # 其余 SSE 字段行（event:/id:/retry:）由外层协议处理，本层忽略。
        return None

    def _retry_after_delay(self, resp: httpx.Response) -> float:
        """解析 Retry-After（秒/HTTP-date），取上限封顶后的退避秒数。

        参数:
            resp: 429 响应。

        返回:
            float: 退避秒数（数值超出上限按上限；无头/无法解析按指数退避）。
        """
        delay = self._backoff_delay(0)
        value = resp.headers.get("Retry-After")
        if value is None:
            return delay
        try:
            seconds = float(value)
        except ValueError:
            try:
                parsed = email.utils.parsedate_to_datetime(value)
            except (TypeError, ValueError):
                parsed = None
            if parsed is None:
                return delay
            seconds = (parsed - datetime.now(UTC)).total_seconds()
        if not math.isfinite(seconds) or seconds < 0:
            return delay
        return min(seconds, self._max_retry_after)

    def _backoff_delay(self, attempt: int) -> float:
        """指数退避 + 抖动（基础间隔按 2^n 递增，抖动可注入）。

        参数:
            attempt: 已重试次数。

        返回:
            float: 本次退避秒数。
        """
        return self._backoff * (2**attempt) + self._jitter() * self._backoff

    def _retry_or_fail(self, attempt: int, deadline: float) -> bool:
        """重试预算判定：允许则睡眠并返回 True，超限返回 False（调用方上抛）。

        参数:
            attempt: 已重试次数。
            deadline: 总退避预算截止（monotonic）。

        返回:
            bool: 是否已执行睡眠（False 表示预算耗尽）。
        """
        delay = self._backoff_delay(attempt)
        if attempt >= self._max_retries or self._clock() + delay > deadline:
            return False
        self._sleep(delay)
        return True

    def _endpoint_path(
        self,
        profile: ModelProfile,
        resolved: ResolvedProvider,
        correlation_id: UUID | None = None,
    ) -> str:
        """按 (提供商协议, 能力) 查表得到端点路径（WP-017 协议分派）。

        参数:
            profile: 模型画像。
            resolved: 路由解析结果（含 ProviderProfile.protocol；内联目录
                回退冻结协议 openai-compatible）。
            correlation_id: 关联 ID（错误贯穿）。

        返回:
            str: 相对路径（Embedding=/embeddings，Reranker=/rerank，
                chat 族=/chat/completions）。

        异常:
            GatewayError: PROVIDER_UNAVAILABLE——协议/能力组合无适配器。
        """
        protocol = (
            resolved.provider.protocol
            if resolved.provider is not None
            else ProviderProtocol.OPENAI_COMPATIBLE
        )
        return resolve_endpoint_path(protocol, profile.kind, correlation_id)
