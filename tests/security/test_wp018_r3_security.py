"""WP-018 R3 安全回归：安全正则子集闭合 ReDoS，合法 pattern 不误杀。

覆盖 A17 DEFECT-05（`?` 量词/组写法）、DEFECT-06（安全 pattern 误杀）、
A18 R2-L-01（同义字符类、未量词歧义交替组）：危险 pattern 注册即
MODEL_SCHEMA_INVALID 且直接值校验不执行回溯；安全正例可注册并正确匹配。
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
from industrial_ai.platform.releases.config_schema import check_value_issues

pytestmark = pytest.mark.security

TENANT = uuid4()
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)

DANGEROUS = (
    "a?" * 30 + "b",
    "(a?)" * 30 + "b",
    "(?:a?){30}a{30}b",
    "[a]*[a-a]*[aa]*[a\\x61]*b",
    "(a|aa)" * 30 + "b",
    "a*" * 10 + "b",
    "a+" * 10 + "b",
    ".*" * 10 + "x",
    "[a-z]*" * 4 + "x",
    "a{1,1000}" * 4 + "b",
    "(a+)+$",
    "(a|aa)+$",
    "a{5000}",
)
SAFE = (
    r"\d+\.\d+",
    r"\d{4}-\d{2}-\d{2}",
    r"\w+@\w+\.\w+",
    r"[a-z]+\s+[a-z]+",
    r"[a-z]+_[a-z]+",
)


def test_r3_dangerous_patterns_typed_rejected_fast_and_never_execute() -> None:
    """R3 反例（安全轨）：A17/A18/R1/R2 危险写法全部拒，直接值校验也不回溯。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    started = time.perf_counter()
    for index, pattern in enumerate(DANGEROUS):
        service = ReleaseService(clock=FrozenClock(NOW))
        schema = ConfigSchema(
            schema_id=f"r3-sec-unsafe-{index}",
            version="1",
            fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
        )
        with pytest.raises(ReleaseError) as exc:
            service.register_config_schema(TENANT, schema)
        assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID, pattern
        assert exc.value.retryable is False
        spec = ConfigFieldSpec(type="string", pattern=pattern, max_length=4096)
        issues = check_value_issues("text", spec, "a" * 30 + "!")
        assert issues, pattern
    elapsed = time.perf_counter() - started
    assert elapsed < 2.0, f"ReDoS 拒绝耗时异常: {elapsed:.3f}s"


def test_r3_safe_patterns_positive_security_regression() -> None:
    """R3 正例（安全轨）：5 个必含合法 pattern 全部可注册并匹配典型值。

    逐项断言独立执行；异常以 ReleaseError 冻结语义返回。
    """
    samples = (
        (r"\d+\.\d+", "12.34"),
        (r"\d{4}-\d{2}-\d{2}", "2026-12-26"),
        (r"\w+@\w+\.\w+", "user@example.com"),
        (r"[a-z]+\s+[a-z]+", "hello world"),
        (r"[a-z]+_[a-z]+", "foo_bar"),
    )
    for index, (pattern, value) in enumerate(samples):
        assert pattern in SAFE
        service = ReleaseService(clock=FrozenClock(NOW))
        service.register_config_schema(
            TENANT,
            ConfigSchema(
                schema_id=f"r3-sec-safe-{index}",
                version="1",
                fields={"text": ConfigFieldSpec(type="string", pattern=pattern)},
            ),
        )
        spec = ConfigFieldSpec(type="string", pattern=pattern)
        assert check_value_issues("text", spec, value) == [], pattern
        assert check_value_issues("text", spec, "not matching !!!"), pattern
