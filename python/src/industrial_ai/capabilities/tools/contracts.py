"""M20 的不可变注册合同、命令和受信运行请求。

公开请求只选择已审核的连接器版本。身份、预算、审批、网络目的地
均由服务端确定，永远不从模型参数中推导。
"""

import json
from hashlib import sha256
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from industrial_ai.platform.security.contracts import DataLevel

Key = Annotated[str, Field(strict=True, max_length=128, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")]
Digest = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
Revision = Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]
Expected = Annotated[int, Field(strict=True, ge=1, le=9_223_372_036_854_775_807)]
Risk = Literal["read", "candidate_write"]


def fingerprint(value: object) -> str:
    """对普通 JSON 内容计算规范摘要。

    PG 的 JSONB 未承诺对象键顺序，因此命令、清单、工具参数都按键排序。
    """
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


class _Data(BaseModel):
    """合同边界禁止未声明字段，隐藏异常中的输入内容。

    复用实例时也要重新验证，不能信任复制后被改写的字段。
    """

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True, revalidate_instances="always"
    )


class CreateTool(_Data):
    """在当前请求项目下创建唯一的工具键。

    资源键在租户内唯一，便于对接 M04 的固定版本清单。
    """

    tool_key: Key


class ToolSpec(_Data):
    """登记工具操作和数据边界，每个操作都绑定确切连接器版本。

    操作名仅用于受信目录查找，不提供类路径、脚本、地址或凭据参数。
    """

    connector_id: UUID
    connector_version: Revision
    operation: Key
    risk: Risk
    classification: DataLevel
    purposes: tuple[str, ...] = Field(min_length=1, max_length=32)
    input_schema: dict[str, Any] = Field(repr=False)
    output_schema: dict[str, Any] = Field(repr=False)

    @field_validator("purposes")
    @classmethod
    def valid_purposes(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        """用途按精确字符串匹配，不接受通配、空白或重复条目。

        排序使不同顺序提交的同一集合得到相同版本指纹。
        """
        if len(set(values)) != len(values) or any(
            not 1 <= len(v) <= 64 or v.strip() != v or not v.isprintable() or "*" in v
            for v in values
        ):
            raise ValueError("工具用途无效")
        return tuple(sorted(values))


class Connector(_Data):
    """部署方登记的已审执行器。每一操作只有一个受控目的地。

    目标摘要须来自批准的网络配置。候选写只有内部候选存储端口，
    不能委托外部业务系统完成写入。
    """

    tool_key: Key
    spec: ToolSpec
    executor_key: Key
    executor_version: Revision
    target_digest: Digest | None = None

    def digest(self) -> str:
        """将工具协议、执行器版本和出站目标一起绑定到工具修订。

        修改执行器或目标后既有授权不会静默转移。
        """
        return fingerprint(self.model_dump(mode="json"))


class AddRevision(_Data):
    """乐观并发创建修订。

    资源版本和工具修订分别计数，禁止客户端控制新修订编号。
    """

    expected_revision: Expected
    spec: ToolSpec


class Selected(_Data):
    """选择一个已经固化的修订。

    校验指向明确版本，永不解析最新别名。
    """

    version: Revision


class Change(Selected):
    """修改已登记修订的可用状态。

    状态切换需要当前定义的并发版本。
    """

    expected_revision: Expected


class BindRelease(Change):
    """关联已经审批发布的 M04 清单。

    客户端不得上送审批结论或更换工具协议。
    """

    manifest_id: UUID


class ToolInfo(_Data):
    """工具定义回执。

    只显示版本水位，最新修订不一定获准执行。
    """

    tool_id: UUID
    tool_key: Key
    row_version: Expected
    latest_revision: int = Field(strict=True, ge=0)


class ToolPage(_Data):
    """经过对象授权筛选的一页定义。

    游标只引用当前可见对象。
    """

    items: tuple[ToolInfo, ...]
    next_cursor: UUID | None = None


class RevisionInfo(ToolInfo):
    """传递修订定位和协议摘要，不返回运行配置和凭据。

    注册状态不代替运行时实时授权。
    """

    version: Revision
    digest: Digest
    manifest_id: UUID | None
    revoked: bool


class Template(_Data):
    """提供给 M04 的固定资源定义。

    配置包含 M17 所需的分级、输入结构以及资源版本摘要。
    """

    resource_kind: Literal["tool"] = "tool"
    resource_key: Key
    version: str
    config: dict[str, Any] = Field(repr=False)


class ToolCall(_Data):
    """来自可信运行端口的单次工具调用请求，禁止用作 HTTP 请求体。

    实际权限、委派、预算和租约由运行方按这些标识回查主库。
    """

    tenant_id: UUID
    project_id: UUID
    principal_id: UUID
    agent_id: UUID
    release_id: UUID
    run_id: UUID
    root_run_id: UUID
    trace_id: UUID
    budget_ref: UUID
    deadline: AwareDatetime
    purpose: str = Field(min_length=1, max_length=64)
    tool_key: Key
    version: Revision
    effect_key: Digest
    arguments: dict[str, Any] = Field(repr=False)
    classification: DataLevel


class EffectReceipt(_Data):
    """M09 回执的只读引用。

    此处不生成效果键，不记录动作状态，也不推测调用是否成功。
    """

    receipt_id: UUID
    run_id: UUID
    effect_key: Digest


class Admission(_Data):
    """一次准入产生的版本约束，仅供后续执行器对账和复核。

    不携带原始输入或网络地址，不授予再次执行的权利。
    """

    tool_id: UUID
    version: Revision
    manifest_id: UUID
    connector: Connector = Field(repr=False)
    arguments_digest: Digest
    effect_key: Digest
