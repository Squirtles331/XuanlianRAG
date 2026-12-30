"""M05 智能体定义、修订及发布绑定的输入契约。

租户、调用人和授权范围来自可信上下文。修订仅携带固定依赖与已知策略键，
不接受外部 Schema、脚本、模型地址、审批记录或运行状态。
"""

import hashlib
import json
import math
import re
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.contracts import ManifestDependency

_KINDS = {
    "prompt_ref": "prompt_revision",
    "model_profile_ref": "model_profile",
    "retrieval_profile_ref": "retrieval_profile",
    "context_profile_ref": "context_profile",
    "memory_policy_ref": "memory_policy",
    "skill_refs": "skill",
    "tool_refs": "tool",
    "knowledge_bindings": "knowledge_generation",
    "industry_bundle_ref": "industry_bundle",
    "workflow_ref": "workflow",
    "eval_profile_ref": "evaluation_profile",
    "policy_ref": "policy",
    "budget_ref": "budget",
}
_SCHEMA_FIELDS = {
    "object": {"properties", "required", "additionalProperties"},
    "array": {"items", "minItems", "maxItems"},
    "string": {"enum", "minLength", "maxLength"},
    "integer": {"minimum", "maximum"},
    "number": {"minimum", "maximum"},
    "boolean": set(),
}


def _text(value: str) -> str:
    """拒绝空白边界、控制符及不可打印字符。

    保留原始标识的大小写和 Unicode 内容，不通过隐式修剪合并两个不同键。
    """
    if not value or value.strip() != value or not value.isprintable():
        raise ValueError("文本需非空、可打印且无首尾空白")
    return value


_Key = Annotated[
    str,
    Field(strict=True, min_length=1, max_length=128, pattern=r"^[\w.:-]+$"),
    AfterValidator(_text),
]
_Label = Annotated[str, Field(strict=True, min_length=1, max_length=128), AfterValidator(_text)]
_Purpose = Annotated[str, Field(strict=True, min_length=1, max_length=64), AfterValidator(_text)]


class _Request(BaseModel):
    """仅接受显式声明的请求字段，禁止注入身份、权限或版本状态。

    验证失败时隐藏异常字符串里的原始输入，HTTP 层仍须返回脱敏错误。
    """

    model_config = ConfigDict(
        frozen=True, extra="forbid", hide_input_in_errors=True, revalidate_instances="always"
    )


class CreateAgent(_Request):
    """创建租户内唯一的智能体定义。

    所有者由服务端赋予，名称不参与权限判断。
    """

    agent_key: _Key
    name: _Label


class ResourceRef(_Request):
    """按资源键和固定版本描述同租户依赖。

    资源种类由修订字段确定，调用方不能自行换成其他资源种类。
    """

    resource_key: _Key
    version: str = Field(
        strict=True, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9.+_-]*$"
    )

    @field_validator("version")
    @classmethod
    def fixed_version(cls, value: str) -> str:
        """拒绝浮动别名与通配版本，保留显式版本号及其固定标签。

        具体版本是否存在、有效且获批，须由 M04 在发布时核实。
        """
        if value.lower() in {
            "latest",
            "current",
            "active",
            "default",
            "head",
            "stable",
            "main",
            "master",
        } or re.search(r"(^|\.)[xX]($|\.)", value):
            raise ValueError("资源引用必须提供固定版本")
        return value


def _range(node: dict[str, Any], low: str, high: str) -> None:
    """检查上下界的真实数值类型与顺序，防止布尔值被当成整数。

    长度及数组容量只允许非负整数，数值范围禁止无穷和非数。
    """
    for field in (low, high):
        if field not in node:
            continue
        value = node[field]
        if low == "minimum":
            if type(value) not in (int, float) or (
                isinstance(value, float) and not math.isfinite(value)
            ):
                raise ValueError("数值上下界必须为有限数")
        elif type(value) is not int or value < 0:
            raise ValueError("长度上下界必须为非负整数")
    if low in node and high in node and node[low] > node[high]:
        raise ValueError("下界不得超过上界")


def _validate_schema(schema: Any) -> dict[str, Any]:
    """按有限的 JSON Schema 子集核对输入输出，返回脱离请求原对象的副本。

    对象根允许标量、嵌套对象和有明确元素类型的数组。先限制节点、深度和
    关键字，再进行 JSON 序列化，避免循环容器、深嵌套或外部引用进入持久层。
    """
    pending = [(schema, 1)]
    visited = 0
    while pending:
        node, depth = pending.pop()
        visited += 1
        if depth > 8 or visited > 256 or type(node) is not dict:
            raise ValueError("Schema 结构无效或超过深度与节点上限")
        kind = node.get("type")
        if type(kind) is not str or kind not in _SCHEMA_FIELDS or (depth == 1 and kind != "object"):
            raise ValueError("Schema 必须是对象根且节点类型受支持")
        if node.keys() - {"type"} - _SCHEMA_FIELDS[kind]:
            raise ValueError("Schema 包含未支持的关键字")

        # 只沿 properties 和 items 进入子节点，禁止解析 URI、引用图或执行正则。
        # required 必须对应已声明属性，避免登记无法满足的输入输出契约。
        if kind == "object":
            props = node.get("properties", {})
            required = node.get("required", [])
            if (
                type(props) is not dict
                or len(props) > 128
                or any(type(key) is not str or len(key) > 128 for key in props)
                or type(required) is not list
                or len(required) > len(props)
                or any(type(key) is not str or key not in props for key in required)
                or len(set(required)) != len(required)
                or node.get("additionalProperties", False) is not False
            ):
                raise ValueError("Schema 对象属性、必填项或额外属性规则无效")
            for key in props:
                _text(key)
            pending.extend((child, depth + 1) for child in props.values())
        elif kind == "array":
            _range(node, "minItems", "maxItems")
            pending.append((node.get("items"), depth + 1))
        elif kind == "string":
            _range(node, "minLength", "maxLength")
            if "enum" in node:
                values = node["enum"]
                lower = node.get("minLength", 0)
                upper = min(256, node.get("maxLength", 256))
                if (
                    type(values) is not list
                    or not 1 <= len(values) <= 64
                    or any(
                        type(item) is not str
                        or not lower <= len(item) <= upper
                        or not item.isprintable()
                        for item in values
                    )
                    or len(set(values)) != len(values)
                ):
                    raise ValueError("字符串枚举必须非空、无重复且满足长度要求")
        elif kind in {"integer", "number"}:
            _range(node, "minimum", "maximum")

    encoded = json.dumps(schema, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(encoded.encode("utf-8")) > 65_536:
        raise ValueError("Schema 超出字节上限")
    return json.loads(encoded)


class RevisionSpec(_Request):
    """保存完整修订内容，显式区分配置型和已注册代码型策略。

    引用只描述执行所需的已发布资源，无法赋权。版本号由服务在并发检查后分配。
    """

    type: Literal["configured", "registered"]
    role_key: _Key
    execution_strategy: _Key
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    prompt_ref: ResourceRef
    model_profile_ref: ResourceRef
    retrieval_profile_ref: ResourceRef | None = None
    context_profile_ref: ResourceRef | None = None
    memory_policy_ref: ResourceRef | None = None
    skill_refs: tuple[ResourceRef, ...] = Field(default=(), max_length=128)
    tool_refs: tuple[ResourceRef, ...] = Field(default=(), max_length=128)
    knowledge_bindings: tuple[ResourceRef, ...] = Field(default=(), max_length=128)
    industry_bundle_ref: ResourceRef | None = None
    workflow_ref: ResourceRef | None = None
    eval_profile_ref: ResourceRef | None = None
    policy_ref: ResourceRef | None = None
    budget_ref: ResourceRef | None = None

    @field_validator("input_schema", "output_schema", mode="before")
    @classmethod
    def validate_schema(cls, value: Any) -> dict[str, Any]:
        """写入前校验输入与输出的完整结构，保留对象字段顺序。

        拒绝未知关键字，防止把运行时不能执行的约束登记成可用契约。
        """
        return _validate_schema(value)

    @model_validator(mode="after")
    def unique_references(self) -> Self:
        """同一类资源每个键只允许出现一次，消除版本歧义。

        不同种类的同名资源相互独立，允许分别固定。
        """
        for refs in (self.skill_refs, self.tool_refs, self.knowledge_bindings):
            if len({ref.resource_key for ref in refs}) != len(refs):
                raise ValueError("同类资源键重复或版本冲突")
        return self

    def digest(self) -> str:
        """为完整修订计算规范 JSON 摘要，供发布时核查清单内容。

        对象键按字典序排列，数组保留声明顺序，显式缺省值与默认值一致。
        """
        # frozen 只能阻止字段重新赋值，不能阻止直接修改 Schema 内部字典。
        # 摘要是发布校验依据，必须先对待序列化快照重新核验，拒绝绕过构造器的变更。
        snapshot = type(self).model_validate(self)
        payload = json.dumps(
            snapshot.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def dependencies(self) -> tuple[ManifestDependency, ...]:
        """将各引用按字段映射为稳定排序的 M04 直接依赖。

        本方法不选择活跃版本、不展开传递闭包，不绕过发布服务的实时复核。
        """
        result = []
        for field, kind in _KINDS.items():
            value = getattr(self, field)
            if value is None:
                continue
            for ref in value if isinstance(value, tuple) else (value,):
                result.append(
                    ManifestDependency(
                        resource_kind=kind,
                        resource_key=ref.resource_key,
                        required_version=ref.version,
                    )
                )
        return tuple(sorted(result, key=lambda dep: (dep.resource_kind, dep.resource_key)))

    def check_strategy(self, registered: frozenset[str]) -> None:
        """只接受内置配置策略或服务端传入的已审核代码策略。

        仅按键精确比对，不尝试动态导入、求值或执行。拒绝时不回显策略原文。
        """
        allowed = {"qa", "extractor"} if self.type == "configured" else registered
        if self.execution_strategy not in allowed:
            raise DomainError(ErrorCode.NODE_DISABLED, "智能体执行策略未启用")


class CreateRevision(_Request):
    """用预期版本创建修订，首次修订的预期版本为零。

    禁止将字符串、布尔值等宽松转换为并发控制版本。
    """

    expected_revision: int = Field(strict=True, ge=0)
    definition: RevisionSpec


class BindRelease(_Request):
    """按既有修订和联合发布清单申请用途绑定。

    发布状态、资源范围及当前权限均由服务端复核，绑定本身不授予访问许可。
    """

    revision_id: UUID
    manifest_id: UUID
    purpose: _Purpose


class RetireAgent(_Request):
    """按定义当前版本注销智能体。

    只用于阻断后续新运行，不删除已存在的修订、绑定和运行历史。
    """

    expected_revision: int = Field(strict=True, ge=1)
