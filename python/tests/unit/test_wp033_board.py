"""冲突保留与结果确定性离线验证。

仅使用合成引用测试，不接触事实原文。
"""

from uuid import uuid4

import pytest
from pydantic import ValidationError
from tests.unit.test_wp031_plans import fixture

from industrial_ai.contracts.errors import DomainError
from industrial_ai.runtime.collaboration.aggregate import Finding, Outcome, aggregate
from industrial_ai.runtime.collaboration.board import BlackboardEntry
from industrial_ai.runtime.collaboration.plans import compile_plan


def outcomes(plan):
    """构造相同口径与证据不同的冲突值。

    第三个结果与前一个一致，不能靠多数票解决冲突。
    """
    return tuple(
        Outcome(
            item_id=item.item_id,
            child_run=uuid4(),
            schema_hash=item.schema_hash,
            result_ref=uuid4(),
            findings=(
                Finding(
                    semantic_key="a" * 64,
                    value_hash=("b" if i else "c") * 64,
                    fact_id=uuid4(),
                    revision=1,
                    state="confirmed",
                    evidence=(uuid4(),),
                ),
            ),
        )
        for i, item in enumerate(plan.items)
    )


def test_keep_all_conflicting_evidence():
    """重排不改变汇总结果，关键缺失和冲突上提。

    同一运行的重复提交不能增加权重。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    results = outcomes(plan)
    summary = aggregate(rev, results[::-1])
    assert (
        summary.outcomes == results and summary.requires_human and summary.conflicts == ("a" * 64,)
    )
    assert aggregate(rev, results[:2]).missing == (plan.items[-1].item_id,)
    with pytest.raises(DomainError):
        aggregate(rev, (results[0], results[0]))


def test_reject_private_prompt():
    """引用也要显式确定共享类型。

    私有提示词不属于黑板允许的业务类型。
    """
    with pytest.raises(ValidationError):
        BlackboardEntry(
            command=uuid4(),
            key="q",
            writer=uuid4(),
            readers={uuid4()},
            kind="prompt",
            content_ref=uuid4(),
            evidence_refs=(uuid4(),),
            expiry=fixture()[1].deadline,
            version=1,
        )
