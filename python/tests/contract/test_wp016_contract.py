"""S02/WP-016 契约轨测试（M03-FUNC/M03-EDGE：契约对象字段/边界/枚举封闭）。

验证冻结契约对象的构造边界与错误结构稳定性：
- ModelProfile/ProviderProfile 字段约束（超时上下限/price_revision/
  revision/批量/并发/协议枚举/未知字段拒绝）；
- ModelRequest 冻结 + 载荷禁止凭据/身份自证字段；
- ModelResponse/StreamEvent 冻结与字段稳定（错误码/关联 ID/重试分类）；
- 端点注册表与提供商目录的 fail-closed 语义；
- GatewayError problem 结构与可重试分类（05 契约错误口径）。
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    EndpointRegistry,
    GatewayError,
    ModelKind,
    ModelProfile,
    ModelRequest,
    ModelResponse,
    OutboundGuard,
    ProviderCatalog,
    ProviderEndpoint,
    ProviderProfile,
    ProviderProtocol,
    StreamEvent,
)
from industrial_ai.platform.security import DataLevel

pytestmark = pytest.mark.contract


def _test_guard() -> OutboundGuard:
    """构造离线测试用出站守卫（llm.test 固定解析为公网地址）。

    返回:
        OutboundGuard: 注入 stub resolver 的守卫。
    """
    return OutboundGuard(resolver=lambda host: ["93.184.216.34"] if host == "llm.test" else [])


def _profile(**overrides):
    """构造契约测试画像（默认字段合法）。

    参数: overrides: 覆盖字段。
    """
    base = dict(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider="openai",
        model="gpt-x",
        api_endpoint="https://llm.test/v1",
        price_revision=1,
    )
    base.update(overrides)
    return ModelProfile(**base)


def test_model_profile_field_bounds_enforced() -> None:
    """M03-FUNC：画像超时/价格版本/批量/并发/修订字段边界校验生效。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(ValidationError):
        _profile(timeout_seconds=0)
    with pytest.raises(ValidationError):
        _profile(timeout_seconds=601)
    with pytest.raises(ValidationError):
        _profile(price_revision=0)
    with pytest.raises(ValidationError):
        _profile(revision=0)
    with pytest.raises(ValidationError):
        _profile(max_batch_size=0)
    with pytest.raises(ValidationError):
        _profile(batch_limit=0)
    with pytest.raises(ValidationError):
        _profile(concurrency_limit=0)
    with pytest.raises(ValidationError):
        _profile(max_input_tokens=0)
    with pytest.raises(ValidationError):
        _profile(kind="unknown-kind")


def test_provider_profile_contract_fields() -> None:
    """M03-FUNC：ProviderProfile 冻结契约字段齐备，未知字段/非法协议拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    provider = ProviderProfile(
        provider_id=uuid4(),
        revision=1,
        allowed_endpoint_ref="ep:openai",
        secret_ref="sec:openai",
        region="cn-east",
        approved_purposes=("qa",),
        data_classes=(DataLevel.D2_INTERNAL,),
        enabled=True,
    )
    assert provider.protocol == ProviderProtocol.OPENAI_COMPATIBLE
    with pytest.raises(ValidationError):
        ProviderProfile(
            provider_id=uuid4(),
            revision=1,
            allowed_endpoint_ref="ep:x",
            secret_ref="sec:x",
            unknown_field="x",
        )
    with pytest.raises(ValidationError):
        ProviderProfile(
            provider_id=uuid4(),
            revision=0,
            allowed_endpoint_ref="ep:x",
            secret_ref="sec:x",
        )


def test_model_request_frozen_and_credentials_rejected() -> None:
    """M03-EDGE：请求冻结（不可变）；载荷凭据/身份字段拒绝（fail-closed）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    request = ModelRequest(
        tenant_id=uuid4(),
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "x"}]},
    )
    with pytest.raises(ValidationError):
        request.tenant_id = uuid4()  # 冻结对象禁止原地修改
    for bad_key in (
        "api_key",
        "base_url",
        "api_endpoint",
        "tenant_id",
        "roles",
        "model",
    ):
        with pytest.raises(ValueError):
            ModelRequest(
                tenant_id=uuid4(),
                profile_id=uuid4(),
                kind=ModelKind.CHAT,
                payload={"messages": [{"role": "user", "content": "x"}], bad_key: "evil"},
            )


def test_model_response_frozen_stable_fields() -> None:
    """M03-FUNC：响应冻结，字段集稳定（含 partial/usage_status/provider 请求 ID）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    response = ModelResponse(
        request_id=uuid4(),
        profile_id=uuid4(),
        model="gpt-x",
        content="ok",
        input_tokens=1,
        output_tokens=2,
        cost=("0.001", "CNY"),
        finished_at=datetime.now(UTC),
        partial=False,
        usage_status="settled",
    )
    data = response.model_dump()
    expected = {
        "response_id",
        "request_id",
        "profile_id",
        "model",
        "content",
        "structured",
        "vectors",
        "scores",
        "input_tokens",
        "output_tokens",
        "cost",
        "latency_ms",
        "finished_at",
        "partial",
        "finish_reason",
        "provider_request_id",
        "usage_status",
    }
    assert set(data) == expected
    with pytest.raises(ValidationError):
        response.request_id = uuid4()  # 冻结对象禁止原地修改


def test_stream_event_structure_stable() -> None:
    """M03-FUNC：流事件结构稳定（event/data/seq），data 为纯 JSON 可序列化。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    event = StreamEvent(event="token.delta", data={"content": "x"}, seq=1)
    assert event.model_dump() == {"event": "token.delta", "data": {"content": "x"}, "seq": 1}
    with pytest.raises(ValidationError):
        StreamEvent(event="token.delta", data={}, seq=-1)


def test_gateway_error_problem_structure_and_retry_classification() -> None:
    """M03-FUNC：网关错误 problem 稳定（code/message/retryable/details+关联 ID）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    correlation = uuid4()
    rate = GatewayError(ErrorCode.RATE_LIMIT, "限流", correlation)
    problem = rate.to_problem()
    assert problem["code"] == "RATE_LIMIT"
    assert problem["retryable"] is True
    assert problem["details"][0] == {"type": "correlation_id", "message": str(correlation)}
    auth = GatewayError(ErrorCode.PROVIDER_AUTH, "无授权", correlation)
    assert auth.to_problem()["retryable"] is False
    assert "traceback" not in json_dumps(rate.to_problem())


def json_dumps(value) -> str:
    """JSON 序列化辅助（problem 结构不含非 JSON 类型）。

    参数: value: 任意可序列化值。返回: str: JSON 文本。
    """
    import json

    return json.dumps(value, default=str)


def test_endpoint_registry_unknown_ref_fail_closed() -> None:
    """M03-EDGE：端点引用未注册 → PROVIDER_UNAVAILABLE（不猜测补全）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    registry = EndpointRegistry(guard=_test_guard())
    with pytest.raises(DomainError) as exc:
        registry.resolve("ep:missing")
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    registry.register(ProviderEndpoint(ref="ep:x", base_url="https://llm.test/v1"))
    assert registry.resolve("ep:x").base_url == "https://llm.test/v1"


def test_provider_catalog_disabled_or_missing_provider() -> None:
    """M03-EDGE：提供商停用/未登记 → PROVIDER_UNAVAILABLE（fail-closed）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    registry = EndpointRegistry(guard=_test_guard())
    registry.register(ProviderEndpoint(ref="ep:openai", base_url="https://llm.test/v1"))
    catalog = ProviderCatalog(registry=registry)
    catalog.register(
        "openai",
        ProviderProfile(
            provider_id=uuid4(),
            allowed_endpoint_ref="ep:openai",
            secret_ref="sec:openai",
            enabled=False,
        ),
    )
    profile = _profile(provider_ref="openai")
    with pytest.raises(DomainError) as exc:
        catalog.resolve(profile)
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE


def test_provider_catalog_inline_fallback_explicit_only() -> None:
    """M03-EDGE（F9 整改）：内联端点回退默认禁用，仅显式启用（生产硬闸）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    registry = EndpointRegistry(guard=_test_guard())
    registry.register(ProviderEndpoint(ref="ep:openai", base_url="https://llm.test/v1"))
    unknown = _profile(provider_ref="missing")
    # 缺省：内联回退禁用 → PROVIDER_UNAVAILABLE（生产禁绕过审批）。
    strict_catalog = ProviderCatalog(registry=registry)
    with pytest.raises(DomainError) as exc:
        strict_catalog.resolve(unknown)
    assert exc.value.code == ErrorCode.PROVIDER_UNAVAILABLE
    # 显式启用（测试/单机基线）：secret 引用回退画像 provider 名。
    baseline_catalog = ProviderCatalog(registry=registry, allow_inline=True)
    assert baseline_catalog.resolve(unknown).secret_ref == "openai"
