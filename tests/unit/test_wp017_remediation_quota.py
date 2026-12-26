"""DS-0036 D-034-01 回归测试：配额 acquire 失败不得 release 外层槽位。

覆盖 A09 域对 gateway.py 配额生命周期修复的独立断言：
- quota_acquire 抛 QUOTA_EXCEEDED（被拒）时 quota_release 调用次数为 0，
  且不产生任何 HTTP 调用（被拒调用不触碰外层已占槽位）；
- acquire 成功后 release 恰好一次（成功路径对称）；
- 非流式 invoke 与流式 ModelStream 两条路径同样遵守「仅 acquire 成功才 release」；
- 预算预留/释放生命周期与既有门禁不回退。
"""
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    GatewayPolicyPort,
    HttpxProviderAdapter,
    ModelGateway,
    ModelKind,
    ModelProfile,
    ModelRequest,
    OutboundGuard,
    SecretProvider,
)
from industrial_ai.platform.resources import PriceRegistry, PriceRevision

pytestmark = pytest.mark.unit

TENANT = uuid4()
NOW = datetime(2026, 12, 26, 0, 0, tzinfo=UTC)
KEY = "sk-wp017-remediation-test"


def _guard() -> OutboundGuard:
    """构造离线出站守卫（仅 llm.test 解析为公网地址，无真实网络）。"""
    return OutboundGuard(
        resolver=lambda host: ["93.184.216.34"] if host == "llm.test" else []
    )


class _QuotaRecorder:
    """配额钩子记录器：deny=True 时 acquire 抛 QUOTA_EXCEEDED（并发已满）。"""

    def __init__(self, *, deny: bool) -> None:
        self.deny = deny
        self.acquires = 0
        self.releases = 0
        self.reserves = 0
        self.releases_budget = 0

    def policy(self) -> GatewayPolicyPort:
        """装配记录型治理端口（其余钩子为最小无副作用实现）。

        配额 acquire 按 deny 标志拒绝或放行，release 仅计数（断言对称性）。
        """

        def acquire(tenant_id, profile) -> None:
            self.acquires += 1
            if self.deny:
                raise DomainError(
                    ErrorCode.QUOTA_EXCEEDED, "并发配额已满", retryable=False
                )

        def release(tenant_id, profile) -> None:
            self.releases += 1

        def reserve(request, profile) -> object:
            self.reserves += 1
            return object()

        def release_budget(request, profile, reservation) -> None:
            self.releases_budget += 1

        return GatewayPolicyPort(
            egress_checker=lambda request, profile: None,
            budget_checker=lambda request, profile: None,
            reserve=reserve,
            settle=lambda request, profile, reservation, response: None,
            release=release_budget,
            settle_pending=lambda request, profile, reservation, reason: None,
            audit=lambda *args, **kwargs: None,
            quota_acquire=acquire,
            quota_release=release,
        )


def _profile(kind: ModelKind) -> ModelProfile:
    """构造 Embedding 或 Chat 画像（price_revision=1，端点经守卫校验）。"""
    base = dict(
        profile_id=uuid4(),
        kind=kind,
        provider="emb",
        model="embed-a" if kind == ModelKind.EMBEDDING else "gpt-x",
        api_endpoint="https://llm.test/v1",
        max_input_tokens=100,
        price_revision=1,
    )
    if kind == ModelKind.EMBEDDING:
        base.update(
            embedding_space="space-quota",
            embedding_dimensions=4,
            max_batch_size=2,
        )
    return ModelProfile(**base)


def _prices(profile: ModelProfile) -> PriceRegistry:
    """为画像注册 CNY 价格 revision 1（Embedding input_per_1k=0.002）。"""
    registry = PriceRegistry(FrozenClock(NOW))
    registry.register(
        PriceRevision(
            revision=1,
            model_profile_id=profile.profile_id,
            currency="CNY",
            input_per_1k=Decimal("0.002"),
            output_per_1k=Decimal("0"),
            effective_at=NOW,
        )
    )
    return registry


def _gateway(profile: ModelProfile, recorder: _QuotaRecorder, handler=None):
    """装配网关（MockTransport 复用真实协议栈，零外网）。"""
    if handler is None:

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"data": [], "results": []})

    adapter = HttpxProviderAdapter(
        SecretProvider(lambda ref: KEY if ref else None),
        transport=httpx.MockTransport(handler),
        egress_guard=_guard(),
        sleep_fn=lambda _seconds: None,
        jitter=lambda: 0.0,
    )
    return ModelGateway(
        adapter,
        [profile],
        _prices(profile),
        recorder.policy(),
        SecretProvider(lambda ref: KEY),
        egress_guard=_guard(),
        now_fn=lambda: NOW,
    )


def test_invoke_quota_acquire_rejected_never_releases_outer_slot() -> None:
    """D-034-01：invoke 的 quota_acquire 被拒 → release=0、零 HTTP、预留仍释放。

    被拒调用未占用槽位，不得触碰外层已占槽位；预算预留仍按失败路径释放。
    """
    profile = _profile(ModelKind.EMBEDDING)
    recorder = _QuotaRecorder(deny=True)
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "model": "embed-a",
                "data": [{"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]}],
                "usage": {"prompt_tokens": 5},
            },
        )

    gateway = _gateway(profile, recorder, handler)
    request = ModelRequest(
        tenant_id=TENANT,
        profile_id=profile.profile_id,
        kind=ModelKind.EMBEDDING,
        payload={"input": ["x"]},
    )
    with pytest.raises(DomainError) as exc:
        gateway.invoke(request)
    assert exc.value.code == ErrorCode.QUOTA_EXCEEDED
    assert recorder.acquires == 1
    assert recorder.releases == 0, "被拒调用不得 release 外层已占槽位"
    assert calls == [], "被拒调用不得产生 HTTP 调用"
    assert recorder.reserves == 1 and recorder.releases_budget == 1


def test_invoke_quota_acquire_success_releases_exactly_once() -> None:
    """D-034-01：invoke acquire 成功后 release 恰好一次（成功路径对称）。

    成功路径释放本调用占用，不泄露槽位、不重复释放。
    """
    profile = _profile(ModelKind.EMBEDDING)
    recorder = _QuotaRecorder(deny=False)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "embed-a",
                "data": [{"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]}],
                "usage": {"prompt_tokens": 5},
            },
        )

    gateway = _gateway(profile, recorder, handler)
    response = gateway.invoke(
        ModelRequest(
            tenant_id=TENANT,
            profile_id=profile.profile_id,
            kind=ModelKind.EMBEDDING,
            payload={"input": ["x"]},
        )
    )
    assert response.vectors == [[0.1, 0.2, 0.3, 0.4]]
    assert recorder.acquires == 1 and recorder.releases == 1
    assert recorder.releases_budget == 0


def test_stream_quota_acquire_rejected_never_releases_outer_slot() -> None:
    """D-034-01：流式路径 quota_acquire 被拒 → release=0、零 HTTP。

    ModelStream._stream_attempt 与 invoke 同样遵循仅 acquire 成功才 release。
    """
    profile = _profile(ModelKind.CHAT)
    recorder = _QuotaRecorder(deny=True)
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, content=b"data: [DONE]\n\n")

    gateway = _gateway(profile, recorder, handler)
    request = ModelRequest(
        tenant_id=TENANT,
        profile_id=profile.profile_id,
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "x"}]},
    )
    with pytest.raises(DomainError) as exc:
        list(gateway.stream(request))
    assert exc.value.code == ErrorCode.QUOTA_EXCEEDED
    assert recorder.acquires == 1 and recorder.releases == 0
    assert calls == []
    assert recorder.reserves == 1 and recorder.releases_budget == 1
