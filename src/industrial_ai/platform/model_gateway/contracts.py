"""M03 模型网关契约（specs/modules/M03 + specs/contracts/05 冻结对象）。

冻结契约（05_MODEL_SECURITY_RELEASE.md 模型配置行）：
- ProviderProfile(id, revision, protocol, allowed_endpoint_ref, secret_ref,
  region, approved_purposes, data_classes, enabled)：提供商画像只保存
  引用与元数据，密钥经 SecretProvider 运行时注入，不落盘、不入日志。
- ModelProfile(id, revision, provider_ref, external_model_id,
  observed_provider_revision, capability, schema 支持, stream, context_window,
  max_input/output, embedding_dim/metric, token_count_method, batch_limit,
  timeout, concurrency, quota, price_ref, fallback_refs)。
- 禁止请求中直接携带 api key/base URL；模型请求不得自证 tenant/roles。
本模块统一错误以 DomainError/GatewayError（可重试性 + 关联 ID）返回。
"""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.platform.security.contracts import DataLevel


class ModelKind(StrEnum):
    """模型能力类型（网关统一路由依据，对应冻结契约 capability 枚举）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    CHAT = "chat"
    EMBEDDING = "embedding"
    RERANKER = "reranker"
    VLM = "vlm"
    OCR = "ocr"
    JUDGE = "judge"


class ProviderProtocol(StrEnum):
    """提供商协议枚举（当前仅 OpenAI 兼容；新增协议须经契约评审）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    OPENAI_COMPATIBLE = "openai-compatible"


class ProviderProfile(BaseModel):
    """提供商画像：协议/端点引用/secret 引用/区域/用途/数据等级（M04 发布固定）。

    冻结契约字段全部落位；画像不含密钥本身——密钥经 SecretProvider 按
    secret_ref 在运行时注入（不落盘、不写日志、不序列化）。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_id: UUID
    revision: int = Field(default=1, ge=1)
    protocol: ProviderProtocol = ProviderProtocol.OPENAI_COMPATIBLE
    allowed_endpoint_ref: str
    secret_ref: str
    region: str | None = None
    approved_purposes: tuple[str, ...] = ()
    data_classes: tuple[DataLevel, ...] = ()
    enabled: bool = True


class ProviderEndpoint(BaseModel):
    """已批准端点记录：endpoint_ref → 基础 URL/区域/重定向语义。

    端点 URL 是唯一外发目的地真源；请求/画像不得携带其他 base URL。
    重定向默认拒绝（allow_redirect=False），与 M01 RedirectGuard 对齐。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    ref: str
    base_url: str
    region: str | None = None
    allow_redirect: bool = False


@dataclass(frozen=True)
class ResolvedProvider:
    """路由解析结果：端点、secret 引用、区域与提供商画像（网关→适配器传递）。

    解析后请求载荷不包含端点/密钥；适配器只使用本结构中的字段。
    """

    endpoint: ProviderEndpoint
    secret_ref: str
    provider: ProviderProfile | None = None


class EmbeddingSpaceMeta(BaseModel):
    """Embedding 已验证向量空间元数据（响应/审计回传，不含 secret 与原文）。

    冻结契约 08：embedding 能力要求维数 > 0 且绑定 space；distance/metric
    同属空间身份，三者任一不同即不可比较、不可隐式回退。本对象只承载
    可脱敏的最小元数据：空间名、维度、度量、画像修订与观测供应商修订。
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    space: str
    dimensions: int = Field(gt=0)
    metric: str
    profile_id: UUID | None = None
    profile_revision: int | None = Field(default=None, ge=1)
    model_revision: str | None = None
    observed_provider_revision: str | None = None


class ModelProfile(BaseModel):
    """模型画像：能力/协议/参数边界/价格/向量空间/数据等级（M04 发布固定）。

    冻结契约字段齐备：revision/provider_ref/external_model_id/
    observed_provider_revision/stream/schema 支持/context_window/
    embedding_dim/metric/token_count_method/batch_limit/concurrency/quota/
    price_ref/fallback_refs。保留 provider/model/api_endpoint 兼容字段
    （无提供商目录注入时作为内联画像使用）。
    """

    model_config = ConfigDict(frozen=True)

    profile_id: UUID
    revision: int = Field(default=1, ge=1)
    kind: ModelKind
    provider_ref: str | None = None
    provider: str
    model: str
    external_model_id: str | None = None
    observed_provider_revision: str | None = None
    api_endpoint: str
    secret_ref: str | None = None
    region: str | None = None
    timeout_seconds: int = Field(default=60, ge=1, le=600)
    context_window: int | None = Field(default=None, ge=1)
    max_input_tokens: int = Field(default=8192, ge=1)
    max_output_tokens: int = Field(default=4096, ge=1)
    hard_max_input_tokens: int | None = Field(default=None, ge=1)
    hard_max_output_tokens: int | None = Field(default=None, ge=1)
    input_schema_supported: bool = False
    output_schema_supported: bool = False
    stream_supported: bool = False
    embedding_space: str | None = None
    embedding_metric: str | None = None
    embedding_dimensions: int | None = None
    max_batch_size: int = Field(default=16, ge=1)
    batch_limit: int | None = Field(default=None, ge=1)
    token_count_method: str = "conservative_chars"
    concurrency_limit: int = Field(default=1, ge=1)
    rate_limit_per_minute: int = Field(default=60, ge=1)
    quota_policy_ref: str | None = None
    fallback_refs: tuple[UUID, ...] = ()
    approved_purposes: tuple[str, ...] = ()
    data_classes: tuple[DataLevel, ...] = ()
    data_level_ceiling: DataLevel = DataLevel.D2_INTERNAL
    price_revision: int = Field(ge=1)
    priority: int = Field(default=100, ge=0)

    @model_validator(mode="after")
    def _validate_embedding_meta(self) -> "ModelProfile":
        """校验/归一化向量空间元数据（Embedding 必填口径、非 Embedding 禁伪造）。

        冻结契约 08 要求 Embedding 画像绑定 space 且维数 > 0；非 Embedding
        画像不得携带 embedding_space/dimensions/metric。

        WP-016 已验收画像只声明 space+dimensions，未声明 metric。为不推翻
        既有已验收行为，这里对缺省 metric 的 Embedding 画像归一为平台
        基线 ``cosine``（仍要求 space 非空、维数 > 0 在调用前校验）；该
        归一值同样进入响应/审计的向量空间元数据，保证回退比较可追溯。

        返回:
            ModelProfile: 归一化后的画像（非 Embedding 原样返回）。

        异常:
            ValueError: 空串 space/metric、维数 <= 0 或非 Embedding 伪造字段。
        """
        if self.kind != ModelKind.EMBEDDING:
            if any(
                value is not None
                for value in (
                    self.embedding_space,
                    self.embedding_dimensions,
                    self.embedding_metric,
                )
            ):
                raise ValueError(
                    "非 Embedding 画像不得携带 embedding_space/dimensions/metric"
                )
            return self
        space = self.embedding_space
        metric = self.embedding_metric
        if space is not None:
            space = space.strip()
            if not space:
                raise ValueError("Embedding 画像 embedding_space 不得为空串")
        if metric is not None:
            metric = metric.strip().lower()
            if not metric:
                raise ValueError("Embedding 画像 embedding_metric 不得为空串")
        if self.embedding_dimensions is not None and self.embedding_dimensions <= 0:
            raise ValueError("Embedding 画像 embedding_dimensions 必须 > 0")
        if metric is None:
            # 平台基线度量（兼容 WP-016 未声明 metric 的已验收画像）。
            metric = "cosine"
        # pydantic v2 的 after 模型校验器只接受返回 self（返回新对象仅在
        # 赋值校验场景生效且会告警）；对冻结模型用 object.__setattr__ 归一。
        if space != self.embedding_space:
            object.__setattr__(self, "embedding_space", space)
        if metric != self.embedding_metric:
            object.__setattr__(self, "embedding_metric", metric)
        return self

    def embedding_space_meta(self) -> EmbeddingSpaceMeta | None:
        """返回已验证向量空间元数据；元数据不完整或非 Embedding 返回 None。

        返回:
            EmbeddingSpaceMeta | None: 空间/维度/度量齐备时的元数据对象。
        """
        if (
            self.kind != ModelKind.EMBEDDING
            or not self.embedding_space
            or not self.embedding_dimensions
            or self.embedding_dimensions <= 0
            or not self.embedding_metric
        ):
            return None
        return EmbeddingSpaceMeta(
            space=self.embedding_space,
            dimensions=self.embedding_dimensions,
            metric=self.embedding_metric,
            profile_id=self.profile_id,
            profile_revision=self.revision,
            model_revision=self.observed_provider_revision,
            observed_provider_revision=self.observed_provider_revision,
        )

    @property
    def capability(self) -> ModelKind:
        """冻结契约 capability 字段（本实现以 kind 承载能力枚举）。

        返回: ModelKind: 模型能力类型。
        """
        return self.kind

    @property
    def effective_batch_limit(self) -> int:
        """批量上限：batch_limit 优先，未设置时回退 max_batch_size。

        返回: int: 生效的批量上限。
        """
        return self.batch_limit if self.batch_limit is not None else self.max_batch_size

    def effective_max_input(self) -> int:
        """输入 token 上限：平台硬限制封顶画像声明值。

        返回: int: 生效的输入上限（min(声明值, 硬限制)）。
        """
        if self.hard_max_input_tokens is None:
            return self.max_input_tokens
        return min(self.max_input_tokens, self.hard_max_input_tokens)

    def effective_max_output(self) -> int:
        """输出 token 上限：平台硬限制封顶画像声明值。

        返回: int: 生效的输出上限（min(声明值, 硬限制)）。
        """
        if self.hard_max_output_tokens is None:
            return self.max_output_tokens
        return min(self.max_output_tokens, self.hard_max_output_tokens)


class ModelRequest(BaseModel):
    """模型调用请求：携带治理上下文（租户/主体/用途/分级/路由）。

    请求只携带画像引用与载荷；禁止携带 api key/base URL（pydantic 校验
    直接拒绝），禁止自证 tenant/roles 等安全字段——这些来自可信身份端口。
    """

    model_config = ConfigDict(frozen=True)

    request_id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    principal_id: UUID | None = None
    agent_ref: str | None = None
    profile_id: UUID | None = None
    kind: ModelKind
    payload: dict[str, Any]
    data_level: DataLevel = DataLevel.D2_INTERNAL
    purpose: str | None = None
    object_version: str | None = None
    reservation_id: UUID | None = None
    json_schema: dict[str, Any] | None = None
    trace_id: UUID | None = None
    root_run_id: UUID | None = None

    @model_validator(mode="after")
    def _reject_credentials_in_payload(self) -> "ModelRequest":
        """拒绝载荷中的凭据/端点/身份自证/模型覆盖字段（fail-closed 边界）。

        model 亦在拒绝清单（F1 整改）：统一模型参数必须由画像注入，
        载荷携带同名字段会导致供应商按覆盖名计费而 M02 按画像价格版本
        结算（计费/价格版本错配），构造期即拒绝。

        返回:
            ModelRequest: 校验通过的原请求。

        异常:
            ValueError: 载荷携带禁止字段时拒绝构造（调用方可见为参数错误）。
        """
        forbidden = [
            key
            for key in (
                "api_key",
                "base_url",
                "api_endpoint",
                "tenant_id",
                "roles",
                "model",
            )
            if key in self.payload
        ]
        if forbidden:
            raise ValueError(f"请求载荷禁止携带安全/覆盖字段: {forbidden}")
        return self


class ModelResponse(BaseModel):
    """模型响应：统一结果/用量/成本（成本经 M02 结算）。

    partial=True 表示流中断/部分输出；usage_status 记录结算状态
    （settled/pending/released），费用未知绝不伪造零。
    """

    model_config = ConfigDict(frozen=True)

    response_id: UUID = Field(default_factory=uuid4)
    request_id: UUID
    profile_id: UUID
    model: str
    content: str | None = None
    structured: dict[str, Any] | None = None
    vectors: list[list[float]] | None = None
    scores: list[float] | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost: tuple[str, str] | None = None
    latency_ms: int = 0
    finished_at: datetime | None = None
    partial: bool = False
    finish_reason: str | None = None
    provider_request_id: str | None = None
    usage_status: str = "settled"


class CapabilityModelResponse(ModelResponse):
    """Embedding/Reranker 规范化响应（WP-017 扩展字段，基类字段集保持稳定）。

    冻结基类 ``ModelResponse`` 的字段集不得增删（WP-016 合同测试锁定）；
    WP-017 需要的向量空间元数据、重排索引、用量来源与价格 revision 以
    子类扩展承载，网关对 Embedding/Reranker（及 chat）统一返回本子类，
    基类兼容（isinstance 成立），审计可核对，不含原文/secret。
    """

    embedding_space: EmbeddingSpaceMeta | None = None
    rerank_indices: list[int] | None = None
    usage_source: str = "provider"
    price_revision: int | None = None
    batch_size: int | None = None


class RerankCandidate(BaseModel):
    """重排候选：索引 + 分数 + 分数来源。

    ``score_source`` 显式区分外部重排分数（reranker）与既有 RRF 融合分
    （rrf），来源必须可区分，禁止把 RRF 融合分冒充重排分数。
    """

    model_config = ConfigDict(frozen=True)

    index: int = Field(ge=0)
    score: float
    score_source: str


class RerankOutcome(BaseModel):
    """重排结果（含受控 RRF 降级记录；降级绝不冒充重排分数）。

    ``source`` 为 ``reranker`` 时是经验证的外部重排结果；为 ``rrf`` 时是
    既有融合分降级（``degraded=True``，候选 ``score_source=rrf``）；
    ``rerank_required=True`` 时失败直接阻塞（不产生本对象）。
    """

    model_config = ConfigDict(frozen=True)

    response: ModelResponse | None = None
    candidates: tuple[RerankCandidate, ...] = ()
    degraded: bool = False
    rerank_required: bool = True
    source: str
    degradation_reason: str | None = None
    error_code: str | None = None


class StreamEvent(BaseModel):
    """网关流事件（specs/contracts/07 SSE 契约：data 为脱敏 JSON）。

    事件名与 07 词汇对齐：token.delta / usage.updated / done / error /
    partial。seq 单调递增，供外层组装 root:seq 事件 ID。
    """

    model_config = ConfigDict(frozen=True)

    event: str
    data: dict[str, Any] = Field(default_factory=dict)
    seq: int = Field(default=0, ge=0)


@dataclass(frozen=True)
class AttemptRecord:
    """同预留内中间尝试的对账登记（F6 整改：未知费用可追溯、重复计费可核对）。

    适配器级重试（5xx/网络/超时/429）与流式首输出前重试的每次中间尝试
    都可能产生未知费用；网关逐条登记（attempt_no 1 起、outcome 为可诊断
    分类、at 为单调时钟），供 M02 对账口径扩展合并后落账。未知费用
    绝不伪造零——登记先行，结算口径由 M02 合并版补齐。
    """

    request_id: UUID
    profile_id: UUID
    attempt_no: int
    outcome: str
    at: float


class GatewayError(DomainError):
    """网关领域错误：稳定错误码 + 可重试分类 + 关联 ID（可诊断追溯）。

    错误结构对调用方稳定（code/message/retryable/details），不含堆栈、
    secret 与 payload 原文；details 首项固定为关联 ID。
    """

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        correlation_id: UUID | None = None,
        details: list[ErrorDetail] | None = None,
        retryable: bool | None = None,
    ) -> None:
        """构造网关错误（关联 ID 归一为明细首项）。

        参数:
            code: 冻结错误码。
            message: 脱敏消息（不含原文/secret/堆栈）。
            correlation_id: 关联 ID（请求 ID；None 时自动生成）。
            details: 可选明细列表（结构保持稳定）。
            retryable: 显式覆盖默认可重试分类；None 时按 code 默认值。
        """
        correlation_id = correlation_id or uuid4()
        merged = [ErrorDetail(type="correlation_id", message=str(correlation_id))]
        merged.extend(list(details or []))
        super().__init__(code, message, merged, retryable)
        self.correlation_id = correlation_id


class ProviderAdapter(Protocol):
    """提供商适配器协议：统一 HTTP 传输边界（测试可注入本地传输）。

    适配器只使用 ResolvedProvider（端点/secret 引用），请求载荷不含
    端点与密钥；错误分类矩阵见 adapter.py 模块说明。
    """

    def execute(
        self,
        profile: ModelProfile,
        resolved: ResolvedProvider,
        payload: dict[str, Any],
        *,
        correlation_id: UUID | None = None,
        should_cancel: Any = None,
        on_attempt: Callable[[int, str], None] | None = None,
    ) -> dict[str, Any]:
        """执行一次提供商非流式调用并返回规范化响应载荷。

        参数:
            profile: 模型画像（超时/端点/能力）。
            resolved: 路由解析结果（端点/secret 引用）。
            payload: OpenAI 兼容请求体（不含端点/密钥）。
            correlation_id: 关联 ID（错误与审计贯穿）。
            should_cancel: 可选取消探针（Callable[[], bool]）。
            on_attempt: 可选中间尝试回调（F6）：每次被放弃的尝试
                (attempt_no, outcome) 触发，供网关登记对账（unknown 费用
                可追溯）；outcome 为 timeout/network/server_error/rate_limit。

        返回:
            dict: 提供商响应 JSON。

        异常:
            GatewayError: PROVIDER_AUTH/PROVIDER_UNAVAILABLE/RATE_LIMIT/
                MODEL_SCHEMA_INVALID/EFFECT_UNKNOWN。
        """
        ...

    def stream(
        self,
        profile: ModelProfile,
        resolved: ResolvedProvider,
        payload: dict[str, Any],
        *,
        correlation_id: UUID | None = None,
        should_cancel: Any = None,
    ) -> Any:
        """执行一次提供商流式调用并迭代 SSE 事件（dict: event/data）。

        参数:
            profile: 模型画像（超时/端点/能力）。
            resolved: 路由解析结果（端点/secret 引用）。
            payload: OpenAI 兼容请求体（不含端点/密钥）。
            correlation_id: 关联 ID（错误与审计贯穿）。
            should_cancel: 可选取消探针（Callable[[], bool]）。

        返回:
            Iterator[dict]: {"event": delta|done|usage, "data": {...}}。

        异常:
            GatewayError: 状态码分类同 execute；流中断/超时抛 StreamInterrupted。
        """
        ...
