"""WP-026 编译规则与反例。

显式注册测试内的纯映射器，编译不得调用任何执行器。
"""

from typing import Any
from uuid import UUID, uuid4

import pytest
from tests.unit.test_wp025_workflows import example

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog, Registration
from industrial_ai.runtime.workflow_definition.compiler import Compiler, InvalidFlow, Permission
from industrial_ai.runtime.workflow_definition.contracts import WorkflowRevision, digest
from industrial_ai.runtime.workflow_definition.expressions import expression

pytestmark = pytest.mark.unit


def enabled() -> NodeCatalog:
    """显式注册受控测试处理器。

    编译时调用任一执行器都会使本用例失败。
    """
    return NodeCatalog(
        Registration(
            s.key,
            s.version,
            s.executor_key,
            s.executor_version,
            lambda _: pytest.fail("编译期间不得执行节点"),
        )
        for s in NodeCatalog().types()
        if not s.enabled
    )


def branch() -> dict[str, Any]:
    """构造一个有默认边、两个分支和显式汇合的条件图。

    两个分支均只写自己的单写变量。
    """
    data = example()
    data["variables"] = [{"name": name, "type": "string", "mutable": True} for name in ("a", "b")]
    data["nodes"].extend(
        [
            {"node_id": "pick", "type_key": "condition", "type_version": "1"},
            {
                "node_id": "join",
                "type_key": "merge",
                "type_version": "1",
                "config": {"strategy": "ALL_REQUIRED_SUCCESS"},
            },
            *[
                {
                    "node_id": name,
                    "type_key": "assignment",
                    "type_version": "1",
                    "config": {"variable": name},
                    "input_bindings": {"value": {"ref": "input.q"}},
                }
                for name in ("a", "b")
            ],
        ]
    )
    data["edges"] = [
        {"edge_id": src + "_" + dst, "source": src, "target": dst}
        for src, dst in (
            ("entry", "pick"),
            ("pick", "a"),
            ("pick", "b"),
            ("a", "join"),
            ("b", "join"),
            ("join", "done"),
        )
    ]
    data["edges"][1]["condition"] = {"op": "eq", "args": [{"ref": "input.q"}, {"const": "yes"}]}
    data["edges"][2]["order"] = 1
    return data


def test_deterministic_ir_and_default() -> None:
    """TC-026-POS 传输顺序不改变编译摘要。

    支配关系不足的读取必须显式处理缺失值。
    """
    raw = branch()
    workflow = uuid4()
    compiler = Compiler(enabled())
    ir = compiler.compile(workflow, WorkflowRevision.model_validate(raw))
    assert ir.order == ("entry", "pick", "a", "b", "join", "done")
    assert ir.dependencies["join"] == ("a", "b")
    raw["nodes"].reverse()
    raw["edges"].reverse()
    assert (
        ir.fingerprint()
        == compiler.compile(workflow, WorkflowRevision.model_validate(raw)).fingerprint()
    )
    done = next(n for n in raw["nodes"] if n["node_id"] == "done")
    done["input_bindings"]["q"] = {
        "ref": "vars.a",
        "optional": True,
        "default": "缺失",
        "use_default": True,
    }
    assert compiler.compile(workflow, WorkflowRevision.model_validate(raw)).order == ir.order


@pytest.mark.parametrize(
    "field", ["vars.a", "vars.missing", "nodes.b.output.value", "input.unknown", "input.q[1000]"]
)
def test_missing_reference(field: str) -> None:
    """TC-026-NEG 非支配来源和没有声明的变量不能作为必需输出。

    保留错误输出节点和端口。
    """
    raw = branch()
    raw["nodes"][1]["input_bindings"]["q"] = {"ref": field}
    with pytest.raises(InvalidFlow) as err:
        Compiler(enabled()).compile(uuid4(), WorkflowRevision.model_validate(raw))
    assert err.value.issue.node_id == "done" and err.value.issue.port == "q"


def test_cycle_invalid_port_unreachable_and_default() -> None:
    """X-GRAPH-CYCLE 和 M07-EDGE 非法边不会生成 IR。

    拒绝不可达出口、错误端口和缺失缺省分支。
    """
    for mode in ("cycle", "port", "unreachable", "default", "forward", "duplicate_writer"):
        raw = branch()
        if mode == "cycle":
            raw["edges"].append({"edge_id": "back", "source": "done", "target": "entry"})
        elif mode == "port":
            raw["edges"][0]["target_port"] = "unknown"
        elif mode == "unreachable":
            raw["edges"].pop()
        elif mode == "default":
            raw["edges"][2]["condition"] = {"const": True}
        elif mode == "forward":
            raw["nodes"][-2]["input_bindings"]["value"] = {"ref": "nodes.join.output.results"}
        else:
            raw["nodes"][-1]["config"]["variable"] = "a"
        with pytest.raises(InvalidFlow):
            Compiler(enabled()).compile(uuid4(), WorkflowRevision.model_validate(raw))


@pytest.mark.parametrize(
    "tree",
    [
        {"op": "call", "args": [{"const": "anything"}]},
        {"op": "eq", "args": [{"ref": "input.__class__"}, {"const": "bad"}]},
        {"op": "eq", "args": [{"ref": "input.q"}, {"const": 1}]},
        {"op": "eq", "args": [{"const": True}, {"const": 1}]},
        {"op": "is_null", "args": [{"ref": "input.q"}], "extra": True},
        {"op": "not", "args": [{"const": 2}]},
    ],
)
def test_invalid_expression(tree: dict[str, Any]) -> None:
    """X-DSL-INJECT 仅处理封闭的表达式结构。

    表达式错误精确定位到分支边。
    """
    raw = branch()
    raw["edges"][1]["condition"] = tree
    with pytest.raises(InvalidFlow) as err:
        Compiler(enabled()).compile(uuid4(), WorkflowRevision.model_validate(raw))
    assert err.value.issue.edge_id == "pick_a"


def test_permissions_child_paths_and_disabled() -> None:
    """TC-026-SECURITY-1 不可用节点、未授权工具和递归调用都拒绝。

    仅节点已启用或仅缺少递归证明不能作为授权。
    """
    workflow = uuid4()
    for kind in ("agent", "tool", "subworkflow"):
        raw = example()
        field = {
            "agent": "agent_release_ref",
            "tool": "tool_ref",
            "subworkflow": "workflow_release_ref",
        }[kind]
        raw["nodes"].append(
            {
                "node_id": "other",
                "type_key": kind,
                "type_version": "1",
                "config": {field: str(uuid4())},
                "budget_ref": uuid4(),
            }
        )
        raw["edges"] = [
            {"edge_id": "a", "source": "entry", "target": "other"},
            {"edge_id": "b", "source": "other", "target": "done"},
        ]
        graph = WorkflowRevision.model_validate(raw)
        with pytest.raises(InvalidFlow) as error:
            Compiler(NodeCatalog()).compile(workflow, graph)
        assert error.value.code == ErrorCode.NODE_DISABLED
        with pytest.raises(InvalidFlow) as error:
            Compiler(enabled()).compile(workflow, graph)
        assert error.value.code == ErrorCode.ACL_DENIED
        with pytest.raises(InvalidFlow):
            Compiler(
                enabled(),
                resolve=lambda ref, node: Permission(
                    node_digest=digest(node.model_dump(mode="json")),
                    approval_digest="a" * 64,
                    child_paths=((ref,),),
                ),
            ).compile(workflow, graph)


@pytest.mark.parametrize("ref", ["nodes.b.output.value", "vars.b"])
def test_merge_cannot_replace_branch_source(ref: str) -> None:
    """不能在一条分支的结果名下提交其同级分支的数据。

    可选绑定允许分支缺失，但不允许调换来源。
    """
    raw = branch()
    binding = {"ref": ref, "optional": True}
    raw["nodes"][3]["input_bindings"] = {"a": binding}
    with pytest.raises(InvalidFlow):
        Compiler(enabled()).compile(uuid4(), WorkflowRevision.model_validate(raw))
    binding["ref"] = ref.replace(".b", ".a")
    Compiler(enabled()).compile(uuid4(), WorkflowRevision.model_validate(raw))


def test_empty_workflow_identity_is_not_a_recursion_proof() -> None:
    """根图的身份必须明确，防止回放和递归检查共享空标识。

    合法图的语义本身并不能证明资源身份。
    """
    with pytest.raises(InvalidFlow):
        Compiler(enabled()).compile(UUID(int=0), WorkflowRevision.model_validate(branch()))


def test_expression_distinguishes_null_and_missing() -> None:
    """运行表达式与编译使用同一语法，不把缺失投影为空。

    is_null 只能读取已经存在的值。
    """
    root = {"input": {"empty": None}}

    def unused(_: str, _optional: bool) -> str:
        """此处只运行有作用域的求值。

        不允许从静态类型猜测缺失值。
        """
        pytest.fail("不应调用静态解析")

    assert expression({"op": "is_null", "args": [{"ref": "input.empty"}]}, unused, root)
    assert not expression({"op": "exists", "args": [{"ref": "input.missing"}]}, unused, root)
    with pytest.raises(DomainError):
        expression({"op": "is_null", "args": [{"ref": "input.missing"}]}, unused, root)


@pytest.mark.parametrize("bad_port", ["inputs", "outputs"])
def test_fixed_ports_cannot_be_extended_by_a_permission(bad_port):
    """已登记的静态节点不能通过授权快照偷偷增加端口。

    用同一解析节点的原始端口完成一次有效编译，确保失败位置来自端口扩张。
    """
    workflow = uuid4()
    raw = example()
    raw["nodes"].append(
        {
            "node_id": "parse",
            "type_key": "parser",
            "type_version": "1",
            "input_bindings": {"document_version": {"ref": "input.q"}},
        }
    )
    raw["edges"] = [
        {"edge_id": "a", "source": "entry", "target": "parse"},
        {"edge_id": "b", "source": "parse", "target": "done"},
    ]
    ports = {"inputs": {"document_version": "string"}, "outputs": {"document_ir": "string"}}
    compiler = Compiler(
        enabled(),
        resolve=lambda _, node: Permission(
            node_digest=digest(node.model_dump(mode="json")), approval_digest="b" * 64, **ports
        ),
    )
    original = compiler.compile(workflow, WorkflowRevision.model_validate(raw))
    assert original.output_types["parse"] == {"document_ir": "string"}
    ports[bad_port]["shadow"] = "string"
    if bad_port == "inputs":
        raw["nodes"][-1]["input_bindings"]["shadow"] = {"ref": "input.q"}
    with pytest.raises(InvalidFlow) as err:
        compiler.compile(workflow, WorkflowRevision.model_validate(raw))
    assert err.value.issue.node_id == "parse"
    assert err.value.issue.port == "shadow"
