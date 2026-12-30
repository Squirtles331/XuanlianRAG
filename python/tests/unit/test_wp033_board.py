"""冲突保留与结果确定性离线验证。

仅使用合成引用测试，不接触事实原文。
"""

from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import Connection
from tests.unit.test_wp031_plans import fixture

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.aggregate import Finding, Outcome, aggregate
from industrial_ai.runtime.collaboration.board import Blackboard, BlackboardEntry
from industrial_ai.runtime.collaboration.delegation import Assignment
from industrial_ai.runtime.collaboration.plans import compile_plan
from industrial_ai.runtime.collaboration.store import Plans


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


@pytest.mark.parametrize(
    "field", ["child_run", "result_ref", "fact_id", "evidence", "duplicate", "empty"]
)
def test_reject_untraceable_outcomes(field):
    """汇总前拒绝缺失的结果或事实证据绑定。

    同一证据重复填入不能增加独立来源数量。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    result = outcomes(plan)[0]
    nil = UUID(int=0)
    if field in ("child_run", "result_ref"):
        result = result.model_copy(update={field: nil})
    else:
        fact = result.findings[0]
        changes = {
            "fact_id": {"fact_id": nil},
            "evidence": {"evidence": (nil,)},
            "duplicate": {"evidence": fact.evidence * 2},
            "empty": {"evidence": ()},
        }
        result = result.model_copy(update={"findings": (fact.model_copy(update=changes[field]),)})
    with pytest.raises(DomainError) as error:
        aggregate(rev, (result,))
    assert error.value.code == ErrorCode.VERSION_CONFLICT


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


@pytest.mark.parametrize("changed", ["expiry", "private", "evidence", "revoked_prior"])
def test_blackboard_write_rechecks_expiry_and_existing_grant(changed):
    """黑板在写入前复核共享权限和过期时间，不能通过同一作者绕开。

    不合法的复制对象在授权回调前拒绝，以免将私有种类交给内容读取器。
    """
    now, auth, plan, compiler = fixture()
    rev = compile_plan(plan, auth, now, compiler)
    first, second = plan.items[:2]
    binding = Assignment(
        item=first,
        child_run=uuid4(),
        authorized_scope=auth.scope,
        budget_ref=uuid4(),
        effect="a" * 64,
    )
    initial = BlackboardEntry(
        command=uuid4(),
        key="analysis",
        writer=first.item_id,
        readers={second.item_id},
        kind="summary",
        content_ref=uuid4(),
        evidence_refs=(uuid4(),),
        expiry=auth.deadline,
        version=1,
    )
    new = initial.model_copy(update={"command": uuid4(), "content_ref": uuid4(), "version": 2})
    conn = Mock(spec=Connection)
    clock = Mock()
    clock.scalar_one.return_value = now

    def execute(sql, params=None):
        """提供合成的已授权委派和一个无冲突的当前版本。

        未预期的写入必须直接导致测试失败。
        """
        query = str(sql)
        if "clock_timestamp" in query:
            return clock
        if "FROM assignment" in query:
            return [SimpleNamespace(body=binding.model_dump(mode="json"))]
        result = Mock()
        result.one_or_none.return_value = None
        result.one.return_value = (1, 1)
        result.scalar_one.return_value = initial.model_dump(mode="json")
        return result

    conn.execute.side_effect = execute
    plans = Mock(spec=Plans)
    plans.head.return_value = {}

    def authorize(c, a, r, entry, actor, write):
        """在内容复核时触发到期，或仅撤销上版访问授权。

        两个版本作者相同，不能仅按作者标识继承授权。
        """
        if changed == "expiry":
            clock.scalar_one.return_value = auth.deadline
        return changed != "revoked_prior" or entry.command != initial.command

    verify = Mock(side_effect=authorize)
    service = Blackboard(plans, verify)
    if changed in ("private", "evidence"):
        malformed = {"kind": "private_memory"} if changed == "private" else {"evidence_refs": ()}
        with pytest.raises(ValidationError):
            service.write(conn, auth, rev, new.model_copy(update=malformed))
        verify.assert_not_called()
    else:
        with pytest.raises(DomainError) as exc:
            service.write(conn, auth, rev, new)
        assert exc.value.code == ErrorCode.DELEGATION_DENIED
    assert not any("INSERT INTO" in str(call.args[0]) for call in conn.execute.call_args_list)
