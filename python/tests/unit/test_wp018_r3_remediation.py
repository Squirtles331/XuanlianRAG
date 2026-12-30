"""WP-018 R3 整改离线单测：安全正则子集取代启发式 ReDoS 黑名单。

对应 DS-0057 R3：
- DEFECT-05：A17 `a?`×30+`b`、`(a?)(a?)…b`、`(?:a?){30}a{30}b` 与 A18
  `[a]*[a-a]*[aa]*[a\x61]*b`、`(a|aa)`×30+`b` 等新写法全部注册即拒；
- DEFECT-06：`\\d+\\.\\d+`、`\\d{4}-\\d{2}-\\d{2}`、`\\w+@\\w+\\.\\w+`、
  `[a-z]+\\s+[a-z]+`、`[a-z]+_[a-z]+` 等常见合法 pattern 全部可注册并正确匹配；
- 规则：仅单字符原子（ASCII 字面量、\\d/\\w/\\s、正字符类）+ 量词
  `* + {m} {m,n} {m,}`；禁止分组/交替/环视/内联标志/? 量词等；相邻量词
  原子字符集必须不相交，量词间固定原子须与两侧量词字符集不相交。
"""

import time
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
    _parse_safe_pattern,
    _pattern_has_dangerous_quantifier,
    check_value_issues,
)

pytestmark = pytest.mark.unit

TENANT = uuid4()
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _svc() -> ReleaseService:
    """返回注入 FrozenClock(NOW) 的离线 ReleaseService。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    return ReleaseService(clock=FrozenClock(NOW))


def test_r3_safe_subset_accepts_required_positive_patterns_and_matches() -> None:
    """R3 正例：5 个必含合法 pattern（及锚点/下界量词变体）可注册且语义正确。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    cases = (
        (r"\d+\.\d+", "12.34", ("12", "12.", "1.2.3")),
        (r"\d{4}-\d{2}-\d{2}", "2026-12-26", ("2026-12-6", "20261226")),
        (r"\w+@\w+\.\w+", "user@example.com", ("user@example", "@example.com")),
        (r"[a-z]+\s+[a-z]+", "hello world", ("hello", "hello-world")),
        (r"[a-z]+_[a-z]+", "foo_bar", ("foo-bar", "foo")),
        (r"\d+-\d+", "12-34", ("1234", "12-")),
        (r"[A-Za-z]+ [A-Za-z]+", "Hello World", ("Hello", "Hello-World")),
        (r"^[a-z]+$", "abc", ("Abc", "a1")),
        (r"\d{2,}-\d{2,}", "12-345", ("1-2", "12-3")),
        (r"[a-z][a-z0-9_-]*", "ab-9_x", ("A9", "9ab")),
    )
    for index, (pattern, good, bad_values) in enumerate(cases):
        assert not _pattern_has_dangerous_quantifier(pattern), pattern
        assert _parse_safe_pattern(pattern) is not None, pattern
        service = _svc()
        service.register_config_schema(
            TENANT,
            ConfigSchema(
                schema_id=f"r3-safe-{index}",
                version="1",
                fields={"name": ConfigFieldSpec(type="string", pattern=pattern)},
            ),
        )
        spec = ConfigFieldSpec(type="string", pattern=pattern)
        assert check_value_issues("name", spec, good) == [], pattern
        for bad in bad_values:
            assert check_value_issues("name", spec, bad), (pattern, bad)


def test_r3_unsafe_patterns_rejected_at_registration_and_value_check_fast() -> None:
    """R3 反例：A17 3 例 + A18 2 例 + R1/R2 全部旧样例注册即拒、不回溯。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    patterns = (
        # A17 DEFECT-05 ? 量词系列（含分组/非捕获组）
        "a?" * 30 + "b",
        "(a?)" * 30 + "b",
        "(?:a?){30}a{30}b",
        "a??b",
        # A18 R2-L-01 同义字符类 / 未量词歧义交替组
        "[a]*[a-a]*[aa]*[a\\x61]*b",
        "(a|aa)" * 30 + "b",
        # R1/R2 已知样例与经典嵌套/分支
        "a*" * 10 + "b",
        "a+" * 10 + "b",
        ".*" * 10 + "x",
        "[a-z]*" * 4 + "x",
        "a{1,1000}" * 4 + "b",
        "(a+)+$",
        "([a-z]+)*$",
        "(a|aa)+$",
        "a{5000}",
        "(?:ab)*(?:ab)*c",
        "\\d+\\d+\\d+x",
        "\\d+\\d+",
        "a+a+a",
        "a{2}a{2}",
        # 其它子集外写法：内联标志/取反类/负向转义/量词重叠字符类
        "(?i)[a-z]+ [a-z]+",
        "[^a-z]+",
        "\\D+",
        "[a-z]+[0-9a-z]+",
        "(?:a|b)+",
        "a+?",
    )
    started = time.perf_counter()
    for index, pattern in enumerate(patterns):
        assert _parse_safe_pattern(pattern) is None, pattern
        assert _pattern_has_dangerous_quantifier(pattern) is True, pattern
        service = _svc()
        schema = ConfigSchema(
            schema_id=f"r3-unsafe-{index}",
            version="1",
            fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(TENANT, schema)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID, pattern
        assert exc.value.retryable is False
        # 直接调用值校验（绕过 schema 注册）也必须先识别子集外，不执行 re。
        spec = ConfigFieldSpec(type="string", pattern=pattern, max_length=4096)
        issues = check_value_issues("text", spec, "a" * 30 + "!")
        assert issues, pattern
        assert issues[0].kind == "value"
    elapsed = time.perf_counter() - started
    assert elapsed < 2.0, f"危险 pattern 拒绝/值校验耗时异常: {elapsed:.3f}s"


def test_r3_safe_subset_structure_rules_are_explicit() -> None:
    """R3 规则边界：锚点仅首尾；分组/交替/标志/dot/反向引用等明确拒绝。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    for pattern in (
        "^[a-z]+$",
        "^abc$",
        r"\d+\s+\d+",
        r"\d+\.\d+",
        r"[a-z]+\s+[a-z]+",
    ):
        assert _parse_safe_pattern(pattern) is not None, pattern
    for pattern in (
        "(ab)",
        "a|b",
        ".",
        r"\1",
        "a^b",
        "a$b",
        "(?i)abc",
        "(?=abc)",
        "[a-z",
        "[^a-z]",
        r"\D+",
        "a{2,1}",
        "a{",
        "a{}",
        "a{1001}",
        "a{1,1001}",
        "a*?",
        "a+?",
        "a??",
        # 相邻量词原子字符集重叠（即使文本不同）
        r"\d+[0-9]+",
        r"[a-z]+[a-z0-9]+",
        r"[a-c]+\s+[a-b]+",  # 合法：字母与空白不交；见下方正例
    ):
        if pattern == r"[a-c]+\s+[a-b]+":
            continue
        assert _parse_safe_pattern(pattern) is None, pattern
    # 固定分隔符与两侧量词字符集重叠也必须拒（a+a a+ 风格歧义）。
    for pattern in (r"a+a+a", r"a+a a+", r"[a-z]+a[a-z]+"):
        assert _parse_safe_pattern(pattern) is None, pattern
    assert _parse_safe_pattern(r"[a-c]+\s+[a-b]+") is not None
    assert _parse_safe_pattern(r"[a-z]+\s[a-z]+") is not None
