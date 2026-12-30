"""M03 模型网关模块包（WP-016 交付）。

归属: src/industrial_ai/platform/model_gateway/__init__.py；分层契约见 specs/02 与 specs/contracts。
公开：契约对象、端点/提供商目录、限流器、schema 校验、治理装配、
HTTPX 适配器与统一网关。
"""

from industrial_ai.platform.model_gateway.adapter import (
    HttpxProviderAdapter,
    SecretProvider,
    StreamInterrupted,
)
from industrial_ai.platform.model_gateway.contracts import (
    AttemptRecord,
    CapabilityModelResponse,
    EmbeddingSpaceMeta,
    GatewayError,
    ModelKind,
    ModelProfile,
    ModelRequest,
    ModelResponse,
    ProviderAdapter,
    ProviderEndpoint,
    ProviderProfile,
    ProviderProtocol,
    RerankCandidate,
    RerankOutcome,
    ResolvedProvider,
    StreamEvent,
)
from industrial_ai.platform.model_gateway.egress_control import OutboundGuard
from industrial_ai.platform.model_gateway.embedding_rerank import (
    EmbeddingApiAdapter,
    RerankerApiAdapter,
    resolve_endpoint_path,
)
from industrial_ai.platform.model_gateway.endpoints import (
    EndpointRegistry,
    ProviderCatalog,
)
from industrial_ai.platform.model_gateway.gateway import (
    GatewayPolicyPort,
    ModelGateway,
    ModelStream,
)
from industrial_ai.platform.model_gateway.governance import StandardGovernancePort
from industrial_ai.platform.model_gateway.rate_limit import RateLimiter
from industrial_ai.platform.model_gateway.routing import RoutePolicy
from industrial_ai.platform.model_gateway.schema_validation import (
    SchemaValidationError,
    validate_instance,
)

__all__ = [
    "AttemptRecord",
    "CapabilityModelResponse",
    "EmbeddingApiAdapter",
    "EmbeddingSpaceMeta",
    "EndpointRegistry",
    "GatewayError",
    "GatewayPolicyPort",
    "HttpxProviderAdapter",
    "ModelGateway",
    "ModelKind",
    "ModelProfile",
    "ModelRequest",
    "ModelResponse",
    "ModelStream",
    "OutboundGuard",
    "ProviderAdapter",
    "ProviderCatalog",
    "ProviderEndpoint",
    "ProviderProfile",
    "ProviderProtocol",
    "RateLimiter",
    "RerankCandidate",
    "RerankOutcome",
    "RerankerApiAdapter",
    "ResolvedProvider",
    "RoutePolicy",
    "SchemaValidationError",
    "SecretProvider",
    "StandardGovernancePort",
    "StreamEvent",
    "StreamInterrupted",
    "resolve_endpoint_path",
    "validate_instance",
]
