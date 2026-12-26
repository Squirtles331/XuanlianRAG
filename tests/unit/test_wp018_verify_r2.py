"""DS-0053 STEP-036 WP-018 R2 独立复验（OFFLINE 补充断言）。

A16 独立编写，针对 A01 DS-0052 R2 清单：R2-01 正向可覆盖白名单（同义/拆分名
拒、合法字段可注册且不可覆盖、正常合法 override 仍通过）；R2-02 顺序重复量词
ReDoS 注册即拒并计时；R2-03 超深嵌套 TypedError（override + config）；
R2-04 R1 已闭环项不回退由携带的 66 例回归测试覆盖。
"""
import sys
import time
from pathlib import Path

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

_UNIT_DIR = Path(__file__).resolve().parent
if str(_UNIT_DIR) not in sys.path:
    sys.path.insert(0, str(_UNIT_DIR))

from _wp018_verify_support import (  # noqa: E402
    VERIFY_NOW,
    make_tenant,
)

pytestmark = pytest.mark.unit


def test_tc018_security_2_r2_legit_fields_register_but_cannot_be_overridden() -> None:
    """TC-018-SECURITY-2：R2-01 合法普通字段可注册为不可覆盖配置，白名单/覆盖一律拒。

    `system_prompt`/`max_tokens`/`log_level`/`author`/`generate`/`tokenizer`/
    `driver`/`server`/`whatever`/`feature_gate`/`index_generation`/`prompt_template`
    作为 schema 字段注册成功并参与配置校验（误杀消除）；它们不能进入
    overridable_fields 或局部覆盖（ACL_DENIED）。
    """
    legits = (
        "system_prompt",
        "max_tokens",
        "log_level",
        "author",
        "generate",
        "tokenizer",
        "driver",
        "server",
        "whatever",
        "feature_gate",
        "index_generation",
        "prompt_template",
    )
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    schema = ConfigSchema(
        schema_id="a16-r2-legit",
        version="1",
        fields={name: ConfigFieldSpec(type="string") for name in legits},
    )
    service.register_config_schema(tenant, schema)
    revision = service.save_config_revision(
        ConfigRevision(
            tenant_id=tenant,
            config_key="a16-r2-legit",
            revision=1,
            config={name: "configured-value" for name in legits},
        )
    )
    validated = service.validate_config_revision(
        revision.revision_id, schema.schema_id, schema.version
    )
    assert validated.state == ReleaseState.VALIDATED

    for index, name in enumerate(legits):
        bad = ConfigSchema(
            schema_id="a16-r2-legit-whitelist",
            version=str(index + 1),
            fields={name: ConfigFieldSpec(type="string")},
            overridable_fields=(name,),
        )
        with pytest.raises(ReleaseError) as exc_reg:
            service.register_config_schema(tenant, bad)
        assert exc_reg.value.code == ErrorCode.ACL_DENIED, name
        with pytest.raises(ReleaseError) as exc_override:
            service.validate_local_overrides(
                tenant, schema.schema_id, schema.version, {name: "override"}
            )
        assert exc_override.value.code == ErrorCode.ACL_DENIED, name


def test_tc018_security_2_r2_positive_catalog_allows_normal_overrides_only() -> None:
    """TC-018-SECURITY-2：R2-01 正向目录内字段正常 override 通过，目录外白名单被拒。

    安全目录字段 display_name/max_steps/mode/temperature/top_k/safe_setting
    可注册白名单并 override、apply 合并且不改基线；目录外 wibble 作为白名单
    注册被 ACL_DENIED，即使声明为字段也不能局部覆盖。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    schema = ConfigSchema(
        schema_id="a16-r2-catalog",
        version="1",
        fields={
            "display_name": ConfigFieldSpec(type="string"),
            "max_steps": ConfigFieldSpec(type="integer", minimum=1, maximum=12),
            "mode": ConfigFieldSpec(type="string", enum=("strict", "balanced")),
            "temperature": ConfigFieldSpec(type="number", minimum=0.0, maximum=2.0),
            "top_k": ConfigFieldSpec(type="integer", minimum=1, maximum=50),
            "safe_setting": ConfigFieldSpec(type="string"),
        },
        overridable_fields=(
            "display_name",
            "max_steps",
            "mode",
            "temperature",
            "top_k",
            "safe_setting",
        ),
    )
    service.register_config_schema(tenant, schema)
    overrides = {
        "display_name": "Local Agent",
        "max_steps": 5,
        "mode": "balanced",
        "temperature": 0.4,
        "top_k": 8,
        "safe_setting": "local",
    }
    assert (
        service.validate_local_overrides(
            tenant, schema.schema_id, schema.version, overrides
        )
        == overrides
    )
    base = {
        "display_name": "Base Agent",
        "max_steps": 2,
        "mode": "strict",
        "temperature": 0.2,
        "top_k": 3,
        "safe_setting": "base",
    }
    merged = service.apply_local_overrides(
        tenant,
        schema.schema_id,
        schema.version,
        base,
        {"temperature": 0.4, "max_steps": 5},
    )
    assert merged == {**base, "temperature": 0.4, "max_steps": 5}
    assert base["temperature"] == 0.2
    assert base["max_steps"] == 2

    outside = ConfigSchema(
        schema_id="a16-r2-outside",
        version="1",
        fields={"wibble": ConfigFieldSpec(type="string")},
        overridable_fields=("wibble",),
    )
    with pytest.raises(ReleaseError) as exc_outside:
        service.register_config_schema(tenant, outside)
    assert exc_outside.value.code == ErrorCode.ACL_DENIED

    declared_only = ConfigSchema(
        schema_id="a16-r2-outside-declared",
        version="1",
        fields={"wibble": ConfigFieldSpec(type="string")},
    )
    service.register_config_schema(tenant, declared_only)
    with pytest.raises(ReleaseError) as exc_declared:
        service.validate_local_overrides(
            tenant, declared_only.schema_id, declared_only.version, {"wibble": "x"}
        )
    assert exc_declared.value.code == ErrorCode.ACL_DENIED


def test_tc018_security_2_r2_sequential_quantifier_redos_rejected_fast() -> None:
    """TC-018-SECURITY-2：R2-02 顺序重复量词 ReDoS 注册即拒且耗时有界。

    对 7 个已知灾难性回溯 pattern 逐一计时注册：均 MODEL_SCHEMA_INVALID，
    单次 < 1s、合计 < 2s（不在注册阶段回溯）；同时 4 个合法简单 pattern 仍可注册。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    patterns = (
        "a*a*a*a*a*a*a*a*a*a*b",
        "a+a+a+a+a+a+a+a+a+a+b",
        ".*.*.*.*.*.*.*.*.*.x",
        "a{1,1000}a{1,1000}a{1,1000}a{1,1000}b",
        "b*b*b*b*b*b*b*b*b*b*c",
        "\\d+\\d+\\d+x",
        "(?:ab)*(?:ab)*c",
    )
    total = 0.0
    for index, pattern in enumerate(patterns):
        schema = ConfigSchema(
            schema_id=f"a16-r2-redos-{index}",
            version="1",
            fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        started = time.perf_counter()
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(tenant, schema)
        elapsed = time.perf_counter() - started
        total += elapsed
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID, pattern
        assert elapsed < 1.0, (pattern, elapsed)
    assert total < 2.0, total

    safe_patterns = (
        "[a-z][a-z0-9_-]*",
        "[A-Za-z][A-Za-z0-9 _-]{0,31}",
        "[a-z]{1,8}",
        "[a-z]+",
    )
    for index, pattern in enumerate(safe_patterns):
        safe = ConfigSchema(
            schema_id=f"a16-r2-redos-safe-{index}",
            version="1",
            fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        service.register_config_schema(tenant, safe)


def test_tc018_security_2_r2_deep_nested_config_is_typed_error() -> None:
    """TC-018-SECURITY-2：R2-03 超深嵌套 base config 以 TypedError 拒绝（非 RecursionError）。

    1200 层嵌套 config 经 ConfigRevision 校验 → ReleaseError
    MODEL_SCHEMA_INVALID、retryable=False、correlation_id 透传，revision 仍 DRAFT。
    """
    tenant = make_tenant()
    service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
    schema = ConfigSchema(
        schema_id="a16-r2-deep-config",
        version="1",
        fields={},
        allow_extra_fields=True,
    )
    service.register_config_schema(tenant, schema)
    payload: dict = {"leaf": "x"}
    for _ in range(1200):
        payload = {"settings": payload}
    revision = service.save_config_revision(
        ConfigRevision(
            tenant_id=tenant,
            config_key="a16-r2-deep-config",
            revision=1,
            config=payload,
        )
    )
    with pytest.raises(ReleaseError) as exc:
        service.validate_config_revision(
            revision.revision_id,
            schema.schema_id,
            schema.version,
            correlation_id="a16-r2-deep-config",
        )
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
    assert exc.value.retryable is False
    assert exc.value.correlation_id == "a16-r2-deep-config"
    assert service.get_config_revision(revision.revision_id).state == ReleaseState.DRAFT
