"""M19 技能登记、发布和调用的固定数据契约。

业务说明不作为可执行代码。结构限制复用 M05 与 M06 的纯校验函数，
不会读取上游实现、加载用户文件或自动调用资源。
"""

import json
from hashlib import sha256
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

from industrial_ai.contracts.errors import DomainError
from industrial_ai.platform.releases.contracts import ManifestDependency
from industrial_ai.runtime.agent_registry.contracts import ResourceRef
from industrial_ai.runtime.agent_runtime.schema import (
    check_text,
    checked_schema,
    snapshot,
    validate_payload,
)


def digest(value: Any) -> str:
    """按稳定键序计算命令或修订摘要。

    不固定字典的插入顺序。数组顺序有业务意义，保留原值。
    """
    encoded = json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    return sha256(encoded.encode()).hexdigest()


def _label(value: str) -> str:
    """拒绝控制符、疑似凭据及不可见的首尾差异。

    仅对业务标识和描述使用，禁止自动改写用户提供的版本。
    """
    if not value.isprintable() or value != value.strip():
        raise ValueError("技能文本无效")
    return check_text(value)


_Label = Annotated[str, Field(strict=True, min_length=1, max_length=128), AfterValidator(_label)]
_Key = Annotated[_Label, Field(pattern=r"^[\w.:-]+$")]
_Purpose = Annotated[str, Field(strict=True, min_length=1, max_length=64), AfterValidator(_label)]
_Line = Annotated[str, Field(strict=True, min_length=1, max_length=1024), AfterValidator(_label)]
_CAS = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
_Refs = Annotated[tuple[ResourceRef, ...], Field(max_length=32)]


class _Data(BaseModel):
    """仅接受显式字段，不从正文中派生角色、审批及执行身份。

    重新验证已构造的对象，避免跨端口的浅复制绕过校验。
    """

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True, revalidate_instances="always"
    )


class CreateSkill(_Data):
    """登记唯一键和不可扩大的共享范围。

    私有技能只允许所属用户访问，共享技能仍需当前项目和资源授权。
    """

    skill_key: _Key
    name: _Label
    visibility: Literal["private", "project"] = "private"


class SkillExample(_Data):
    """示例是业务数据，不能通过保留字段提供调用权限。

    保存前依据本修订的输入输出契约核对示例。
    """

    payload: dict[str, Any] = Field(repr=False)
    result: dict[str, Any] = Field(repr=False)

    @field_validator("payload", "result", mode="before")
    @classmethod
    def check_data(cls, value: Any) -> dict[str, Any]:
        """生成独立数据副本并限制深度。

        拒绝循环结构、身份字段和不安全的非 JSON 值。
        """
        return snapshot(value)


class SkillSpec(_Data):
    """描述业务方法及其精确依赖。

    方法键只能选择预注册的受信实现。步骤仅为说明，输入和输出都需符合
    已登记的受限结构。调用用途必填，智能体名单为空表示不附加名单限制。
    """

    method: _Key
    steps: tuple[_Line, ...] = Field(min_length=1, max_length=32, repr=False)
    industries: tuple[_Label, ...] = Field(min_length=1, max_length=32)
    scenarios: tuple[_Label, ...] = Field(min_length=1, max_length=32)
    purposes: tuple[_Purpose, ...] = Field(min_length=1, max_length=32)
    agent_ids: tuple[UUID, ...] = Field(default=(), max_length=128)
    input_schema: dict[str, Any] = Field(repr=False)
    output_schema: dict[str, Any] = Field(repr=False)
    examples: tuple[SkillExample, ...] = Field(default=(), max_length=8, repr=False)
    prompt_refs: _Refs = ()
    skill_refs: _Refs = ()
    tool_refs: _Refs = ()

    @field_validator("input_schema", "output_schema", mode="before")
    @classmethod
    def check_schema(cls, value: Any) -> dict[str, Any]:
        """使用与运行时相同的结构子集。

        不允许用户提供脚本、远程引用或身份类字段。
        """
        return checked_schema(value)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        """拒绝含糊范围、同类重复引用及不满足契约的样例。

        在进入存储前限制定义总长，单个示例合法也不能导致整个修订无限膨胀。
        """
        for values in (self.purposes, self.agent_ids, self.industries, self.scenarios):
            if len(values) != len(set(values)):
                raise ValueError("适用范围重复")
        for refs in (self.prompt_refs, self.skill_refs, self.tool_refs):
            if len(refs) != len({ref.resource_key for ref in refs}):
                raise ValueError("同类引用只能指定一个固定版本")
        for example in self.examples:
            try:
                validate_payload(example.payload, self.input_schema)
                validate_payload(example.result, self.output_schema)
            except DomainError:
                raise ValueError("示例与技能结构不符") from None
        if len(self.model_dump_json().encode()) > 1_048_576:
            raise ValueError("技能修订过大")
        return self

    def dependencies(self) -> tuple[ManifestDependency, ...]:
        """将所有直接引用传给联合发布服务。

        固定类型、键和精确版本。传递依赖和审批由 M04 单独核实。
        """
        refs = (
            ("prompt_revision", self.prompt_refs),
            ("skill", self.skill_refs),
            ("tool", self.tool_refs),
        )
        return tuple(
            ManifestDependency(
                resource_kind=kind, resource_key=item.resource_key, required_version=item.version
            )
            for kind, entries in refs
            for item in sorted(entries, key=lambda item: item.resource_key)
        )


class AppendSkill(_Data):
    """按技能定义的并发版本追加新修订。

    本次提交不改变其他智能体已经固定的旧版本。
    """

    expected_revision: _CAS
    spec: SkillSpec


class SkillRelease(_Data):
    """关联一个已由 M04 批准的指定版本。

    回退必须重新核对原清单，不能直接信任旧发布回执。
    """

    expected_revision: _CAS
    revision_id: UUID
    manifest_id: UUID


class SkillSummary(_Data):
    """可公开的技能摘要。

    row_version 用于写入比较，latest_revision 仅指最新草稿序号。
    """

    skill_id: UUID
    skill_key: _Key
    name: _Label
    visibility: Literal["private", "project"]
    row_version: _CAS
    latest_revision: int = Field(ge=0)


class SkillPage(_Data):
    """只包含可见技能的有界列表。

    游标指向本页最后一个授权对象。
    """

    items: tuple[SkillSummary, ...]
    next_cursor: UUID | None


class RevisionReceipt(_Data):
    """登记和管理回执不返回业务内容。

    清单编号表示曾经关联，不能证明当前仍然可调用。
    """

    skill_id: UUID
    revision_id: UUID
    version: _CAS
    row_version: _CAS
    digest: str = Field(pattern="^[a-f0-9]{64}$")
    manifest_id: UUID | None
    disabled: bool


class SkillRevision(RevisionReceipt):
    """追加后业务定义不可变的技能版本。

    向受信执行器传递前依照数据库中原有摘要再次验证内容。
    """

    spec: SkillSpec = Field(repr=False)


class SkillTemplate(_Data):
    """仅提供待审批模板。

    不携带操作者或批准状态，不能直接用于注册执行器。
    """

    resource_kind: Literal["skill"] = "skill"
    resource_key: _Key
    version: str
    config: dict[str, str]
    dependencies: tuple[ManifestDependency, ...]


class SkillInvocation(_Data):
    """交由受信运行端口处理的授权技能快照。

    同时携带根引用、调用编号和已检查的依赖，避免按可变别名重新选择。
    """

    run_id: UUID
    trace_id: UUID
    ref: ResourceRef
    revision: SkillRevision = Field(repr=False)
    dependencies: tuple[SkillRevision, ...] = Field(repr=False)

    def pins(self) -> tuple[tuple[UUID, UUID | None, str], ...]:
        """只比较受审批约束的固定版本。

        其他草稿的登记会改变管理行版本，不能因此改变原调用的有效性。
        每次读取仍需复核当前 ACL、撤销以及具体修订摘要。
        """
        return tuple(
            (item.revision_id, item.manifest_id, item.digest)
            for item in (self.revision, *self.dependencies)
        )
