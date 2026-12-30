"""WP-025 工作流节点目录及语义边界。

仅使用内置纯节点，不调用模型、工具和真实业务服务。
"""

from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.interfaces.workflows import workflows_router
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog, Registration
from industrial_ai.runtime.workflow_definition.contracts import (
    Node,
    WorkflowRevision,
)

pytestmark = pytest.mark.unit


def example() -> dict[str, Any]:
    """构造一个可直达出口的简单图。

    入口字段必填，出口引用同一输入变量。
    """
    schema = {
        "type": "object",
        "properties": {"q": {"type": "string"}},
        "required": ["q"],
        "additionalProperties": False,
    }
    return {
        "semantic_version": "1.0.0",
        "input_schema": schema,
        "output_schema": schema,
        "nodes": [
            {"node_id": "entry", "type_key": "start", "type_version": "1"},
            {
                "node_id": "done",
                "type_key": "end",
                "type_version": "1",
                "input_bindings": {"q": {"ref": "input.q"}},
            },
        ],
        "edges": [{"edge_id": "ab", "source": "entry", "target": "done"}],
    }


def test_directory_and_positions() -> None:
    """TC-025-POS 确认全部节点槽和当前可执行范围。

    拖拽与传输重排不会影响语义摘要，改变执行限额则会。
    """
    raw = example()
    catalog = NodeCatalog()
    before = WorkflowRevision.model_validate(raw)
    raw["nodes"].reverse()
    raw["layout"] = {"entry": {"x": 1, "y": -5}}
    moved = WorkflowRevision.model_validate(raw)
    assert before.semantic_digest() == moved.semantic_digest()
    assert before.layout != moved.layout
    raw["nodes"][0]["timeout_ms"] = 1000
    assert moved.semantic_digest() != WorkflowRevision.model_validate(raw).semantic_digest()
    assert [spec.code for spec in catalog.types()] == [f"N{index:02}" for index in range(1, 21)]
    assert [spec.key for spec in catalog.types() if spec.enabled] == ["start", "end"]
    assert catalog.handler(before.nodes[0])({"q": "甲"}) == {"q": "甲"}
    assert set(catalog.definitions(before)) == {"start", "end"}


@pytest.mark.parametrize(
    "kind,version,config",
    [
        ("unknown", "1", {}),
        ("start", "2", {}),
        ("tool", "1", {"url": "untrusted"}),
        ("start", "1", {"executor_key": "other"}),
        ("tool", "1", {"tool_ref": "latest"}),
    ],
)
def test_invalid_or_unregistered(kind: str, version: str, config: dict[str, str]) -> None:
    """TC-025-NEG 拒绝未声明的配置或节点版本。

    诊断只使用局部标识，不返回节点参数。
    """
    node = Node(node_id="target", type_key=kind, type_version=version, config=config)
    with pytest.raises(DomainError) as err:
        NodeCatalog().inspect(node, enabled=False)
    assert err.value.code == ErrorCode.FLOW_INVALID
    assert err.value.details[0].message == "target"


def test_disabled_and_registration() -> None:
    """TC-025-CONTRACT-1 未装配技能时，协议可查询但执行入口关闭。

    不兼容版本不能通过已知注册键越权。
    """
    catalog = NodeCatalog()
    node = Node(
        node_id="call", type_key="skill", type_version="1", config={"skill_ref": str(uuid4())}
    )
    assert not catalog.inspect(node, enabled=False).enabled
    with pytest.raises(DomainError) as err:
        catalog.handler(node)
    assert err.value.code == ErrorCode.NODE_DISABLED
    with pytest.raises(DomainError):
        NodeCatalog([Registration("skill", "1", "M19.skill", "2", dict)])


def test_reject_ambiguity_and_no_executor_registration_api() -> None:
    """拒绝重复节点和布局伪装的执行器配置。

    查询公开协议不应发现执行器管理入口。
    """
    raw = example()
    raw["layout"] = {"entry": {"x": 1, "y": 1, "expression": "bad"}}
    with pytest.raises(ValidationError):
        WorkflowRevision.model_validate(raw)
    raw.pop("layout")
    raw["nodes"].append(raw["nodes"][0])
    with pytest.raises(ValidationError):
        WorkflowRevision.model_validate(raw)
    app = FastAPI()
    app.include_router(workflows_router(lambda *_: pytest.fail("不应建立连接")))
    assert set(app.openapi()["paths"]["/api/v1/node-types"]) == {"get"}
