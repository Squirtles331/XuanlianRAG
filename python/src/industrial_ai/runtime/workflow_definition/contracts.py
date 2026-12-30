"""工作流草稿与固定版本的业务合同。

画布坐标只在布局对象中出现。变量、端口、执行限制及出错策略参与语义摘要。
"""

import json
from hashlib import sha256
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

from industrial_ai.runtime.agent_registry.contracts import RevisionSpec

Key = Annotated[str, Field(strict=True, pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")]
ValueType = Literal["string", "boolean", "integer", "number", "object", "array"]
Version = Annotated[int, Field(strict=True, ge=1, le=2147483647)]
Coordinate = Annotated[float, Field(strict=True, ge=-1_000_000, le=1_000_000, allow_inf_nan=False)]


def canonical(data: object) -> str:
    """固定对象键序并拒绝非有限数值。

    只允许 JSON 业务数据，避免非标准序列化绕过版本绑定。
    """
    return json.dumps(
        data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )


def digest(data: object) -> str:
    """对规范编码计算版本摘要。

    语义和请求分别选择内容后调用，禁止把布局混入编译结果。
    """
    return sha256(canonical(data).encode()).hexdigest()


class Contract(BaseModel):
    """拒绝非合同字段并在业务边界重新校验实例。

    嵌套容器需要在持久化和编译前独立复制。
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        hide_input_in_errors=True,
        revalidate_instances="always",
        allow_inf_nan=False,
    )


class Position(Contract):
    """单个节点的展示位置和样式。

    样式只使用固定标识，不允许上传代码、链接或模板。
    """

    x: Coordinate
    y: Coordinate
    style: Key | None = None


class Limits(Contract):
    """工作流的局部资源限制。

    实际编译时还需与部署限制和授权预算求交。
    """

    max_nodes: int = Field(default=100, strict=True, ge=2, le=256)
    max_parallel: int = Field(default=4, strict=True, ge=1, le=16)
    max_depth: int = Field(default=3, strict=True, ge=1, le=8)


class Variable(Contract):
    """预声明的输入别名或单写运行变量。

    声明阶段不解析节点结果，运行变量的修改由 M09 按版本提交。
    """

    name: Key
    type: ValueType
    source: str | None = Field(default=None, max_length=256)
    mutable: bool = Field(default=False, strict=True)


class Binding(Contract):
    """引用输入、先行节点的结果或运行变量。

    可选标记允许来源缺失，缺省值与显式空值分开表示。
    """

    ref: str = Field(strict=True, min_length=1, max_length=256)
    optional: bool = Field(default=False, strict=True)
    default: JsonValue = None
    use_default: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def check_default(self) -> Self:
        """不能隐式丢弃调用者设置的默认值。

        默认值仅能补充可选来源，且不能把空值当作已定义的业务值。
        """
        if self.use_default != (self.default is not None) or (
            self.use_default and not self.optional
        ):
            raise ValueError("默认值应与可选来源一起声明")
        return self


class Node(Contract):
    """节点声明不含任意执行器或内嵌源码。

    实际的执行器、参数和超时上限由已审核目录定义。
    """

    node_id: Key
    type_key: Key
    type_version: str = Field(strict=True, pattern=r"^[1-9][0-9]{0,5}$")
    config: dict[Key, JsonValue] = Field(default_factory=dict, max_length=32, repr=False)
    input_bindings: dict[Key, Binding] = Field(default_factory=dict, max_length=128, repr=False)
    output_ports: dict[Key, ValueType] = Field(default_factory=dict, max_length=128)
    error_policy: Literal["stop", "optional"] = "stop"
    timeout_ms: int = Field(default=30000, strict=True, ge=1, le=3600000)
    retries: int = Field(default=0, strict=True, ge=0, le=3)
    budget_ref: UUID | None = None

    @field_validator("budget_ref")
    @classmethod
    def valid_budget(cls, value: UUID | None) -> UUID | None:
        """显式声明的预算必须是非空引用。

        未指定预算与有效预算分开表达，编译时仍须检查实际授权。
        """
        if value is not None and not value.int:
            raise ValueError("预算引用无效")
        return value


class Edge(Contract):
    """有向控制边及其受限条件数据。

    分支顺序显式声明，画布连线顺序不参与选择。
    """

    edge_id: Key
    source: Key
    source_port: Key = "out"
    target: Key
    target_port: Key = "in"
    condition: dict[str, JsonValue] | None = Field(default=None, repr=False)
    order: int = Field(default=0, strict=True, ge=0, le=1023)


class WorkflowRevision(Contract):
    """不可变的工作流修订请求。

    只有验证过的业务结构参与语义，布局单独保存和返回。
    """

    schema_version: Literal["1.0"] = "1.0"
    semantic_version: str = Field(
        strict=True, pattern=r"^(0|[1-9][0-9]{0,5})(\.(0|[1-9][0-9]{0,5})){2}$"
    )
    input_schema: dict[str, Any] = Field(repr=False)
    output_schema: dict[str, Any] = Field(repr=False)
    variables: tuple[Variable, ...] = Field(default=(), max_length=256)
    nodes: tuple[Node, ...] = Field(min_length=2, max_length=256)
    edges: tuple[Edge, ...] = Field(max_length=1024)
    limits: Limits = Field(default_factory=Limits)
    layout: dict[Key, Position] = Field(default_factory=dict, max_length=256)

    @field_validator("input_schema", "output_schema")
    @classmethod
    def business_schema(cls, value: Any) -> dict[str, Any]:
        """沿用 M05 受限结构协议，不允许任意正则或外部引用。

        输入和输出均采用显式封闭对象，避免未声明字段进入变量空间。
        """
        schema = RevisionSpec.validate_schema(value)
        if schema.get("additionalProperties") is not False:
            raise ValueError("工作流根对象须显式禁止额外字段")
        return schema

    @model_validator(mode="after")
    def bounded(self) -> Self:
        """先做结构限额及命名空间检查，避免规范化时覆盖同名项。

        路径可达性和支配分析由编译器处理，草稿允许尚未连线。
        """
        ids = {n.node_id for n in self.nodes}
        if len(ids) != len(self.nodes) or not self.layout.keys() <= ids:
            raise ValueError("节点重复或布局引用未知节点")
        if len({e.edge_id for e in self.edges}) != len(self.edges):
            raise ValueError("边标识重复")
        if any(edge.source not in ids or edge.target not in ids for edge in self.edges):
            raise ValueError("边引用未知节点")
        if len({v.name for v in self.variables}) != len(self.variables):
            raise ValueError("变量名重复")
        if (
            len(ids) > self.limits.max_nodes
            or len(canonical(self.model_dump(mode="json")).encode()) > 1048576
        ):
            raise ValueError("工作流超过登记上限")
        return self

    def semantic(self) -> dict[str, Any]:
        """分离画布和业务定义，稳定排序集合式字段。

        不重排条件表达式内部参数或其他具有业务顺序的数组。
        """
        body = self.model_dump(mode="json", exclude={"layout"})
        body["nodes"].sort(key=lambda item: item["node_id"])
        body["edges"].sort(key=lambda item: (item["source"], item["order"], item["edge_id"]))
        body["variables"].sort(key=lambda item: item["name"])
        return body

    def semantic_digest(self) -> str:
        """返回工作流的语义指纹。

        前端拖拽和传输时的数组重排不会改变执行含义。
        """
        return digest(self.semantic())


class CreateWorkflow(Contract):
    """当前已授权项目下的定义登记命令。

    请求体不能提供所有人、租户和权限。
    """

    workflow_key: Key
    name: str = Field(strict=True, min_length=1, max_length=128)

    @field_validator("name")
    @classmethod
    def visible(cls, value: str) -> str:
        """拒绝空白或带控制符的名称。

        参数不写入运行日志。
        """
        if not value.isprintable() or value.strip() != value:
            raise ValueError("工作流名称无效")
        return value


class NewRevision(Contract):
    """只允许从明确的定义版本追加修订。

    旧修订不能原地覆盖。
    """

    expected_revision: Version
    revision: WorkflowRevision


class WorkflowInfo(CreateWorkflow):
    """当前项目可见的工作流定义。

    row_version 可用于下一次并发版本判断。
    """

    workflow_id: UUID
    row_version: Version


class WorkflowPage(Contract):
    """使用排他游标读取可见定义。

    仅返回已授权对象的标识。
    """

    items: tuple[WorkflowInfo, ...]
    next_cursor: UUID | None = None


class RevisionRef(Contract):
    """持久化修订的最小标识。

    不表示已经编译通过或批准发布。
    """

    workflow_id: UUID
    revision_id: UUID
    version: Version
    row_version: Version
    semantic_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class StoredRevision(RevisionRef):
    """经过权限和摘要复核的原始修订。

    修改布局也要以新的修订保存。
    """

    revision: WorkflowRevision = Field(repr=False)


class OpenWorkflow(Contract):
    """编辑器重新打开工作流时的一致视图。

    新定义没有修订，保存条件来自同次读取的定义版本。
    """

    workflow: WorkflowInfo
    latest: StoredRevision | None


class RevisionSummary(RevisionRef):
    """可用于选择历史版本的轻量摘要。

    修订号区分布局调整，语义版本和指纹标识业务图。
    """

    schema_version: str
    semantic_version: str
    created_at: AwareDatetime


class RevisionPage(Contract):
    """单一已授权工作流的修订历史，按修订号从新至旧。

    后续分页从游标之前的修订继续，不因新保存的草稿而重复。
    """

    workflow: WorkflowInfo
    items: tuple[RevisionSummary, ...]
    next_cursor: Version | None = None
