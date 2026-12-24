"""M03 模型网关：治理前置校验、路由/回退、用量成本结算（WP-016/017）。

实现 M03-R01/R02：
- 所有调用前置：M01 外发判定（数据分级+目的地=提供商端点）与 M02 预算
  （无预留/价格未知拒绝）。治理端口注入，不直接 import M01/M02。
- 路由：按 profile 优先级选择；Embedding 回退仅限相同向量空间（不同
  空间不得隐式替换）；有输出后禁止跨模型拼接流。
- 结构化输出：json_schema 非空时校验响应 JSON，失败 MODEL_SCHEMA_INVALID。
- 向量维度/批量：Embedding 响应维度与 profile 一致，批量不超 max_batch。
- 成本记录：响应 token 用量按价格版本计费（Decimal+币种），供 M02 结算。
- 日志无 secret/原文：网关不记录 payload 原文与密钥。
"""
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway.adapter import SecretProvider
from industrial_ai.platform.model_gateway.contracts import (
    ModelKind,
    ModelProfile,
    ModelRequest,
    ModelResponse,
    ProviderAdapter,
)
from industrial_ai.platform.resources.budget import PriceRegistry


class GatewayPolicyPort:
    """治理端口基线：外发判定与预算校验的可注入端口（生产接 M01/M02）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        egress_checker: Callable[[ModelRequest, ModelProfile], None] | None = None,
        budget_checker: Callable[[ModelRequest, ModelProfile], None] | None = None,
    ) -> None:
        """注入判定函数（签名见 check_egress/check_budget）。"""
        self._egress = egress_checker
        self._budget = budget_checker

    def check_egress(self, request: ModelRequest, profile: ModelProfile) -> None:
        """外发判定：注入实现缺失时按 fail-closed 拒绝（治理不可省略）。

        参数: request: ModelRequest, profile: ModelProfile。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        if self._egress is None:
            raise DomainError(
                ErrorCode.EGRESS_DENIED, "治理端口未接入，外发默认拒绝"
            )
        self._egress(request, profile)

    def check_budget(self, request: ModelRequest, profile: ModelProfile) -> None:
        """预算校验：注入实现缺失时拒绝（不自动调用付费 API）。

        参数: request: ModelRequest, profile: ModelProfile。
        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        if self._budget is None:
            raise DomainError(
                ErrorCode.PRICE_UNKNOWN, "预算端口未接入，付费调用默认拒绝"
            )
        self._budget(request, profile)


class ModelGateway:
    """统一模型网关：路由/回退/结构化校验/成本记录。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        adapter: ProviderAdapter,
        profiles: list[ModelProfile],
        prices: PriceRegistry,
        policy: GatewayPolicyPort,
        secrets: SecretProvider,
    ) -> None:
        """注入适配器、画像集、价格与治理端口。

        适配器遵循统一的执行协议；初始化仅保存依赖，不触发外部调用。
        """
        self._adapter = adapter
        self._profiles = list(profiles)
        self._prices = prices
        self._policy = policy
        self._secrets = secrets

    def _profiles_for(self, profile_id: UUID) -> list[ModelProfile]:
        """按请求画像构造路由链：主画像优先，回退同能力同空间（Embedding）。"""
        primary = next(
            (p for p in self._profiles if p.profile_id == profile_id), None
        )
        if primary is None:
            raise DomainError(ErrorCode.PROVIDER_UNAVAILABLE, "模型画像不存在")
        chain = [primary]
        if primary.kind == ModelKind.EMBEDDING:
            chain += [
                p
                for p in sorted(self._profiles, key=lambda x: x.priority)
                if p.kind == ModelKind.EMBEDDING
                and p.profile_id != profile_id
                and p.embedding_space == primary.embedding_space
            ]
        return chain

    def invoke(self, request: ModelRequest) -> ModelResponse:
        """执行一次受治理的模型调用（路由→前置校验→调用→校验→成本）。

        异常:
            DomainError: 治理拒绝/全链不可用/结构化或维度校验失败。
        """
        chain = self._profiles_for(request.profile_id)
        primary = chain[0]
        # 1. 治理前置（M01 外发 + M02 预算），fail-closed。
        self._policy.check_egress(request, primary)
        self._policy.check_budget(request, primary)
        # 2. 输入边界：超窗拒绝（发送前，避免无效付费调用）。
        payload_text = json.dumps(request.payload, ensure_ascii=False)
        if len(payload_text) > primary.max_input_tokens * 4:
            raise DomainError(ErrorCode.DOC_LIMIT, "输入超模型窗口限制")
        # 3. 路由链顺序尝试（Embedding 回退仅同向量空间）。
        last_error: DomainError | None = None
        for profile in chain:
            try:
                payload = self._build_payload(request, profile)
                started = time.perf_counter()
                raw = self._adapter.execute(profile, payload)
                response = self._normalize(request, profile, raw)
                response = self._record_cost(request, profile, response)
                response = response.model_copy(
                    update={"latency_ms": int((time.perf_counter() - started) * 1000)}
                )
                return response
            except DomainError as exc:
                last_error = exc
                if exc.code in (ErrorCode.PROVIDER_AUTH, ErrorCode.RATE_LIMIT):
                    if exc.code == ErrorCode.RATE_LIMIT:
                        continue
                    raise
                continue
        raise last_error or DomainError(
            ErrorCode.PROVIDER_UNAVAILABLE, "模型路由链全部不可用"
        )

    def _build_payload(
        self, request: ModelRequest, profile: ModelProfile
    ) -> dict[str, Any]:
        """构造 OpenAI 兼容载荷（Embedding 强制批量上限）。"""
        payload = dict(request.payload)
        if request.kind == ModelKind.EMBEDDING:
            inputs = payload.get("input")
            if isinstance(inputs, list) and len(inputs) > profile.max_batch_size:
                raise DomainError(ErrorCode.DOC_LIMIT, "Embedding 批量超上限")
        return payload

    def _normalize(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        raw: dict[str, Any],
    ) -> ModelResponse:
        """规范化响应并执行能力级校验（结构化/向量维度/重排分数）。

        ModelResponse 为冻结契约，统一在全部校验完成后一次性构造。
        """
        usage = raw.get("usage") or {}
        fields: dict[str, Any] = {
            "request_id": request.request_id,
            "profile_id": profile.profile_id,
            "model": str(raw.get("model", profile.model)),
            "input_tokens": int(usage.get("prompt_tokens", 0)),
            "output_tokens": int(usage.get("completion_tokens", 0)),
            "finished_at": datetime.now(UTC),
        }
        choices = raw.get("choices") or []
        if choices:
            message = choices[0].get("message") or {}
            fields["content"] = message.get("content")
        if request.json_schema is not None:
            # 结构化输出校验：解析失败或 schema 不符即 MODEL_SCHEMA_INVALID。
            try:
                parsed = json.loads(fields.get("content") or "")
            except json.JSONDecodeError as exc:
                raise DomainError(
                    ErrorCode.MODEL_SCHEMA_INVALID, "结构化输出 JSON 解析失败"
                ) from exc
            if "required" in request.json_schema:
                missing = [
                    k for k in request.json_schema["required"] if k not in parsed
                ]
                if missing:
                    raise DomainError(
                        ErrorCode.MODEL_SCHEMA_INVALID,
                        f"结构化输出缺失字段: {','.join(missing)}",
                    )
            fields["structured"] = parsed
        if request.kind == ModelKind.EMBEDDING:
            data = raw.get("data") or []
            vectors = [d.get("embedding") or [] for d in data]
            for vector in vectors:
                if profile.embedding_dimensions is not None and len(
                    vector
                ) != profile.embedding_dimensions:
                    raise DomainError(
                        ErrorCode.EMBED_SPACE_MISMATCH,
                        f"向量维度 {len(vector)} != {profile.embedding_dimensions}",
                    )
            fields["vectors"] = vectors
        if request.kind == ModelKind.RERANKER:
            results = raw.get("results") or []
            scores = [float(r.get("score", 0.0)) for r in results]
            if not scores:
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "重排结果缺失")
            fields["scores"] = scores
        return ModelResponse(**fields)

    def _record_cost(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        response: ModelResponse,
    ) -> ModelResponse:
        """按价格版本记录成本，供 M02 结算。

        返回包含金额与币种的响应副本，保留原始响应和用量不变。
        """
        cost = self._prices.cost_of(
            profile.profile_id, response.input_tokens, response.output_tokens
        )
        return response.model_copy(
            update={"cost": (str(cost.amount), cost.currency)}
        )
