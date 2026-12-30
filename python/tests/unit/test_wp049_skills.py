"""WP-049 的技能结构及依赖图离线断言。

只使用过程内固定声明，覆盖非法输入、精确版本及依赖图安全性。
运行授权、发布和并发另由专用数据库验证。
"""

from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.capabilities.skills.contracts import SkillRevision, SkillSpec, digest
from industrial_ai.capabilities.skills.dependencies import closure, require_manifest, template
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.contracts import ReleaseManifest, ReleaseState

pytestmark = pytest.mark.contract


def _item(*children: str, **fields: Any) -> SkillRevision:
    """创建包含明确输入约束的虚构技能定义。

    每次独立分配版本对象和作用域。
    """
    spec = SkillSpec.model_validate(
        {
            "method": "extract",
            "steps": ["提取"],
            "industries": ["示例"],
            "scenarios": ["合成"],
            "purposes": ["fixture"],
            "input_schema": {
                "type": "object",
                "properties": {"value": {"type": "integer"}},
                "required": ["value"],
            },
            "output_schema": {"type": "object"},
            "skill_refs": [{"resource_key": key, "version": "1"} for key in children],
            **fields,
        }
    )
    return SkillRevision(
        skill_id=uuid4(),
        revision_id=uuid4(),
        version=1,
        row_version=2,
        digest=digest(spec.model_dump(mode="json")),
        manifest_id=uuid4(),
        disabled=False,
        spec=spec,
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"skill_refs": [{"resource_key": "x", "version": "latest"}]},
        {"tool_refs": [{"resource_key": "x"}]},
        {"input_schema": {"type": "object", "properties": {"run_id": {"type": "string"}}}},
        {"examples": [{"payload": {}, "result": {}}]},
        {"examples": [{"payload": {"value": "5"}, "result": {}}]},
        {"agent_ids": ["bad"]},
        {"steps": [""]},
        {"script": "ignored"},
    ],
)
def test_reject_ambiguous_inputs(bad: dict[str, Any]) -> None:
    """TC-049-NEG 验证参数、方法、依赖和保留字段。

    错误输入在发布与执行之前被拒绝。
    """
    with pytest.raises(ValidationError):
        _item(**bad)


def test_recursive_chain_and_hidden_conflict() -> None:
    """TC-049-CONTRACT-1 检查间接环与嵌套范围不足。

    另一版本的同名依赖不能规避递归检测。
    """
    root = _item("a")
    for child, code in (
        (_item("root"), ErrorCode.FLOW_INVALID),
        (_item(purposes=["other"]), ErrorCode.DELEGATION_DENIED),
        (_item(agent_ids=[uuid4()]), ErrorCode.DELEGATION_DENIED),
        (_item().model_copy(update={"disabled": True}), ErrorCode.NODE_DISABLED),
        (_item().model_copy(update={"manifest_id": None}), ErrorCode.NODE_DISABLED),
    ):
        with pytest.raises(DomainError) as exc:
            closure("root", root, lambda _, item=child: item)
        assert exc.value.code == code


def test_unique_frozen_graph() -> None:
    """M19-FUNC 验证共享子图、精确依赖和清单匹配。

    同名异租户、错版及被修改的定义必须重新审批。
    """
    root = _item("left", "right")
    entries = {"left": _item("shared"), "right": _item("shared"), "shared": _item()}
    result = closure("root", root, lambda ref: entries[ref.resource_key])
    assert result == (entries["shared"], entries["left"], entries["right"])
    candidate = template("root", root)
    assert tuple(d.resource_key for d in candidate.dependencies) == ("left", "right")
    tenant = uuid4()
    approved = ReleaseManifest(
        tenant_id=tenant, **candidate.model_dump(), state=ReleaseState.PUBLISHED
    )
    require_manifest(tenant, candidate, approved)
    for fields in (
        {"version": "2"},
        {"tenant_id": uuid4()},
        {"config": {}},
        {"dependencies": ()},
        {"state": ReleaseState.SUSPENDED},
    ):
        with pytest.raises(DomainError):
            require_manifest(tenant, candidate, approved.model_copy(update=fields))
    root.spec.input_schema.clear()
    with pytest.raises(DomainError):
        template("root", root)


def test_limits_and_version_conflicts() -> None:
    """M19-EDGE 拒绝过深依赖及不同父节点约定的工具冲突。

    单独声明均可接受的版本在组合后不能产生歧义。
    """
    chain = {str(i): _item(str(i + 1)) for i in range(1, 18)}
    with pytest.raises(DomainError) as exc:
        closure("root", _item("1"), lambda ref: chain[ref.resource_key])
    assert exc.value.code == ErrorCode.PLAN_LIMIT
    with pytest.raises(DomainError) as exc:
        closure(
            "root",
            _item("1", "2"),
            lambda ref: _item(tool_refs=[{"resource_key": "lookup", "version": ref.resource_key}]),
        )
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
