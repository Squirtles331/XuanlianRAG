"""M03 模型网关契约（specs/modules/M03 冻结对象）。

契约对象：ModelRequest、ModelResponse、ModelProfile、ProviderAdapter。
全部模型能力（LLM/Embedding/Reranker；OCR/VLM 按 P1 授权）经统一网关，
禁止本地模型（ADR02）。
"""
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from industrial_ai.platform.security.contracts import DataLevel


class ModelKind(StrEnum):
    """模型能力类型（网关统一路由依据）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    CHAT = "chat"
    EMBEDDING = "embedding"
    RERANKER = "reranker"
    VLM = "vlm"
    OCR = "ocr"
    JUDGE = "judge"


class ModelProfile(BaseModel):
    """模型画像：能力/协议/参数边界/价格/向量空间/数据等级（M04 发布固定）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    profile_id: UUID
    kind: ModelKind
    provider: str
    model: str
    api_endpoint: str
    timeout_seconds: int = Field(default=60, ge=1, le=600)
    max_input_tokens: int = Field(default=8192, ge=1)
    max_output_tokens: int = Field(default=4096, ge=1)
    embedding_space: str | None = None
    embedding_dimensions: int | None = None
    max_batch_size: int = Field(default=16, ge=1)
    data_level_ceiling: DataLevel = DataLevel.D2_INTERNAL
    price_revision: int = Field(ge=1)
    priority: int = Field(default=100, ge=0)


class ModelRequest(BaseModel):
    """模型调用请求：携带治理上下文（租户/分级/预算预留）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    model_config = ConfigDict(frozen=True)

    request_id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    profile_id: UUID
    kind: ModelKind
    payload: dict[str, Any]
    data_level: DataLevel = DataLevel.D2_INTERNAL
    reservation_id: UUID | None = None
    json_schema: dict[str, Any] | None = None
    trace_id: UUID | None = None


class ModelResponse(BaseModel):
    """模型响应：统一结果/用量/成本（成本经 M02 结算）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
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


class ProviderAdapter(Protocol):
    """提供商适配器协议：统一 HTTP 传输边界（测试可注入本地传输）。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def execute(
        self, profile: ModelProfile, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """执行一次提供商 HTTP 调用并返回规范化响应载荷。

        参数:
            profile: 模型画像（端点/超时）。
            payload: OpenAI 兼容请求体。

        返回:
            dict: 提供商响应 JSON。

        异常:
            DomainError: PROVIDER_AUTH/PROVIDER_UNAVAILABLE/RATE_LIMIT。
        """
        ...
