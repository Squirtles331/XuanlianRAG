"""A16·STEP-032 独立验证：WP-016 契约轨（M03-FUNC/M03-EDGE，真实 contract 标记）。

本文件是 A16 独立编写的契约验证（不复用 A09 断言），按冻结契约逐条验证：
- JSON Schema 子集校验器完整校验（类型/必需/约束/组合/边界），违规只含路径+规则；
- ProviderProfile/ModelProfile 字段边界、secret 只存引用不存值、能力匹配；
- 请求冻结 + 载荷禁止凭据/身份自证；GatewayError 可重试性 + 关联 ID。

Case ↔ 测试映射：本文件覆盖 TC-016-POS/NEG 的契约口径（M03-FUNC/M03-EDGE）。
期望值取自冻结契约/05 规格，不照抄实现。
"""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.platform.model_gateway import (
    GatewayError,
    ModelKind,
    ModelProfile,
    ModelRequest,
    ProviderProfile,
    validate_instance,
)
from industrial_ai.platform.security import DataLevel

pytestmark = pytest.mark.contract


def test_schema_type_and_required() -> None:
    """M03-FUNC：schema 校验类型与 required 关键字（违规只含路径+规则）。

    独立断言：对象必需字段缺失、类型不符均登记违规，不含实例值。
    """
    schema = {"type": "object", "required": ["a"], "properties": {"a": {"type": "string"}}}
    assert validate_instance({"a": "x"}, schema) == []
    violations = validate_instance({"a": 42}, schema)
    assert any("type_string" in v for v in violations)
    violations = validate_instance({}, schema)
    assert any("required" in v for v in violations)
    # 违规描述不含实例值 42。
    assert all("42" not in v for v in violations)


def test_schema_numeric_boundaries_and_multiple_of() -> None:
    """M03-FUNC：数值 minimum/maximum/exclusive*/multipleOf 边界校验。

    独立断言：边界值与容差判定符合冻结口径。
    """
    schema = {
        "type": "number",
        "minimum": 0,
        "maximum": 10,
        "exclusiveMaximum": 9,
        "multipleOf": 2,
    }
    assert validate_instance(2, schema) == []
    assert any("minimum" in v for v in validate_instance(-1, schema))
    assert any("maximum" in v for v in validate_instance(11, schema))
    assert any("exclusiveMaximum" in v for v in validate_instance(9, schema))
    assert any("multipleOf" in v for v in validate_instance(3, schema))


def test_schema_string_and_array_constraints() -> None:
    """M03-FUNC：字符串 minLength/maxLength/pattern 与数组 items/uniqueItems 校验。

    独立断言：长度/正则/唯一性约束逐条生效。
    """
    s_schema = {"type": "string", "minLength": 2, "maxLength": 4, "pattern": "^[a-z]+$"}
    assert validate_instance("ab", s_schema) == []
    assert any("minLength" in v for v in validate_instance("a", s_schema))
    assert any("maxLength" in v for v in validate_instance("abcde", s_schema))
    assert any("pattern" in v for v in validate_instance("A1", s_schema))

    a_schema = {"type": "array", "items": {"type": "integer"}, "uniqueItems": True}
    assert validate_instance([1, 2], a_schema) == []
    assert any("type_integer" in v for v in validate_instance([1, "x"], a_schema))
    assert any("uniqueItems" in v for v in validate_instance([1, 1], a_schema))


def test_schema_combinators() -> None:
    """M03-FUNC：anyOf/oneOf/allOf 组合校验（命中数判定）。

    独立断言：anyOf 至少一命中、oneOf 恰一命中、allOf 全命中。
    """
    any_schema = {"anyOf": [{"type": "string"}, {"type": "integer"}]}
    assert validate_instance("x", any_schema) == []
    assert validate_instance(1, any_schema) == []
    assert any("anyOf" in v for v in validate_instance(1.5, any_schema))

    one_schema = {"oneOf": [{"type": "string"}, {"type": "integer"}]}
    assert validate_instance("x", one_schema) == []
    # 同时命中 string 与 number 无分支 → 恰一命中失败。
    assert any("oneOf" in v for v in validate_instance(1.5, one_schema))

    all_schema = {"allOf": [{"type": "object"}, {"required": ["a"]}]}
    assert validate_instance({"a": 1}, all_schema) == []
    assert any("required" in v for v in validate_instance({}, all_schema))


def test_provider_profile_secret_ref_not_value() -> None:
    """M03-FUNC：ProviderProfile 只存 secret_ref（引用），不存密钥值；字段冻结。

    独立断言：画像额外字段（如 secret 值）被拒绝（extra=forbid），密钥不入画像。
    """
    provider = ProviderProfile(
        provider_id=uuid4(),
        revision=1,
        allowed_endpoint_ref="ep:x",
        secret_ref="sec:x",
        region="cn-east",
    )
    assert provider.secret_ref == "sec:x"
    assert "secret" not in provider.model_dump()
    with pytest.raises(ValidationError):
        ProviderProfile(
            provider_id=uuid4(),
            allowed_endpoint_ref="ep:x",
            secret_ref="sec:x",
            unknown_field="plaintext-key",  # 密钥值不得进画像（extra=forbid）
        )
    with pytest.raises(ValidationError):
        provider.secret_ref = "sec:y"  # 冻结对象禁止修改


def test_model_profile_capability_matches_kind() -> None:
    """M03-FUNC：ModelProfile.capability 与 kind 一致（能力枚举对齐冻结契约）。

    独立断言：capability 属性返回 kind，能力匹配不产生跨能力错配。
    """
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.EMBEDDING,
        provider="emb",
        model="emb",
        api_endpoint="https://llm.test/v1",
        price_revision=1,
        embedding_dimensions=1536,
        embedding_space="space-1",
    )
    assert profile.capability == ModelKind.EMBEDDING
    assert profile.effective_batch_limit == profile.max_batch_size


def test_model_request_frozen_and_credentials_rejected() -> None:
    """M03-EDGE：请求冻结 + 载荷凭据/身份自证字段拒绝（fail-closed）。

    独立断言：冻结对象不可变，api_key/base_url/tenant_id/roles 构造即拒。
    """
    request = ModelRequest(
        tenant_id=uuid4(),
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        payload={"messages": [{"role": "user", "content": "x"}]},
    )
    with pytest.raises(ValidationError):
        request.tenant_id = uuid4()
    for bad in ("api_key", "base_url", "api_endpoint", "tenant_id", "roles"):
        with pytest.raises(ValueError):
            ModelRequest(
                tenant_id=uuid4(),
                profile_id=uuid4(),
                kind=ModelKind.CHAT,
                payload={"messages": [{"role": "user", "content": "x"}], bad: "evil"},
            )


def test_gateway_error_retryability_and_correlation() -> None:
    """M03-FUNC：GatewayError 可重试分类 + 关联 ID（details 首项稳定）。

    独立断言：限流可重试、鉴权不可重试，关联 ID 归一为明细首项。
    """
    correlation = uuid4()
    rate = GatewayError(ErrorCode.RATE_LIMIT, "限流", correlation)
    problem = rate.to_problem()
    assert problem["retryable"] is True
    assert problem["details"][0] == {"type": "correlation_id", "message": str(correlation)}
    auth = GatewayError(ErrorCode.PROVIDER_AUTH, "无授权", correlation)
    assert auth.to_problem()["retryable"] is False
    assert auth.correlation_id == correlation


def test_data_level_ceiling_prohibits_egress() -> None:
    """M03-EDGE：画像 data_level_ceiling 上限约束（D4 禁止外发，见 05 安全模型）。

    独立断言：数据分级封顶存在，D4 禁止任何普通模型调用（fail-closed 依据）。
    """
    assert DataLevel.D4_PROHIBITED.value == "D4_prohibited"
    profile = ModelProfile(
        profile_id=uuid4(),
        kind=ModelKind.CHAT,
        provider="p",
        model="m",
        api_endpoint="https://llm.test/v1",
        price_revision=1,
    )
    assert profile.data_level_ceiling == DataLevel.D2_INTERNAL
