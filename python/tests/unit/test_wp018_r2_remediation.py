"""WP-018 R2 整改离线单测：正向可覆盖目录、ReDoS 结构检查、深嵌套 TypedError。

对应 DS-0052 R2 清单（A16 D-R1-A16-01/02/03、A17 DEFECT-01/04/05、
A18 R1-M-01/R1-L-01）：
- R2-01：平台级正向可覆盖字段目录为主控，语义黑名单/归一化仅作纵深防御；
  同义名/拆词/全角/零宽全部 ACL_DENIED；普通字段（system_prompt/max_tokens/
  log_level/author/generate 等）可正常作为不可覆盖 fields 注册并使用；
- R2-02：顺序重复量词链（同原子多次量词）注册即拒，不再执行回溯；
- R2-03：1200 层嵌套 override 显式深度上限 → ReleaseError（不裸 RecursionError）。
"""

import time
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.platform.releases import (
    ConfigFieldSpec,
    ConfigRevision,
    ConfigSchema,
    ReleaseError,
    ReleaseService,
    ReleaseState,
)
from industrial_ai.platform.releases.config_schema import (
    MAX_NESTING_DEPTH,
    PLATFORM_OVERRIDABLE_FIELD_CATALOG,
    PLATFORM_OVERRIDABLE_TOKEN_CATALOG,
    _pattern_has_dangerous_quantifier,
    is_platform_overridable_field,
    is_protected_field,
)

pytestmark = pytest.mark.unit

TENANT = uuid4()
APPROVER = uuid4()
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)

# A16 D-R1-A16-01 + A17 HUNT1 + A18 R1-M-01 的同义/拆词候选（部分重叠）。
SYNONYM_CANDIDATES = (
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
    "budget_limit",
    "model_version",
    "permission_mode",
    "dataClassification",
    "dataLevel",
    "externalApi",
    "approvalPolicy",
)
# A17 HUNT2 / A16 误杀观察：应能作为不可覆盖 fields 正常注册。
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


def _svc() -> ReleaseService:
    """返回注入 FrozenClock(NOW) 的离线 ReleaseService。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ReleaseService(clock=FrozenClock(NOW))


def test_r2_positive_catalog_is_primary_and_synonyms_denied() -> None:
    """R2-01：同义/拆词/变体全部 ACL_DENIED；正向目录内安全字段仍可覆盖。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    for name in SYNONYM_CANDIDATES:
        assert is_protected_field(name), name
        assert not is_platform_overridable_field(name), name
        service = _svc()
        schema = ConfigSchema(
            schema_id=f"r2-syn-{abs(hash(name))}",
            version="1",
            fields={name: ConfigFieldSpec(type="string")},
            overridable_fields=(name,),
        )
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(TENANT, schema)
        assert exc.value.code == ErrorCode.ACL_DENIED, name
        assert exc.value.retryable is False, name

    for name in (
        "name",
        "steps",
        "mode",
        "display_name",
        "max_steps",
        "settings",
        "safe_setting",
        "only_a",
        "only_b",
        "runtime",
        "threshold",
        "temperature",
        "top_k",
    ):
        assert not is_protected_field(name), name
        assert is_platform_overridable_field(name), name

    service = _svc()
    schema = ConfigSchema(
        schema_id="r2-safe-override",
        version="1",
        fields={
            "name": ConfigFieldSpec(type="string", required=True),
            "steps": ConfigFieldSpec(type="integer", minimum=1, maximum=9),
            "mode": ConfigFieldSpec(type="string", enum=("safe", "fast")),
            "display_name": ConfigFieldSpec(type="string"),
            "max_steps": ConfigFieldSpec(type="integer", minimum=1, maximum=12),
        },
        overridable_fields=("name", "steps", "mode", "display_name", "max_steps"),
    )
    service.register_config_schema(TENANT, schema)
    assert service.validate_local_overrides(
        TENANT,
        "r2-safe-override",
        "1",
        {"name": "alpha", "steps": 3, "mode": "safe", "display_name": "A", "max_steps": 5},
    ) == {"name": "alpha", "steps": 3, "mode": "safe", "display_name": "A", "max_steps": 5}
    merged = service.apply_local_overrides(
        TENANT,
        "r2-safe-override",
        "1",
        {"name": "alpha", "steps": 1},
        {"name": "beta", "steps": 2},
    )
    assert merged == {"name": "beta", "steps": 2}
    # 目录外普通名字（whatever）即使语义不敏感也不能进入白名单/被覆盖。
    outside = ConfigSchema(
        schema_id="r2-outside",
        version="1",
        fields={"whatever": ConfigFieldSpec(type="string")},
        overridable_fields=("whatever",),
    )
    with pytest.raises(ReleaseError) as exc_out:
        service.register_config_schema(TENANT, outside)
    assert exc_out.value.code == ErrorCode.ACL_DENIED
    schema_declared = ConfigSchema(
        schema_id="r2-declared-only",
        version="1",
        fields={"whatever": ConfigFieldSpec(type="string")},
    )
    service.register_config_schema(TENANT, schema_declared)
    with pytest.raises(ReleaseError) as exc_ov:
        service.validate_local_overrides(TENANT, "r2-declared-only", "1", {"whatever": "x"})
    assert exc_ov.value.code == ErrorCode.ACL_DENIED


def test_r2_legal_fields_are_not_false_positive_in_fields_or_config() -> None:
    """R2-01：A17 HUNT2 的 18 个普通字段可注册为 fields 并正常校验配置。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    for index, name in enumerate(LEGAL_FIELDS):
        service = _svc()
        schema = ConfigSchema(
            schema_id=f"r2-legal-{index}",
            version="1",
            fields={name: ConfigFieldSpec(type="string")},
        )
        service.register_config_schema(TENANT, schema)
        revision = service.save_config_revision(
            ConfigRevision(
                tenant_id=TENANT,
                config_key="k",
                revision=1,
                config={name: "value"},
            )
        )
        validated = service.validate_config_revision(revision.revision_id, schema.schema_id, "1")
        assert validated.state == ReleaseState.VALIDATED, name
        # 仅"可覆盖"路径受保护：不在平台目录内的普通字段不可进白名单；
        # temperature/top_k 属于平台目录内的安全调参字段，允许可覆盖。
        bad = ConfigSchema(
            schema_id=f"r2-legal-ov-{index}",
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


def test_r2_catalog_definitions_are_semantically_safe() -> None:
    """R2-01：平台目录里的每个名字/词根都不得命中语义黑名单（防自相矛盾）。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    for name in PLATFORM_OVERRIDABLE_FIELD_CATALOG:
        assert is_protected_field(name) is False, name
        assert is_platform_overridable_field(name) is True, name
    for token in PLATFORM_OVERRIDABLE_TOKEN_CATALOG:
        assert not is_protected_field(token), token
    # 目录外/超长 token 组合不自动许可。
    assert is_platform_overridable_field("name_name_name_name_name") is False
    assert is_platform_overridable_field("name_whatever") is False
    assert is_platform_overridable_field("system_prompt") is False


def test_r2_repeated_quantifier_atoms_rejected_generally() -> None:
    """R2-02：同原子重复量词链（A16/A17/A18 全部样例+变体）注册即拒；安全式通过。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    dangerous = (
        "a*a*a*a*a*a*a*a*a*a*b",
        "a+a+a+a+a+a+a+a+a+a+b",
        ".*.*.*.*.*.*.*.*.*.x",
        "[a-z]*[a-z]*[a-z]*[a-z]*x",
        "a{1,1000}a{1,1000}a{1,1000}a{1,1000}b",
        "b*b*b*b*b*c",  # 不同原子/字符
        r"\d+\d+\d+x",  # 转义原子
        "(?:ab)*(?:ab)*c",  # 同分组原子
        "(a+)+$",
        "([a-z]+)*$",
        "(a|aa)+$",
        "a{5000}",
    )
    for index, pattern in enumerate(dangerous):
        assert _pattern_has_dangerous_quantifier(pattern), pattern
        service = _svc()
        schema = ConfigSchema(
            schema_id=f"r2-redos-{index}",
            version="1",
            fields={"name": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(TENANT, schema)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID, pattern
    safe = (
        "[a-z][a-z0-9_-]*",
        "[a-z]+",
        "[A-Za-z][A-Za-z0-9 _-]{0,31}",
        "[a-z]{1,8}",
    )
    for index, pattern in enumerate(safe):
        assert not _pattern_has_dangerous_quantifier(pattern), pattern
        service = _svc()
        service.register_config_schema(
            TENANT,
            ConfigSchema(
                schema_id=f"r2-safe-pattern-{index}",
                version="1",
                fields={"name": ConfigFieldSpec(type="string", pattern=pattern)},
            ),
        )


def test_r2_deep_nested_override_is_typed_acl_denied_not_recursion_error() -> None:
    """R2-03：1200 层嵌套 override（A16 复现）→ ReleaseError ACL_DENIED。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    assert MAX_NESTING_DEPTH < 1200
    service = _svc()
    schema = ConfigSchema(
        schema_id="r2-deep",
        version="1",
        fields={"settings": ConfigFieldSpec(type="object")},
        overridable_fields=("settings",),
    )
    service.register_config_schema(TENANT, schema)
    payload: dict = {"leaf": "x"}
    for _ in range(1200):
        payload = {"settings": payload}
    with pytest.raises(ReleaseError) as exc:
        service.validate_local_overrides(TENANT, "r2-deep", "1", payload)
    assert exc.value.code == ErrorCode.ACL_DENIED
    assert exc.value.retryable is False
    assert exc.value.correlation_id
    # 基线 config 超深也不能裸 RecursionError（走 JSON 大小上限的受控拒绝）。
    with pytest.raises(ReleaseError) as exc_base:
        service.apply_local_overrides(TENANT, "r2-deep", "1", payload, {})
    assert exc_base.value.code == ErrorCode.MODEL_SCHEMA_INVALID


def test_r2_redos_rejection_is_constant_time_and_never_retraces() -> None:
    """R2-02：危险量词链在注册阶段被快速拒绝（毫秒级），不进入回溯执行。

    计时验证：4 类已知绕过 + 字符类重复量词，每个 register 均 <1s 且抛
    MODEL_SCHEMA_INVALID；不会对 30 字符输入做 re.fullmatch 回溯。
    """
    patterns = (
        "a*a*a*a*a*a*a*a*a*a*b",
        "a+a+a+a+a+a+a+a+a+a+b",
        ".*.*.*.*.*.*.*.*.*.x",
        "[a-z]*[a-z]*[a-z]*[a-z]*x",
        "a{1,1000}a{1,1000}a{1,1000}a{1,1000}b",
    )
    started = time.perf_counter()
    for index, pattern in enumerate(patterns):
        service = _svc()
        schema = ConfigSchema(
            schema_id=f"r2-timing-{index}",
            version="1",
            fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(TENANT, schema)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    elapsed = time.perf_counter() - started
    assert elapsed < 1.0, f"ReDoS 校验拒绝耗时异常: {elapsed:.3f}s"
