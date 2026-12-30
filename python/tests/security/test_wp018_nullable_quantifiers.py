"""WP-018 可空量词的注册拒绝与兼容回归。

目的：防止可空分隔隐藏重叠量词；约束：危险表达式只做拒绝断言。
边界：匹配入口使用失败哨兵，不运行恶意回溯；安全正例仅匹配短字符串。
"""

from datetime import UTC, datetime
from unittest.mock import patch
from uuid import UUID

import pytest

from industrial_ai.contracts.clock import FrozenClock
from industrial_ai.contracts.errors import ErrorCode
from industrial_ai.platform.releases import (
    ConfigFieldSpec,
    ConfigSchema,
    ReleaseError,
    ReleaseService,
)
from industrial_ai.platform.releases.config_schema import check_value_issues

pytestmark = pytest.mark.security

TENANT = UUID("00000000-0000-0000-0000-000000000313")
NOW = datetime(2026, 12, 26, tzinfo=UTC)
REJECTED = (
    "a*" + "x{0}a*" * 9 + "b",
    "a*" + "x{0,1}a*" * 9 + "b",
    "x{0}",
    "x{0,0}",
    "x{0,1}",
    "x{00}",
    "x{00,00}",
    "x{00,01}",
    "x{,0}",
    "x{,1}",
    "x?",
    "a*x*a*b",
    "a*x{0,2}a*b",
    "a*x{0,31}a*b",
    "a*x{0,}a*b",
    "a*x{00,0031}a*b",
    "a*x*y{0,31}z{0,}a*b",
    "a+x*a+b",
    "a{2}x{0,31}a{2}b",
    r"[a-c]*x*[b-d]*!",
    r"\d*x*[0-9]*!",
    r"a*\x78*[a-a]*b",
    r"a*[x-x]*[\x61]*b",
    "a*" + "x*a*" * 9 + "b",
    "a*" + "x{0,31}a*" * 9 + "b",
    "a*a*",
    "a+a a+",
    "a{1001}",
    "a" * 257,
)


@pytest.mark.parametrize("pattern", REJECTED)
def test_nullable_patterns_rejected_at_registration(pattern: str) -> None:
    """注册必须返回既有错误码，不能让危险模式进入匹配。

    约束：每个模式独立注册；边界：失败哨兵阻止任何 re.fullmatch 调用。
    """
    service = ReleaseService(clock=FrozenClock(NOW))
    schema = ConfigSchema(
        schema_id="kb-0313-rejected",
        version="1",
        fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
    )
    with patch(
        "industrial_ai.platform.releases.config_schema.re.fullmatch",
        side_effect=AssertionError("危险模式不得进入匹配"),
    ) as matcher:
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(TENANT, schema)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID
        assert exc.value.retryable is False
        matcher.assert_not_called()


@pytest.mark.parametrize("pattern", REJECTED)
def test_nullable_patterns_direct_check_never_matches(pattern: str) -> None:
    """直接值检查也必须先拒绝，避免绕过注册触发回溯。

    约束：使用长度内的短值并断言拒绝原因；边界：匹配哨兵绝不执行正则。
    """
    spec = ConfigFieldSpec(type="string", pattern=pattern)
    with patch(
        "industrial_ai.platform.releases.config_schema.re.fullmatch",
        side_effect=AssertionError("危险模式不得进入匹配"),
    ) as matcher:
        issues = check_value_issues("text", spec, "a!")
        assert len(issues) == 1
        assert issues[0].field == "text"
        assert issues[0].kind == "value"
        assert issues[0].message == "pattern 不在安全正则子集内，拒绝执行"
        matcher.assert_not_called()


@pytest.mark.parametrize(
    ("pattern", "good", "bad"),
    (
        ("a*", "", "b"),
        (r"[a-z][a-z0-9_-]*", "a1_b", "1a"),
        (r"[A-Za-z][A-Za-z0-9 _-]{0,31}", "A", "1A"),
        ("x{0,31}", "", "y"),
        ("a*x*", "aaxx", "xa"),
        ("a*x{0,31}b*", "aabb", "ba"),
        ("a*x+a*", "aaxaa", "aa"),
        ("a*x{1,31}a*", "aaxaa", "aa"),
        ("a*x*ya*", "aayaa", "aaaa"),
        ("a*x*y{1}a*", "aayaa", "aaaa"),
        (r"\d+\.\d+", "12.34", "12x34"),
        (r"[a-z]+\s+[a-z]+", "hello world", "helloworld"),
        (r"[a-z]+_[a-z]+", "hello_world", "helloworld"),
        (r"x\{0\}", "x{0}", "x"),
        (r"x[{0,1}]+", "x{0,1}", "x"),
    ),
)
def test_nullable_change_preserves_safe_patterns(pattern: str, good: str, bad: str) -> None:
    """必要正例仍可注册，区分真正量词与转义字面量。

    约束：保留单尾量词、确定分隔及互斥字符集；边界：仅运行短安全输入。
    """
    spec = ConfigFieldSpec(type="string", pattern=pattern)
    service = ReleaseService(clock=FrozenClock(NOW))
    service.register_config_schema(
        TENANT,
        ConfigSchema(schema_id="kb-0313-safe", version="1", fields={"text": spec}),
    )
    assert check_value_issues("text", spec, good) == []
    assert check_value_issues("text", spec, bad)
