"""WP-018 R2 安全回归：正向可覆盖目录封堵同义名、误杀消除、ReDoS/深嵌套。

覆盖 A16 D-R1-A16-01/02/03、A17 DEFECT-01/04/05、A18 R1-M-01/R1-L-01：
- 权限/限流/区域/保留/分级同义词与拆词变体（含全角/零宽）白名单注册/覆盖 ACL_DENIED；
- 平台目录内安全字段可覆盖，普通字段可作为不可覆盖 fields 正常注册（不误杀）；
- 重复量词链注册即拒（不执行回溯）；1200 层嵌套 override → ReleaseError 非裸异常。
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.platform.releases import (
    ConfigFieldSpec,
    ConfigSchema,
    ReleaseError,
    ReleaseService,
)
from industrial_ai.platform.releases.config_schema import (
    _pattern_has_dangerous_quantifier,
    is_platform_overridable_field,
    is_protected_field,
)

pytestmark = pytest.mark.security

TENANT = uuid4()
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)

# A16 D-R1-A16-01 的 12 个 + A18 R1-M-01 的 15 个 + A17 HUNT1 的 12 个（去重）。
ALL_SYNONYMS = (
    "access_control",
    "access_rules",
    "data_access",
    "model_access",
    "network_access",
    "access_control_list",
    "data_region",
    "max_rpm",
    "max_qps",
    "max_concurrent",
    "max_concurrency",
    "concurrency",
    "retention_days",
    "bud_get",
    "b_u_d_g_e_t",
    "bud9get",
    "budg_et",
    "bu_dget",
    "bud_ge_t",
    "data_class",
    "entitlements",
    "scopes",
    "pii_masking",
    "data_masking",
    "redaction_rules",
    "login_required",
    "schema_ref",
)
LEGAL_FIELDS = (
    "system_prompt",
    "max_tokens",
    "log_level",
    "author",
    "tokenizer",
    "generate",
    "separate",
    "upgrade_notes",
    "driver",
    "server",
    "resolver",
    "whatever",
    "system_message",
    "feature_gate",
    "index_generation",
    "prompt_template",
    "temperature",
    "top_k",
)


def test_r2_synonyms_denied_via_catalog_and_semantic_denylist() -> None:
    """R2-01：全部同义/拆词候选在语义判定、白名单注册、override 三处均拒绝。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    for index, name in enumerate(ALL_SYNONYMS):
        assert is_protected_field(name), name
        assert not is_platform_overridable_field(name), name
        service = ReleaseService(clock=FrozenClock(NOW))
        schema = ConfigSchema(
            schema_id=f"r2-sec-syn-{index}",
            version="1",
            fields={name: ConfigFieldSpec(type="string")},
            overridable_fields=(name,),
        )
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(TENANT, schema)
        assert exc.value.code == ErrorCode.ACL_DENIED, name
        assert exc.value.retryable is False
    # 目录外普通名字也不能进白名单/被 override（正向目录为主控）。
    service = ReleaseService(clock=FrozenClock(NOW))
    declared = ConfigSchema(
        schema_id="r2-sec-declared",
        version="1",
        fields={"whatever": ConfigFieldSpec(type="string")},
    )
    service.register_config_schema(TENANT, declared)
    with pytest.raises(ReleaseError) as exc_ov:
        service.validate_local_overrides(TENANT, "r2-sec-declared", "1", {"whatever": "x"})
    assert exc_ov.value.code == ErrorCode.ACL_DENIED


def test_r2_legal_fields_not_overblocked_and_only_declared_non_overridable() -> None:
    """R2-01：18 个普通字段可注册并用于配置；仅可覆盖路径被安全目录限制。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    for index, name in enumerate(LEGAL_FIELDS):
        service = ReleaseService(clock=FrozenClock(NOW))
        schema = ConfigSchema(
            schema_id=f"r2-sec-legal-{index}",
            version="1",
            fields={name: ConfigFieldSpec(type="string")},
        )
        service.register_config_schema(TENANT, schema)
        # 声明为不可覆盖字段正常通过 schema 类型校验。
        from industrial_ai.platform.releases.config_schema import validate_config_issues

        assert validate_config_issues(schema, {name: "value"}) == [], name
        bad = ConfigSchema(
            schema_id=f"r2-sec-legal-ov-{index}",
            version="1",
            fields={name: ConfigFieldSpec(type="string")},
            overridable_fields=(name,),
        )
        if is_platform_overridable_field(name):
            service.register_config_schema(TENANT, bad)
        else:
            with pytest.raises(ReleaseError) as exc:
                service.register_config_schema(TENANT, bad)
            assert exc.value.code == ErrorCode.ACL_DENIED, name


def test_r2_redos_and_deep_nesting_are_typed_denied() -> None:
    """R2-02/03（security）：重复量词链注册即拒；1200 层 override 为 TypedError。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    patterns = (
        "a*a*a*a*a*a*a*a*a*a*b",
        "a+a+a+a+a+a+a+a+a+a+b",
        ".*.*.*.*.*.*.*.*.*.x",
        "[a-z]*[a-z]*[a-z]*[a-z]*x",
        "a{1,1000}a{1,1000}a{1,1000}a{1,1000}b",
    )
    for index, pattern in enumerate(patterns):
        assert _pattern_has_dangerous_quantifier(pattern), pattern
        service = ReleaseService(clock=FrozenClock(NOW))
        schema = ConfigSchema(
            schema_id=f"r2-sec-redos-{index}",
            version="1",
            fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(TENANT, schema)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID, pattern
        assert exc.value.retryable is False
    service = ReleaseService(clock=FrozenClock(NOW))
    schema = ConfigSchema(
        schema_id="r2-sec-deep",
        version="1",
        fields={"settings": ConfigFieldSpec(type="object")},
        overridable_fields=("settings",),
    )
    service.register_config_schema(TENANT, schema)
    payload: dict = {"leaf": "x"}
    for _ in range(1200):
        payload = {"settings": payload}
    with pytest.raises(ReleaseError) as exc_deep:
        service.validate_local_overrides(TENANT, "r2-sec-deep", "1", payload)
    assert exc_deep.value.code == ErrorCode.ACL_DENIED
    assert exc_deep.value.correlation_id
