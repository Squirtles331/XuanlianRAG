"""WP-020 任务请求和恢复检查点的契约测试。

仅使用虚构标识及摘要，不加载原始输入数据，不发送或执行任务。
"""

from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest
from pydantic import ValidationError

from industrial_ai.runtime.task_engine.contracts import Checkpoint, ControlRun, CreateTask

pytestmark = pytest.mark.contract

_INPUT = {"release_id": UUID(int=1), "input_ref": UUID(int=2), "input_digest": "b" * 64}
_CREATE = {
    **_INPUT,
    "agent_id": UUID(int=3),
    "purpose": "consult",
    "deadline": "2027-01-02T10:00:00+08:00",
}
_CHECKPOINT = {**_INPUT, "ir_digest": "a" * 64}


def test_create_task_utc_roundtrip() -> None:
    """已固定的智能体输入以 UUID 引用，时区换算后可以在 JSON 间稳定往返。

    服务器根据自身时钟判断是否到期，命令解析只检查时间表达本身。
    """
    task = CreateTask.model_validate(_CREATE)
    assert task.deadline == datetime(2027, 1, 2, 2, tzinfo=UTC)
    assert task.model_dump(mode="json")["deadline"] == "2027-01-02T02:00:00Z"
    assert CreateTask.model_validate_json(task.model_dump_json()) == task
    assert ControlRun.model_validate_json('{"expected_revision":1}').expected_revision == 1


@pytest.mark.parametrize(
    "override",
    [
        {"principal": "user"},
        {"tenant_id": UUID(int=4)},
        {"status": "succeeded"},
        {"raw_input": "不能进入任务的正文"},
        {"input_ref": "不能用正文代替标识"},
        {"release_id": "latest"},
        {"agent_id": None},
        {"purpose": ""},
        {"purpose": "consult "},
        {"purpose": "a\x00b"},
        {"purpose": "a" * 65},
    ],
)
def test_create_task_rejects_untrusted_data(override: dict) -> None:
    """拒绝调用方自报身份、状态、含控制符的用途或任意原文输入。

    验证失败异常字符串不包含所提交的原始输入。
    """
    with pytest.raises(ValidationError) as caught:
        CreateTask.model_validate({**_CREATE, **override})
    assert "不能进入任务的正文" not in str(caught.value)


@pytest.mark.parametrize(
    "value",
    [
        datetime(2027, 1, 2),
        "2027-01-02T10:00:00",
        "2027-01-02T10:00:00.1234567Z",
        "1700000000",
        1700000000,
        "0001-01-01T00:00:00+08:00",
    ],
)
def test_time_requires_explicit_timezone_and_microsecond_precision(value: object) -> None:
    """拒绝时区缺失、时间戳单位不明、精度超限和转换溢出。

    创建请求及检查点的重试时刻必须遵循同一时间协议。
    """
    with pytest.raises(ValidationError):
        CreateTask.model_validate({**_CREATE, "deadline": value})
    with pytest.raises(ValidationError):
        Checkpoint.model_validate({**_CHECKPOINT, "retry_at": value})


@pytest.mark.parametrize("revision", [0, -1, True, 1.0, "1", None, 2**63])
def test_control_run_strict_version(revision: object) -> None:
    """控制动作只接受有效的真实整数版本。

    JSON 布尔值或字符串不能经隐式转换通过并发控制检查。
    """
    with pytest.raises(ValidationError):
        ControlRun.model_validate({"expected_revision": revision})


def test_no_client_selected_target_state() -> None:
    """禁止通过请求自行选择目标状态、指定栅栏或省略版本。

    控制动作必须经过服务端路由并再次核对当前状态。
    """
    for extra in ({"target": "running"}, {"fence": 3}):
        with pytest.raises(ValidationError):
            ControlRun.model_validate({"expected_revision": 1, **extra})
    with pytest.raises(ValidationError):
        ControlRun.model_validate({})


@pytest.mark.parametrize(
    "value", ["A" * 64, "b" * 63, "b" * 65, "g" * 64, b"a" * 64, "0" * 63 + "\n"]
)
def test_bad_sha256_is_never_coerced(value: object) -> None:
    """输入、输出和修订摘要采用相同的严格十六进制表示。

    拒绝大写、非十六进制、异常长度、二进制和换行字符。
    """
    with pytest.raises(ValidationError):
        CreateTask.model_validate({**_CREATE, "input_digest": value})
    for field in ("ir_digest", "input_digest", "output_digest"):
        with pytest.raises(ValidationError):
            Checkpoint.model_validate(
                {**_CHECKPOINT, "output_ref": UUID(int=4), "output_digest": "c" * 64, field: value}
            )


def test_checkpoint_canonical_default_and_roundtrip() -> None:
    """以固定向量核对初始检查点摘要，缺省时不虚构输出或费用回执。

    各实例的等待集合、分支和变量不共享，初始检查点可安全地序列化回读。
    """
    first = Checkpoint.model_validate(_CHECKPOINT)
    second = Checkpoint.model_validate_json(first.model_dump_json())
    expected = "342df3b6cd071dbebd5908c1b3c66a7378f4c544fa03c1fb8fafbc274ff7dd33"
    assert first.digest() == second.digest() == expected
    assert first.output_ref is None and first.output_digest is None
    assert first.retry_at is None and first.budget_receipt_id is None
    assert first.pending_children == ()
    first.variable_versions["count"] = 0
    assert second.variable_versions == {}
    with pytest.raises(ValidationError):
        first.digest()


def test_checkpoint_canonical_recovery_information() -> None:
    """等价时区、键顺序和子任务集合必须拥有同一摘要。

    分别变更分支、版本、依赖和回执时均应改变摘要，阻止错误快照复用。
    """
    first, second = UUID(int=5), UUID(int=6)
    info = {
        **_CHECKPOINT,
        "output_ref": UUID(int=4),
        "output_digest": "c" * 64,
        "branch_decisions": {"line": "a", "status": "approved"},
        "variable_versions": {"count": 2},
        "pending_children": [second, first],
        "retry_at": datetime(2027, 1, 2, 10, tzinfo=timezone(timedelta(hours=8))),
        "budget_receipt_id": UUID(int=7),
    }
    point = Checkpoint.model_validate(info)
    same = Checkpoint.model_validate(
        {
            **info,
            "pending_children": [first, second],
            "retry_at": "2027-01-02T02:00:00Z",
            "branch_decisions": {"status": "approved", "line": "a"},
        }
    )
    assert point.digest() == same.digest()
    assert point == Checkpoint.model_validate_json(point.model_dump_json())
    for key, value in {
        "release_id": UUID(int=11),
        "ir_digest": "1" * 64,
        "input_ref": UUID(int=12),
        "input_digest": "2" * 64,
        "output_ref": UUID(int=13),
        "output_digest": "3" * 64,
        "branch_decisions": {"line": "b"},
        "variable_versions": {"count": 3},
        "pending_children": [first],
        "retry_at": None,
        "budget_receipt_id": None,
    }.items():
        assert Checkpoint.model_validate({**info, key: value}).digest() != point.digest()


@pytest.mark.parametrize(
    "override",
    [
        {"output_ref": UUID(int=8)},
        {"output_digest": "c" * 64},
        {"input_text": "原始输入"},
        {"variable_values": {"message": "原始数据"}},
        {"variable_versions": {"n": 0}},
        {"variable_versions": {"n": True}},
        {"branch_decisions": {"line": "任意 文本"}},
        {"branch_decisions": {"line": {"value": "raw"}}},
        {"branch_decisions": {str(n): "x" for n in range(101)}},
        {"pending_children": [UUID(int=9), UUID(int=9)]},
        {"pending_children": [UUID(int=n) for n in range(13)]},
    ],
)
def test_checkpoint_forbids_incomplete_or_ambiguous_data(override: dict) -> None:
    """拒绝不成对的输出、原文、非法分支、非正版本和重复或超限的子运行。

    不允许将不完整检查点保存成可恢复记录。
    """
    with pytest.raises(ValidationError):
        Checkpoint.model_validate({**_CHECKPOINT, **override})
