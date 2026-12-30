"""WP-023 事件标识和脱敏投影的离线用例。

覆盖游标范围、事件元数据和人工待办的公开边界，不依赖数据库或网络。
"""

import json
from uuid import uuid4

import pytest

from industrial_ai.runtime.task_engine.events import Cursor, parse_cursor, public_data

pytestmark = pytest.mark.unit


def test_canonical_root_cursor_and_bigint_bounds():
    """重连游标严格绑定规范 UUID 和 PostgreSQL 序号。

    零表示尚未消费事件，允许尚无记录的快照给出起始位置。
    """
    root = uuid4()
    assert parse_cursor(None) is None
    for seq in (0, 1, 2**63 - 1):
        text = f"{root}:{seq}"
        cursor = parse_cursor(text)
        assert cursor == Cursor(root, seq) and str(cursor) == text
    for seq in ("", "00", "01", "-2", "+1", "１", "1\n", "1:1", str(2**63), "1" * 512):
        with pytest.raises(ValueError):
            parse_cursor(f"{root}:{seq}")
    for value in ("", "root:1", f"{root.hex}:1", f" {root}:1", f"{root}:1, {root}:2"):
        with pytest.raises(ValueError):
            parse_cursor(value)


@pytest.mark.parametrize("kind", ["human.waiting", "human.decision"])
def test_human_event_never_includes_decision_or_subject(kind):
    """待办事件仅保留状态及关联标识。

    即使存储层误带正文、原始决定、签字人和凭据，也不能进入流。
    """
    action = str(uuid4())
    raw = {
        "action_id": action,
        "status": "waiting_human",
        "row_version": 3,
        "decision": "approve",
        "nonce": "private",
        "actor": "private",
        "subject_ref": "private",
        "prompt": "private",
        "error_code": None,
    }
    assert public_data(kind, json.dumps(raw)) == {
        "action_id": action,
        "status": "waiting_human",
        "row_version": 3,
        "error_code": None,
    }


@pytest.mark.parametrize(
    "kind,raw",
    [
        ("token.delta", '{"text":"private"}'),
        ("run.state\nevent: fake", "{}"),
        ("run.state", '{"status":"private","row_version":1}'),
        ("run.state", '{"status":"queued","row_version":true}'),
        ("run.state", '{"status":"queued","row_version":1,"error_code":"private"}'),
        ("run.state", '{"status":"queued","status":"cancelled","row_version":1}'),
        ("step.state", '{"status":"queued","row_version":1}'),
        ("human.decision", '{"status":"queued","row_version":1,"action_id":"private"}'),
    ],
)
def test_unknown_event_or_unvalidated_fields_are_not_serialized(kind, raw):
    """持久事件只接受明确支持的类型和已知枚举。

    模型临时增量和非法元数据都不能被直接拼接到 SSE 帧中。
    """
    with pytest.raises(ValueError):
        public_data(kind, raw)
