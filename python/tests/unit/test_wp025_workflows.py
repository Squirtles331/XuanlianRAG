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
def test_invalid_or_unregistered(kind: str, version: str, config: dict[str, Any]) -> None:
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


def test_sync_registry_refuses_async_or_lazy_handlers() -> None:
    """目录不应将只会返回协程或迭代器的执行器标记为可用。

    即使版本完全匹配，登记校验也不能调用未认证的实现。
    """

    async def coroutine(_):
        """用异步函数描述错误的服务端装配。

        登记过程不执行其函数体。
        """
        return {}

    def generator(_):
        """用惰性迭代器描述错误的返回合同。

        标准执行器需要直接返回映射。
        """
        yield {}

    spec = next(s for s in NodeCatalog().types() if s.key == "skill")
    for callback in (coroutine, generator):
        with pytest.raises(DomainError) as error:
            NodeCatalog(
                [
                    Registration(
                        spec.key, spec.version, spec.executor_key, spec.executor_version, callback
                    )
                ]
            )
        assert error.value.code == ErrorCode.FLOW_INVALID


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


@pytest.mark.parametrize("changes", [{"timeout_ms": 0}, {"retries": -1}, {"type_key": ["start"]}])
def test_handler_revalidates_copied_node(changes):
    """未校验的内部副本不允许直接取得处理器。

    这里模拟恢复端采用未校验的副本更新，避免类型异常逃逸为服务器错误。
    """
    node = Node(node_id="entry", type_key="start", type_version="1")
    with pytest.raises(DomainError) as exc:
        NodeCatalog().handler(node.model_copy(update=changes))
    assert exc.value.code == ErrorCode.FLOW_INVALID
    assert exc.value.details[0].message == "entry"


@pytest.mark.parametrize("corrupt", ["orphan", "nil_budget", "unicode_version"])
def test_draft_keeps_unconnected_nodes_but_rejects_invalid_references(corrupt):
    """草稿可以尚未连线，已绘制的边却必须可定位到实际节点。

    空预算标识与混入非 ASCII 数字的语义版本不应进入历史修订。
    """
    raw = example()
    raw["edges"] = []
    assert not WorkflowRevision.model_validate(raw).edges
    if corrupt == "orphan":
        raw["edges"] = [{"edge_id": "e", "source": "entry", "target": "missing"}]
    elif corrupt == "nil_budget":
        raw["nodes"][0]["budget_ref"] = "00000000-0000-0000-0000-000000000000"
    else:
        raw["semantic_version"] = "1０.0.0"
    with pytest.raises(ValidationError):
        WorkflowRevision.model_validate(raw)
