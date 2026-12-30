"""TC-019-POS 和 TC-019-NEG 的修订模型离线验证。

锁定摘要的稳定性、外部输入副本、直接引用的唯一性以及并发版本边界。
"""

import pytest
from pydantic import ValidationError

from industrial_ai.runtime.agent_registry.contracts import CreateRevision, RetireAgent, RevisionSpec

pytestmark = pytest.mark.unit


def _revision(**changes: object) -> RevisionSpec:
    """构造虚构工厂问答修订并应用单个测试指定的差异。

    每次返回独立对象，避免参数化用例之间共享可变 Schema。
    """
    return RevisionSpec.model_validate(
        {
            "type": "configured",
            "role_key": "qa",
            "execution_strategy": "qa",
            "input_schema": {"type": "object", "properties": {"问题": {"type": "string"}}},
            "output_schema": {"type": "object"},
            "prompt_ref": {"resource_key": "prompt", "version": "1"},
            "model_profile_ref": {"resource_key": "llm", "version": "1"},
            **changes,
        }
    )


def test_digest_is_stable_for_json_keys_and_tracks_all_changes() -> None:
    """对象键顺序不影响摘要，角色、策略、Schema 和依赖变更必须影响摘要。

    调用方在验证后继续修改原始输入不得改变已经登记的候选快照。
    """
    original = _revision()
    schema = {"properties": {"问题": {"type": "string"}}, "type": "object"}
    equivalent = _revision(input_schema=schema, memory_policy_ref=None, skill_refs=[])
    schema["properties"]["问题"]["type"] = "integer"
    assert original.digest() == equivalent.digest()
    variants = [
        _revision(role_key="writer"),
        _revision(execution_strategy="extractor"),
        _revision(input_schema=schema),
        _revision(prompt_ref={"resource_key": "prompt", "version": "2"}),
        _revision(tool_refs=[{"resource_key": "tool", "version": "1"}]),
    ]
    assert len({item.digest() for item in (original, *variants)}) == len(variants) + 1
    original.input_schema["$ref"] = "#"
    with pytest.raises(ValidationError):
        original.digest()


@pytest.mark.parametrize("field", ["skill_refs", "tool_refs", "knowledge_bindings"])
@pytest.mark.parametrize("version", ["1", "2"])
def test_repeated_resource_keys_rejected(field: str, version: str) -> None:
    """无论重复版本还是冲突版本，同类依赖的资源键都必须唯一。

    避免因输入数组先后顺序产生隐式版本选择。
    """
    refs = [{"resource_key": "shared", "version": v} for v in ("1", version)]
    with pytest.raises(ValidationError, match="同类资源键"):
        _revision(**{field: refs})


@pytest.mark.parametrize("invalid", [-1, True, 1.0, "1", None])
def test_expected_revision_is_a_strict_integer(invalid: object) -> None:
    """版本比较只接受真实整数，拒绝布尔、字符串与非整数的自动转换。

    首次创建可以从零开始，注销必须指向已经存在的定义版本。
    """
    with pytest.raises(ValidationError):
        CreateRevision.model_validate({"expected_revision": invalid, "definition": _revision()})
    with pytest.raises(ValidationError):
        RetireAgent.model_validate({"expected_revision": invalid})
    with pytest.raises(ValidationError):
        RetireAgent(expected_revision=0)
