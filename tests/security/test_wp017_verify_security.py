"""DS-0034 STEP-034 WP-017 独立安全/边界验证（SECURITY 轨：M03-EDGE）。

期望值取自冻结 M03-R02 与 execution/TEST_CASES.json 的 M03-EDGE：429/401/
403/断流/取消、无外发授权零传输零预留、日志/审计/异常无 secret 与原文、
并发配额扣减一致、向量维度错误与非法响应可诊断失败不假成功。

离线（MockTransport 边界，无外网、无真实 provider、无付费调用）；
不代表 MODEL 轨，不代表真实 API 三类及流式已真实验证。
"""
import json
import logging
import sys
from pathlib import Path

import httpx
import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import RateLimiter

_UNIT_DIR = Path(__file__).resolve().parents[1] / "unit"
if str(_UNIT_DIR) not in sys.path:
    sys.path.insert(0, str(_UNIT_DIR))

from _wp017_verify_support import (  # noqa: E402
    _KEY,
    TENANT,
    _build_offline_stack,
    _embed_ok,
    _expected_error,
    _json_reply,
    _make_embedding_profile,
    _make_reranker_profile,
    _rerank_ok,
)

pytestmark = pytest.mark.security

RAW_SENTINEL = "原文哨兵-DS0034-私密内容-9a7c"


def _profiles_and_payload(kind: str):
    """按能力返回 (画像, 请求载荷, 成功响应体工厂参数)。

    参数:
        kind: "embedding" 或 "reranker"。
    返回:
        tuple: (profile, payload, ok_body)。
    """
    if kind == "embedding":
        profile = _make_embedding_profile()
        payload = {"input": [RAW_SENTINEL, "第二条-私密"]}
        ok_body = _embed_ok(
            [[0.1, 0.2, 0.3, 0.4], [0.5, 0.6, 0.7, 0.8]],
            indices=[0, 1],
            usage={"prompt_tokens": 8},
        )
        return profile, payload, ok_body
    profile = _make_reranker_profile()
    payload = {"query": RAW_SENTINEL, "documents": ["文档甲-私密", "文档乙"], "top_n": 2}
    ok_body = _rerank_ok(
        [{"index": 1, "score": 0.9}, {"index": 0, "score": 0.3}],
        usage={"total_tokens": 8},
    )
    return profile, payload, ok_body


def test_m03_edge_audit_error_and_logs_have_no_secret_or_raw_text(caplog) -> None:
    """M03-EDGE：成功/失败路径的审计、异常与日志均不含 secret 与原文。

    Embedding 与 Reranker 的成功调用、维度错误/重复索引失败调用分别检查：
    审计 details、错误 message/details（to_problem）与聚合日志中不得出现
    外发原文哨兵或注入的合成 secret。
    """
    caplog.set_level(logging.DEBUG)
    rendered_parts: list[str] = []

    for kind in ("embedding", "reranker"):
        profile, payload, ok_body = _profiles_and_payload(kind)
        stack = _build_offline_stack(
            [profile], lambda request, b=ok_body: _json_reply(200, b)
        )
        stack.gateway.invoke(stack.request(profile, payload))
        rendered_parts.extend(
            json.dumps(
                {"action": a[0], "reason": a[2], "details": a[3]},
                ensure_ascii=False,
                default=str,
            )
            for a in stack.rec.audits
        )
        # 失败路径：Embedding 维度错误 / Reranker 重复索引。
        if kind == "embedding":
            bad = _embed_ok([[0.1, 0.2]], indices=[0], usage={"prompt_tokens": 3})
        else:
            bad = _rerank_ok(
                [{"index": 0, "score": 0.5}, {"index": 0, "score": 0.4}],
                usage={"total_tokens": 3},
            )
        fail_stack = _build_offline_stack(
            [profile], lambda request, b=bad: _json_reply(200, b)
        )
        request = fail_stack.request(profile, payload)
        with pytest.raises(DomainError) as excinfo:
            fail_stack.gateway.invoke(request)
        rendered_parts.append(
            json.dumps(excinfo.value.to_problem(), ensure_ascii=False, default=str)
        )
        rendered_parts.extend(
            json.dumps(
                {"action": a[0], "reason": a[2], "details": a[3]},
                ensure_ascii=False,
                default=str,
            )
            for a in fail_stack.rec.audits
        )

    combined_audit_and_error = "\n".join(rendered_parts)
    assert RAW_SENTINEL not in combined_audit_and_error
    assert "文档甲-私密" not in combined_audit_and_error
    assert _KEY not in combined_audit_and_error
    assert RAW_SENTINEL not in caplog.text
    assert _KEY not in caplog.text
    assert "Authorization" not in combined_audit_and_error


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_m03_edge_no_egress_authorization_zero_transport_zero_reservation(kind: str) -> None:
    """M03-EDGE：外发未授权（M01 拒绝）→ 零 HTTP、零预占、零结算、审计拒绝。

    两类能力都必须在 M01 外发判定拒绝后停止，不得外发原文。
    """
    profile, payload, ok_body = _profiles_and_payload(kind)

    def deny(request, current):
        """模拟 M01 外发拒绝。"""
        raise DomainError(ErrorCode.EGRESS_DENIED, "未授权外发", retryable=False)

    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(200, ok_body), egress_checker=deny
    )
    request = stack.request(profile, payload)
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    # 拒绝判定由测试注入的 M01 替身直接抛出（纯 DomainError，无 correlation details），
    # 因此这里只断言错误码/可重试性与零外发零预留的 fail-closed 终态。
    assert excinfo.value.code == ErrorCode.EGRESS_DENIED
    assert excinfo.value.retryable is False
    assert stack.requests == []
    assert stack.rec.reservations == []
    assert stack.rec.settles == []
    assert stack.rec.budget_calls == 0
    invokes = [a for a in stack.rec.audits if a[0] == "model_gateway.invoke"]
    assert invokes and invokes[-1][1] is False


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_m03_edge_missing_secret_is_auth_failure_no_transport_and_released(kind: str) -> None:
    """M03-EDGE：无可用密钥 → PROVIDER_AUTH（不可重试），零传输，预留释放。

    外发授权通过但 secret 端口返回 None：适配器在发请求前拒绝，不伪造成功。
    """
    profile, payload, ok_body = _profiles_and_payload(kind)
    stack = _build_offline_stack(
        [profile],
        lambda request: _json_reply(200, ok_body),
        secret_value=None,
    )
    request = stack.request(profile, payload)
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(excinfo.value, ErrorCode.PROVIDER_AUTH, request, retryable=False)
    assert stack.requests == []
    assert len(stack.rec.reservations) == 1
    assert len(stack.rec.releases) == 1
    assert stack.rec.settles == []


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_m03_edge_429_respects_retry_after_and_is_bounded(kind: str) -> None:
    """M03-EDGE：429 尊重 Retry-After 且重试次数有界（两类能力一致）。

    首次 429(Retry-After=0.5) → 睡眠 0.5 → 重试成功；持续 429(max_retries=1)
    → 2 次请求后 RATE_LIMIT（可重试）、登记 attempt、释放预留、零结算。
    """
    profile, payload, ok_body = _profiles_and_payload(kind)
    calls: list[int] = []

    def flaky(request: httpx.Request) -> httpx.Response:
        """首次 429 带 Retry-After，其后返回合法成功响应。"""
        calls.append(1)
        if len(calls) == 1:
            return _json_reply(429, {"error": "slow"}, headers={"Retry-After": "0.5"})
        return _json_reply(200, ok_body)

    stack = _build_offline_stack([profile], flaky, max_retries=1)
    response = stack.gateway.invoke(stack.request(profile, payload))
    assert len(calls) == 2
    assert stack.clock.sleeps == [0.5]
    assert stack.rec.attempts == [(1, "rate_limit")]
    assert len(stack.rec.settles) == 1 and stack.rec.releases == []
    assert response.input_tokens == 8

    bounded = _build_offline_stack(
        [profile],
        lambda request: _json_reply(429, {"error": "slow"}, headers={"Retry-After": "1"}),
        max_retries=1,
    )
    request = bounded.request(profile, payload)
    with pytest.raises(DomainError) as excinfo:
        bounded.gateway.invoke(request)
    _expected_error(excinfo.value, ErrorCode.RATE_LIMIT, request, retryable=True)
    assert len(bounded.requests) == 2
    assert bounded.rec.attempts == [(1, "rate_limit")]
    assert bounded.clock.sleeps == [1.0]
    assert len(bounded.rec.reservations) == 1
    assert len(bounded.rec.releases) == 1 and bounded.rec.settles == []


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_m03_edge_auth_failures_not_retried_for_both_capabilities(
    status: int, kind: str
) -> None:
    """M03-EDGE：401/403 → PROVIDER_AUTH 不可重试（max_retries 不生效）、释放。

    断言恰 1 次 HTTP、无睡眠、无 attempt 登记、零结算。
    """
    profile, payload, _ok = _profiles_and_payload(kind)
    stack = _build_offline_stack(
        [profile],
        lambda request: _json_reply(status, {"error": "auth"}),
        max_retries=3,
    )
    request = stack.request(profile, payload)
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(excinfo.value, ErrorCode.PROVIDER_AUTH, request, retryable=False)
    assert len(stack.requests) == 1
    assert stack.rec.attempts == []
    assert stack.clock.sleeps == []
    assert len(stack.rec.reservations) == 1
    assert len(stack.rec.releases) == 1 and stack.rec.settles == []


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_m03_edge_malformed_json_response_is_typed_failure_without_retry(kind: str) -> None:
    """M03-EDGE：200 但响应 JSON 被截断/非法 → MODEL_SCHEMA_INVALID，不重试。

    断流/非法响应必须可诊断失败：1 次请求、不可重试、无结算、预留释放。
    """
    profile, payload, _ok = _profiles_and_payload(kind)
    stack = _build_offline_stack(
        [profile],
        lambda request: _json_reply(
            200, raw='{"data": [', headers={"content-type": "application/json"}
        ),
        max_retries=2,
    )
    request = stack.request(profile, payload)
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(
        excinfo.value, ErrorCode.MODEL_SCHEMA_INVALID, request, retryable=False
    )
    assert len(stack.requests) == 1
    assert stack.rec.attempts == []
    assert len(stack.rec.releases) == 1 and stack.rec.settles == []


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_m03_edge_cancel_maps_to_pending_not_fake_zero_for_both(kind: str) -> None:
    """M03-EDGE：取消 → EFFECT_UNKNOWN → PENDING 对账（不假 0、不释放）。

    两类能力取消时：零结算、零释放、预算转 PENDING 一次、不可重试。
    """
    profile, payload, ok_body = _profiles_and_payload(kind)
    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(200, ok_body)
    )
    request = stack.request(profile, payload)
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request, should_cancel=lambda: True)

    _expected_error(excinfo.value, ErrorCode.EFFECT_UNKNOWN, request, retryable=False)
    assert stack.requests == []
    assert len(stack.rec.reservations) == 1
    assert len(stack.rec.pendings) == 1
    assert stack.rec.releases == [] and stack.rec.settles == []


def test_m03_edge_quota_accounting_symmetric_on_success_and_failure() -> None:
    """M03-EDGE：真实 RateLimiter 下成功与失败调用的配额占用/释放对称。

    成功调用后 inflight 归零（可再次 acquire）；5xx 失败释放后亦可再次
    acquire，且配额 acquire/release 计数相等。
    """
    profile = _make_embedding_profile()
    limiter = RateLimiter()
    body = _embed_ok([[0.1, 0.2, 0.3, 0.4]], indices=[0], usage={"prompt_tokens": 5})
    stack = _build_offline_stack(
        [profile], lambda request: _json_reply(200, body), limiter=limiter
    )
    stack.gateway.invoke(stack.request(profile, {"input": "ok"}))
    assert stack.rec.quota_acquires == 1
    assert stack.rec.quota_releases == 1
    # 成功后 inflight 已释放：真实限流器可再次占用并释放。
    limiter.acquire(TENANT, profile)
    limiter.release(TENANT, profile)

    failing = _build_offline_stack(
        [profile],
        lambda request: _json_reply(500, {"error": "down"}),
        limiter=RateLimiter(),
        max_retries=0,
    )
    with pytest.raises(DomainError):
        failing.gateway.invoke(failing.request(profile, {"input": "fail"}))
    assert failing.rec.quota_acquires == 1
    assert failing.rec.quota_releases == 1


def test_m03_edge_quota_rejected_concurrent_call_must_not_release_outer_slot() -> None:
    """M03-EDGE：并发配额满时被拒调用不得释放外层在途占用（并发扣减一致）。

    真实 RateLimiter concurrency_limit=1：外层调用在途期间重入调用 B 被
    QUOTA_EXCEEDED 拒绝后，外层仍在途，重入调用 C 也必须被拒绝。若被拒调用
    的无条件 finally release 误减外层在途计数，C 会被错误放行 → 并发上限
    失效（M03-R02「并发配额扣减一致」缺陷）。
    """
    profile = _make_embedding_profile()  # concurrency_limit 默认 1
    limiter = RateLimiter()
    state: dict = {"depth": 0, "results": []}

    def handler(request: httpx.Request) -> httpx.Response:
        """外层在途时先后重入两次同租户同画像调用，记录各自结果。"""
        body = json.loads(request.content)
        if state["depth"] == 0 and body.get("input") == "outer":
            state["depth"] = 1
            try:
                for label in ("second", "third"):
                    inner = stack.request(profile, {"input": label})
                    try:
                        stack.gateway.invoke(inner)
                        state["results"].append((label, "SUCCESS"))
                    except DomainError as exc:
                        state["results"].append((label, exc.code.value))
            finally:
                state["depth"] = 0
        return _json_reply(
            200, _embed_ok([[0.1, 0.2, 0.3, 0.4]], indices=[0], usage={"prompt_tokens": 5})
        )

    stack = _build_offline_stack([profile], handler, limiter=limiter)
    stack.gateway.invoke(stack.request(profile, {"input": "outer"}))

    assert state["results"] == [
        ("second", "QUOTA_EXCEEDED"),
        ("third", "QUOTA_EXCEEDED"),
    ], (
        "并发上限=1 时外层仍在途，被拒调用后的第三个并发调用不得被放行；"
        f"实际 {state['results']}（被拒调用的 finally quota_release 误释放外层槽位）"
    )
    assert len(stack.requests) == 1, "只有外层调用可产生 HTTP 请求"


def test_m03_edge_primary_and_same_space_backup_both_unavailable_no_output() -> None:
    """M03-EDGE：主备（同空间）均不可用 → 明确失败、零结算、不伪造向量。

    主模型与同空间备份均为 500：恰 2 次 HTTP（主→备），2 次预留均释放，
    零结算，抛 PROVIDER_UNAVAILABLE（可重试），不返回任何向量或本地替代。
    """
    primary = _make_embedding_profile(priority=10, model="embed-a")
    backup = _make_embedding_profile(priority=20, model="embed-b")
    stack = _build_offline_stack(
        [primary, backup],
        lambda request: _json_reply(500, {"error": "down"}),
        max_retries=0,
    )
    request = stack.request(primary, {"input": "x"})
    with pytest.raises(DomainError) as excinfo:
        stack.gateway.invoke(request)

    _expected_error(
        excinfo.value, ErrorCode.PROVIDER_UNAVAILABLE, request, retryable=True
    )
    assert [json.loads(r.content)["model"] for r in stack.requests] == [
        "embed-a",
        "embed-b",
    ]
    assert len(stack.rec.reservations) == 2
    assert len(stack.rec.releases) == 2
    assert stack.rec.settles == []
    assert len(stack.gateway.attempt_records()) == 0
