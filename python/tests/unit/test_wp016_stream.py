"""S02/WP-016 流式网关测试（TC-016-POS/NEG 流式分支，OFFLINE 轨）。

覆盖 05/07 契约流式语义：
- SSE 逐块解析、usage 结算、done 事件与 ModelStream 状态属性；
- json_schema 模式：收尾统一校验，违规 → error 事件 + 实际用量结算；
- 断流（EOF 无 [DONE]/连接断开/超时）→ partial 明确标识 + PENDING 对账；
- 首输出前受控重试（同一画像次数上限）；首输出后绝不换模型续流；
- 取消 → EFFECT_UNKNOWN（费用未知，绝不伪造零成本）；
- 首输出前 429 → 回退链下一画像（同授权域），回退审计可追溯。
全部经 M01 外发 + M02 预算（富治理装配），传输经 httpx.MockTransport。
"""

import json
from uuid import uuid4

import httpx
import pytest
from _wp016_helpers import (
    TEST_AGENT,
    build_rich_stack,
    chat_delta_lines,
    make_chat_profile,
    make_grant,
    reservation_states,
    sse_body,
)

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import ModelKind, ModelRequest
from industrial_ai.platform.resources import ReservationStatus
from industrial_ai.platform.security import DataLevel

pytestmark = pytest.mark.unit

TENANT = uuid4()
PRINCIPAL = uuid4()


def _chat_request(profile_id, **overrides):
    """构造富治理用 chat 请求（主体/用途齐全）。

    参数: profile_id: 画像 ID。overrides: 覆盖字段。
    """
    base = dict(
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        profile_id=profile_id,
        agent_ref=TEST_AGENT,
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "诊断帮助"}]},
        data_level=DataLevel.D2_INTERNAL,
        purpose="qa",
    )
    base.update(overrides)
    return ModelRequest(**base)


def test_stream_happy_path_settles_actual_usage() -> None:
    """POS：SSE 逐块输出 → done 事件，实际用量结算（账本 SETTLED）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()

    def handler(request):
        lines = [
            *chat_delta_lines("你", "好"),
            'data: {"choices":[{"delta":{}}],"usage":{"prompt_tokens":3,"completion_tokens":2}}',
            "data: [DONE]",
        ]
        return httpx.Response(200, content=sse_body(lines))

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    stream = gateway.stream(_chat_request(profile.profile_id))
    events = list(stream)
    assert [e.event for e in events] == ["token.delta", "token.delta", "done"]
    assert stream.content == "你好"
    assert stream.partial is False
    assert stream.usage_status == "settled"
    assert stream.input_tokens == 3 and stream.output_tokens == 2
    assert reservation_states(budget) == [ReservationStatus.SETTLED.value]


def test_stream_json_schema_valid_then_done() -> None:
    """POS：json_schema 模式收尾校验通过 → done + structured 落位。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    schema = {
        "type": "object",
        "required": ["diagnosis"],
        "properties": {"diagnosis": {"type": "string"}},
    }

    def handler(request):
        lines = [*chat_delta_lines('{"diagnosis": "正常"}'), "data: [DONE]"]
        return httpx.Response(200, content=sse_body(lines))

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    stream = gateway.stream(_chat_request(profile.profile_id, json_schema=schema))
    events = list(stream)
    assert events[-1].event == "done"
    assert stream.structured == {"diagnosis": "正常"}
    assert stream.usage_status == "settled"
    assert reservation_states(budget) == [ReservationStatus.SETTLED.value]


def test_stream_schema_invalid_after_output_error_event() -> None:
    """NEG：schema 违规 → error 事件（MODEL_SCHEMA_INVALID）+ 实际用量结算。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    schema = {
        "type": "object",
        "required": ["diagnosis"],
        "properties": {"diagnosis": {"type": "string"}},
    }

    def handler(request):
        lines = [*chat_delta_lines('{"diagnosis": 1}'), "data: [DONE]"]
        return httpx.Response(200, content=sse_body(lines))

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    stream = gateway.stream(_chat_request(profile.profile_id, json_schema=schema))
    events = list(stream)
    assert events[-1].event == "error"
    assert events[-1].data["code"] == ErrorCode.MODEL_SCHEMA_INVALID.value
    assert stream.usage_status == "settled"
    assert stream.structured is None
    # 输出已产生并计费：按实际用量结算，不做假成功也不重复释放。
    assert reservation_states(budget) == [ReservationStatus.SETTLED.value]


def test_stream_eof_without_done_partial_pending() -> None:
    """NEG：EOF 无 [DONE] → partial 事件，费用未知转 PENDING（不伪造零）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()

    def handler(request):
        return httpx.Response(200, content=sse_body(chat_delta_lines("部分内容")))

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    stream = gateway.stream(_chat_request(profile.profile_id))
    events = list(stream)
    assert events[-1].event == "partial"
    assert events[-1].data["reason"] == "stream_interrupted"
    assert stream.partial is True
    assert stream.usage_status == "pending"
    assert reservation_states(budget) == [ReservationStatus.PENDING.value]


def test_stream_disconnect_after_first_output_no_fallback() -> None:
    """NEG：首输出后断流 → partial；绝不回退到其他画像续流（跨模型拼接禁止）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    primary = make_chat_profile(priority=50)
    fallback = make_chat_profile(priority=90, model="gpt-fallback")
    calls = {"models": []}

    def chunks():
        """分段迭代：一个增量块后连接断开（模拟首输出后断流）。

        返回: Iterator[bytes]: 分段内容。
        """
        yield b'data: {"choices":[{"delta":{"content":"a"}}]}\n\n'
        raise httpx.ConnectError("peer closed")

    class _ChunkStream(httpx.SyncByteStream):
        """惰性字节流（MockTransport 流式响应需要真实字节流接口）。

        职责与不变式约束见模块级说明；不承载跨模块私有实现。
        """

        def __init__(self, iterator) -> None:
            """绑定分块迭代器。

            参数: iterator: 分块生成器。
            """
            self._iterator = iter(iterator)

        def __iter__(self):
            """迭代分块。

            返回: Iterator[bytes]: 分块迭代器。
            """
            return self._iterator

    def handler(request):
        import json

        body = json.loads(request.content.decode())
        calls["models"].append(body.get("model"))
        if body.get("model") == "gpt-x":
            return httpx.Response(200, stream=_ChunkStream(chunks()))
        return httpx.Response(
            200, content=sse_body([*chat_delta_lines("不应出现"), "data: [DONE]"])
        )

    gateway, budget, _, _, _ = build_rich_stack(
        [primary, fallback],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    stream = gateway.stream(_chat_request(primary.profile_id))
    events = list(stream)
    assert events[-1].event == "partial"
    assert stream.partial is True
    # 回退画像模型未被调用：首输出后锁定当前画像。
    assert fallback.model not in calls["models"]
    assert reservation_states(budget) == [ReservationStatus.PENDING.value]


def test_stream_retry_before_first_output_same_profile() -> None:
    """POS：首输出前连接失败 → 受控重试同一画像后成功（F7：指数退避）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("refused")
        return httpx.Response(
            200,
            content=sse_body([*chat_delta_lines("恢复"), "data: [DONE]"]),
        )

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        stream_retries=2,
        sleep_fn=sleeps.append,
    )
    stream = gateway.stream(_chat_request(profile.profile_id))
    events = list(stream)
    assert events[-1].event == "done"
    assert stream.content == "恢复"
    assert calls["n"] == 2
    # F7：首输出前重试不再零退避（基础间隔 0.2 × 2**0）。
    assert sleeps == [0.2]
    assert reservation_states(budget) == [ReservationStatus.SETTLED.value]


def test_stream_429_before_output_falls_back_and_audits() -> None:
    """POS：首输出前 429 → 回退链下一画像成功，回退审计可追溯。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    primary = make_chat_profile(priority=50)
    fallback = make_chat_profile(priority=90, model="gpt-fallback")
    calls = {"models": []}

    def handler(request):
        import json

        body = json.loads(request.content.decode())
        calls["models"].append(body.get("model"))
        if body.get("model") == "gpt-x":
            return httpx.Response(429, headers={"Retry-After": "0"}, json={})
        return httpx.Response(
            200, content=sse_body([*chat_delta_lines("回退成功"), "data: [DONE]"])
        )

    gateway, budget, audit, _, _ = build_rich_stack(
        [primary, fallback],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    stream = gateway.stream(_chat_request(primary.profile_id))
    events = list(stream)
    assert events[-1].event == "done"
    assert stream.content == "回退成功"
    assert stream.model == fallback.model
    assert calls["models"].count(fallback.model) == 1
    # 回退必须审计可追溯。
    assert any(
        event.action == "model_gateway.fallback" and event.allowed is True
        for event in audit.events()
    )
    # 主画像预留失败释放、回退画像实际结算：账本两笔状态正确。
    assert reservation_states(budget) == [
        ReservationStatus.RELEASED.value,
        ReservationStatus.SETTLED.value,
    ]


def test_stream_cancel_mid_stream_partial_pending() -> None:
    """NEG：取消探针首输出后触发 → error(EFFECT_UNKNOWN) + partial + PENDING。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    flag = {"cancel": False}

    def handler(request):
        return httpx.Response(200, content=sse_body([*chat_delta_lines("a", "b"), "data: [DONE]"]))

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    stream = gateway.stream(_chat_request(profile.profile_id), should_cancel=lambda: flag["cancel"])
    collected = []
    for event in stream:
        collected.append(event)
        if event.event == "token.delta":
            flag["cancel"] = True
    assert any(e.event == "error" for e in collected)
    assert collected[-1].event == "partial"
    assert stream.partial is True
    assert stream.usage_status == "pending"
    # 取消费用未知：转 PENDING 对账，绝不伪造零成本。
    assert reservation_states(budget) == [ReservationStatus.PENDING.value]


def test_stream_egress_denied_no_request() -> None:
    """NEG：外发授权缺失 → EGRESS_DENIED（fail-closed，传输零调用）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, content=b"")

    gateway, _, _, _, _ = build_rich_stack(
        [profile], [], handler, tenant_id=TENANT, principal_id=PRINCIPAL
    )
    with pytest.raises(DomainError) as exc:
        list(gateway.stream(_chat_request(profile.profile_id)))
    assert exc.value.code.value in {ErrorCode.EGRESS_DENIED.value, ErrorCode.DATA_RESTRICTED.value}
    assert calls["n"] == 0


def test_stream_429_respects_retry_after_same_profile() -> None:
    """POS（F7 整改）：首输出前 429 尊重 Retry-After 后同画像重试成功。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0.25"}, json={})
        return httpx.Response(
            200,
            content=sse_body([*chat_delta_lines("限流恢复"), "data: [DONE]"]),
        )

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        stream_retries=2,
        sleep_fn=sleeps.append,
    )
    stream = gateway.stream(_chat_request(profile.profile_id))
    events = list(stream)
    assert events[-1].event == "done"
    assert calls["n"] == 2
    # Retry-After 秒数被精确尊重（0.25，非零退避、非指数值）。
    assert sleeps == [0.25]
    assert reservation_states(budget) == [ReservationStatus.SETTLED.value]


def test_stream_429_without_header_exponential_backoff() -> None:
    """POS（F7 整改）：429 无 Retry-After 头部 → 指数退避后同画像重试。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request):
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(429, json={})
        return httpx.Response(
            200,
            content=sse_body([*chat_delta_lines("恢复"), "data: [DONE]"]),
        )

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        stream_retries=2,
        sleep_fn=sleeps.append,
    )
    stream = gateway.stream(_chat_request(profile.profile_id))
    events = list(stream)
    assert events[-1].event == "done"
    assert calls["n"] == 3
    # 指数退避：0.2 × 2**0 与 0.2 × 2**1。
    assert sleeps == [0.2, 0.4]
    assert reservation_states(budget) == [ReservationStatus.SETTLED.value]


def test_stream_intermediate_attempts_recorded() -> None:
    """POS（F6 整改）：流式首输出前中间尝试登记对账记录（未知费用可追溯）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    profile = make_chat_profile()
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise httpx.ConnectError("refused")
        return httpx.Response(
            200,
            content=sse_body([*chat_delta_lines("恢复"), "data: [DONE]"]),
        )

    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        handler,
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
        stream_retries=2,
        sleep_fn=sleeps.append,
    )
    events = list(gateway.stream(_chat_request(profile.profile_id)))
    assert events[-1].event == "done"
    records = gateway.attempt_records()
    assert [r.attempt_no for r in records] == [1, 2]
    assert all(r.outcome.startswith("stream_interrupted:") for r in records)
    assert all(r.profile_id == profile.profile_id for r in records)
    assert reservation_states(budget) == [ReservationStatus.SETTLED.value]


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        ({"prompt_tokens": 4, "completion_tokens": 1}, "settled"),
        ({"prompt_tokens": 4}, "pending"),
        (None, "pending"),
    ],
)
def test_stream_length_cannot_become_structured_success(usage, expected):
    """TC-016-NEG：长度截断的 JSON 即使可解析也不能交付。

    结束标志与用量可分帧到达，实际用量齐备只结算一次，缺失时必须保留预占。
    """
    profile = make_chat_profile()
    lines = [
        *chat_delta_lines('{"answer":"候选"}'),
        'data: {"choices":[{"delta":{},"finish_reason":"length"}]}',
        "data: " + json.dumps({"choices": [], "usage": usage}),
        "data: [DONE]",
    ]
    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        lambda _: httpx.Response(200, content=sse_body(lines)),
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    stream = gateway.stream(_chat_request(profile.profile_id, json_schema={"type": "object"}))
    events = list(stream)
    assert [e.event for e in events] == ["token.delta", "partial"]
    assert events[-1].data == {"reason": "length", "usage_status": expected}
    assert stream.partial and stream.structured is None
    assert stream.usage_status == expected
    assert reservation_states(budget) == [expected]


@pytest.mark.parametrize(
    "broken",
    [
        "[]",
        '{"choices":[null]}',
        '{"choices":[{"delta":{"content":["private-candidate"]}}]}',
        '{"choices":[],"usage":{"prompt_tokens":true,"completion_tokens":1}}',
        '{"usage":{"prompt_tokens":"private-candidate"}}',
        '{"usage":{"prompt_tokens":1,"prompt_tokens":9}}',
        '{"usage":[]}',
    ],
)
def test_stream_malformed_envelope_preserves_pending(broken):
    """TC-016-SECURITY-2：输出后的非法帧不得产生正常完成事件。

    只向调用方报告受控错误，不回传提供商原始字段。
    """
    profile = make_chat_profile()
    lines = [*chat_delta_lines("开头"), "data: " + broken, "data: [DONE]"]
    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        lambda _: httpx.Response(200, content=sse_body(lines)),
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    events = list(gateway.stream(_chat_request(profile.profile_id)))
    assert [e.event for e in events] == ["token.delta", "error", "partial"]
    assert events[1].data["code"] == ErrorCode.MODEL_SCHEMA_INVALID
    assert "private-candidate" not in repr(events)
    assert reservation_states(budget) == ["pending"]


def test_invalid_first_frame_is_typed_and_pending():
    """首帧尚未输出任何内容，协议错误通过网关错误返回。

    收到 200 的响应不可触发重试或释放本次对话的费用预占。
    """
    profile = make_chat_profile()
    lines = ['data: {"usage":{"prompt_tokens":1,"prompt_tokens":9}}', "data: [DONE]"]
    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        lambda _: httpx.Response(200, content=sse_body(lines)),
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    with pytest.raises(DomainError) as exc:
        list(gateway.stream(_chat_request(profile.profile_id)))
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID and not exc.value.retryable
    assert reservation_states(budget) == ["pending"]


def test_terminal_frame_seals_usage_and_text():
    """结束帧后即使还有合法增量或计费字段，也不能追加到已结束的结果。

    用量允许分帧提供，未提供的计数不会重置为零。
    """
    profile = make_chat_profile()
    lines = [
        *chat_delta_lines("实际正文"),
        'data: {"usage":{"prompt_tokens":4}}',
        'data: {"usage":{"completion_tokens":2}}',
        "data: [DONE]",
        *chat_delta_lines("越界正文"),
        'data: {"usage":{"completion_tokens":9}}',
    ]
    gateway, budget, _, _, _ = build_rich_stack(
        [profile],
        [make_grant(TENANT, PRINCIPAL)],
        lambda _: httpx.Response(200, content=sse_body(lines)),
        tenant_id=TENANT,
        principal_id=PRINCIPAL,
    )
    stream = gateway.stream(_chat_request(profile.profile_id))
    assert [event.event for event in stream] == ["token.delta", "done"]
    assert stream.content == "实际正文" and (stream.input_tokens, stream.output_tokens) == (4, 2)
    assert reservation_states(budget) == ["settled"]
