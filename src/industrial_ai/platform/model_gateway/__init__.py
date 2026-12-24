"""M03 模型网关模块包（WP-016/017 交付）。

归属: src/industrial_ai/platform/model_gateway/__init__.py；分层契约见 specs/02 与 specs/contracts。
"""
from industrial_ai.platform.model_gateway.adapter import (
    HttpxProviderAdapter,
    SecretProvider,
)
from industrial_ai.platform.model_gateway.contracts import (
    ModelKind,
    ModelProfile,
    ModelRequest,
    ModelResponse,
    ProviderAdapter,
)
from industrial_ai.platform.model_gateway.gateway import (
    GatewayPolicyPort,
    ModelGateway,
)

__all__ = [
    "GatewayPolicyPort",
    "HttpxProviderAdapter",
    "ModelGateway",
    "ModelKind",
    "ModelProfile",
    "ModelRequest",
    "ModelResponse",
    "ProviderAdapter",
    "SecretProvider",
]
