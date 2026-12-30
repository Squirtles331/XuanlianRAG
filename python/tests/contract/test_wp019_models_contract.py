"""M05-FUNC 受控修订与 M04 直接依赖的契约测试。

以两个不同配置的智能体检查输入输出、固定版本及请求边界，不发起模型调用。
"""

from uuid import uuid4

import pytest

from industrial_ai.platform.releases.contracts import ManifestDependency
from industrial_ai.runtime.agent_registry.contracts import (
    BindRelease,
    CreateAgent,
    CreateRevision,
    RetireAgent,
    RevisionSpec,
)

pytestmark = pytest.mark.contract


def test_m05_commands_roundtrip_and_revision_limits() -> None:
    """验证创建、修订、用途绑定与注销请求能稳定通过 JSON 往返。

    身份和租户不属于请求字段，绑定只接收明确的修订与清单标识。
    """
    create = CreateAgent(agent_key="a" * 128, name="工" * 128)
    revision = CreateRevision.model_validate_json(
        '{"expected_revision":0,"definition":{"type":"configured","role_key":"consultant",'
        '"execution_strategy":"qa","input_schema":{"type":"object"},'
        '"output_schema":{"type":"object"},"prompt_ref":{"resource_key":"prompt","version":"1"},'
        '"model_profile_ref":{"resource_key":"llm","version":"1"}}}'
    )
    bind = BindRelease(revision_id=uuid4(), manifest_id=uuid4(), purpose="p" * 64)
    retire = RetireAgent(expected_revision=1)
    for request in (create, revision, bind, retire):
        assert type(request).model_validate_json(request.model_dump_json()) == request
    assert set(create.model_dump()) == {"agent_key", "name"}
    assert set(bind.model_dump()) == {"revision_id", "manifest_id", "purpose"}
    assert revision.definition.dependencies() == (
        ManifestDependency(resource_kind="model_profile", resource_key="llm", required_version="1"),
        ManifestDependency(
            resource_kind="prompt_revision", resource_key="prompt", required_version="1"
        ),
    )
    assert (
        revision.definition.digest()
        == "dc8ce86bb651377729dee35b11bf9095567fb9a60fc536579a0fba1a072796bf"
    )


def test_m05_all_reference_kinds_and_schema_are_per_agent() -> None:
    """核对十三类跨模块依赖的固定三元组及不同智能体的角色与策略。

    同一资源键在不同资源类型下可以独立固定版本，不能因键相同被折叠。
    """
    kinds = {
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
    refs = {}
    expected = set()
    for index, (field, kind) in enumerate(kinds.items(), start=1):
        ref = {"resource_key": "factory", "version": f"1.{index}.0"}
        refs[field] = [ref] if field.endswith("s") else ref
        expected.add((kind, ref["resource_key"], ref["version"]))
    definition = {
        "type": "registered",
        "role_key": "analyst",
        "execution_strategy": "metrics.v2",
        "input_schema": {
            "type": "object",
            "properties": {
                "line": {"type": "string", "enum": ["A", "B"], "minLength": 1, "maxLength": 1},
                "days": {"type": "integer", "minimum": 1, "maximum": 31},
            },
            "required": ["line"],
            "additionalProperties": False,
        },
        "output_schema": {
            "type": "object",
            "properties": {
                "values": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 31,
                    "items": {"type": "number", "minimum": 0.0},
                },
                "confirmed": {"type": "boolean"},
            },
        },
        **refs,
    }
    first = RevisionSpec.model_validate(definition)
    second = RevisionSpec.model_validate(
        {
            **definition,
            "type": "configured",
            "role_key": "consultant",
            "execution_strategy": "extractor",
            "model_profile_ref": {"resource_key": "other", "version": "3"},
            "output_schema": {"type": "object"},
        }
    )
    first.check_strategy(frozenset({"metrics.v2"}))
    second.check_strategy(frozenset())
    assert first.digest() != second.digest()
    assert first.model_profile_ref != second.model_profile_ref
    assert first.output_schema != second.output_schema
    assert [
        (ref.resource_kind, ref.resource_key, ref.required_version) for ref in first.dependencies()
    ] == sorted(expected)
