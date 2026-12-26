"""DS-0058 STEP-036 WP-018 R3 终验（OFFLINE 补充断言：安全正则子集）。

A16 独立编写，针对 A01 DS-0057 R3 收口清单：A17 `?` 三例 + A18 两例 + R1/R2
旧恶性例全部注册即拒（并验证未注册值的执行守卫）；合法正例
`\\d+\\.\\d+`/`\\d{4}-\\d{2}-\\d{2}`/`\\w+@\\w+\\.\\w+`/`[a-z]+\\s+[a-z]+`/
`[a-z]+_[a-z]+` 可注册并正确匹配；子集外构造（分组/交替/点/取反类/内联标志/
懒惰量词/反向引用/环视等）一律 MODEL_SCHEMA_INVALID。R1/R2 回归由携带的 52 例
offline 测试 + 18 例 integration 测试覆盖。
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
)
from industrial_ai.platform.releases.config_schema import check_value_issues

_UNIT_DIR = Path(__file__).resolve().parent
if str(_UNIT_DIR) not in sys.path:
    sys.path.insert(0, str(_UNIT_DIR))

from _wp018_verify_support import VERIFY_NOW, make_tenant  # noqa: E402

pytestmark = pytest.mark.unit


def test_tc018_security_2_r3_a17_a18_and_r1_r2_regex_attacks_rejected_fast() -> None:
    """TC-018-SECURITY-2：R3-01 A17 三例 + A18 两例 + 旧 R1/R2 恶性例均注册拒绝。

    恶意 pattern 逐一在注册时 MODEL_SCHEMA_INVALID，单次 <1s、合计 <2s；
    同时未注册 ConfigFieldSpec 的直接 check_value_issues 也返回 issue（值校验
    守卫先于 re.fullmatch，不执行回溯）。
    """
    malicious = {
        "a17_optional_chain": "a?" * 30 + "b",
        "a17_group_optional_chain": "(a?)" * 30 + "b",
        "a17_noncapturing_optional": "(?:a?){30}a{30}b",
        "a18_class_alias_chain": r"[a]*[a-a]*[aa]*[a\x61]*b",
        "a18_alternation_chain": "(a|aa)" * 30 + "b",
        "r1_nested_quantifier": "(a+)+$",
        "r1_branch_quantifier": "(a|aa)+$",
        "r1_group_quantifier": "([a-z]+)*$",
        "r2_seq_star": "a*a*a*a*a*a*a*a*a*a*b",
        "r2_seq_plus": "a+a+a+a+a+a+a+a+a+a+b",
        "r2_dot_seq": ".*.*.*.*.*.*.*.*.*.x",
        "r2_brace_seq": "a{1,1000}a{1,1000}a{1,1000}a{1,1000}b",
        "r2_class_seq": "[a-z]*[a-z]*[a-z]*[a-z]*x",
        "r2_class_overlap": "[a-z]+[a-z0-9]+",
        "r2_digit_chain": r"\d+\d+\d+x",
        "r2_digit_digit": r"\d+\d+",
        "r2_same_atom": "a+a+a",
        "r2_fixed_brace": "a{2}a{2}",
        "r2_optional_single": "a?b",
    }
    total = 0.0
    for index, (label, pattern) in enumerate(malicious.items()):
        service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
        tenant = make_tenant()
        schema = ConfigSchema(
            schema_id=f"a16-r3-bad-{index}",
            version="1",
            fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        started = time.perf_counter()
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(tenant, schema)
        elapsed = time.perf_counter() - started
        total += elapsed
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID, label
        assert elapsed < 1.0, (label, elapsed)

        direct_started = time.perf_counter()
        issues = check_value_issues(
            "text",
            ConfigFieldSpec(type="string", pattern=pattern),
            "a" * 30 + "!",
        )
        direct_elapsed = time.perf_counter() - direct_started
        assert issues, label
        assert direct_elapsed < 1.0, (label, direct_elapsed)
    assert total < 2.0, total


def test_tc018_security_2_r3_safe_subset_positive_patterns_register_and_match() -> None:
    """TC-018-SECURITY-2：R3-02 五个必须正例及附例可注册并正确 fullmatch。

    每个 pattern：合法值经 validate_config_revision 通过；非法值
    MODEL_SCHEMA_INVALID。覆盖 \\d+\\.\\d+、\\d{4}-\\d{2}-\\d{2}、邮箱、空白/下划线
    分隔、可选空白、锚点 ^$、范围量词与字符类序列。
    """
    cases = (
        (r"\d+\.\d+", "12.34", "12.3.4"),
        (r"\d{4}-\d{2}-\d{2}", "2026-12-26", "2026-1-1"),
        (r"\w+@\w+\.\w+", "user@example.com", "user@example"),
        (r"[a-z]+\s+[a-z]+", "hello world", "hello 123"),
        (r"[a-z]+_[a-z]+", "foo_bar", "foo-bar"),
        (r"\d+-\d+", "42-7", "42--7"),
        (r"[A-Za-z]+ [A-Za-z]+", "Hello World", "Hello 123"),
        (r"^[a-z]+$", "abc", "ABC"),
        (r"\d{2,}-\d{2,}", "123-45", "1-45"),
        (r"[a-z][a-z0-9_-]*", "abc_1-x", "1abc"),
    )
    for index, (pattern, good, bad) in enumerate(cases):
        service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
        tenant = make_tenant()
        schema = ConfigSchema(
            schema_id=f"a16-r3-pos-{index}",
            version="1",
            fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        service.register_config_schema(tenant, schema)
        good_rev = service.save_config_revision(
            ConfigRevision(
                tenant_id=tenant,
                config_key=f"a16-r3-pos-{index}",
                revision=1,
                config={"text": good},
            )
        )
        assert (
            service.validate_config_revision(
                good_rev.revision_id, schema.schema_id, schema.version
            ).state.value
            == "validated"
        ), pattern
        bad_rev = service.save_config_revision(
            ConfigRevision(
                tenant_id=tenant,
                config_key=f"a16-r3-pos-{index}",
                revision=2,
                config={"text": bad},
            )
        )
        with pytest.raises(ReleaseError) as exc:
            service.validate_config_revision(
                bad_rev.revision_id, schema.schema_id, schema.version
            )
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID, (pattern, bad)


def test_tc018_security_2_r3_non_subset_constructs_rejected() -> None:
    """TC-018-SECURITY-2：R3 严格子集外构造一律 MODEL_SCHEMA_INVALID。

    分组/交替/未转义点/取反类/负向转义/内联标志/懒惰或可选量词/反向引用/
    环视/重复量词/中间锚点等结构都不在安全子集，注册阶段即拒绝。
    """
    rejected = (
        "(?i)abc",
        "(?x)a b",
        "(abc)",
        "(?:abc)",
        "a|b",
        ".",
        "[^a-z]+",
        r"\D+",
        "a??",
        "a+?",
        "a*?",
        "(?=a)",
        "(?!a)",
        r"\1",
        "a{2}{3}",
        "a**",
        "a^b",
        "a$b",
        r"\bword\b",
        "(?<name>a)",
    )
    for index, pattern in enumerate(rejected):
        service = ReleaseService(clock=FrozenClock(VERIFY_NOW))
        tenant = make_tenant()
        schema = ConfigSchema(
            schema_id=f"a16-r3-non-subset-{index}",
            version="1",
            fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(tenant, schema)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID, pattern
