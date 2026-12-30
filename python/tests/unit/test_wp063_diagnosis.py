"""仅供离线算法验证的问卷和合成证据。

无真实方法、审批或企业资料。
"""

from contextlib import nullcontext
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.industry.assets import diagnosis
from industrial_ai.industry.assets.cards import Method
from industrial_ai.industry.assets.diagnosis import Observations, Scope, _score


def example():
    """使用两项十进制分数验证精确阈值。

    不代表任何行业、企业或认证体系。
    """
    scope = Scope(
        enterprise_id=uuid4(),
        factory_id=uuid4(),
        industry="fixture",
        period_start=date(2025, 1, 1),
        period_end=date(2025, 1, 2),
        method_revision=uuid4(),
        snapshot_id=uuid4(),
        snapshot_digest="a" * 64,
        run_id=uuid4(),
        revision=1,
    )
    method = Method(
        kind="I07",
        asset_key="fixture",
        industries=("fixture",),
        scenarios=("diagnosis",),
        questions={
            k: dict(dimension="sample", text="测试", scores={"a": v}, min_evidence=2)
            for k, v in (("q1", "0.1"), ("q2", "0.2"))
        },
        grades={"boundary": "0.15", "above": "0.15000001"},
        aggregate="mean",
        approver=uuid4(),
    )
    observed = Observations(
        answers={
            k: dict(option="a", evidence=(uuid4(), uuid4()), conflict=False, current="合成现状")
            for k in ("q1", "q2")
        },
        issues=(),
    )
    return scope, method, observed


def test_exact() -> None:
    """分子和分母精确保留，边界等级不能上调。

    演示方法不能进入实际诊断。
    """
    scope, method, observed = example()
    result = _score(scope, method, observed)
    assert (result.numerator, result.denominator, result.grade) == ("0.3", 2, "boundary")
    assert result.fingerprint() == _score(scope, method, observed).fingerprint()
    with pytest.raises(DomainError):
        _score(scope, method.model_copy(update={"demonstration": True}), observed)


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"conflict": True}, "conflict"),
        ({"evidence": ()}, "insufficient"),
        ({"option": None}, "missing"),
    ],
)
def test_gap(change, reason) -> None:
    """单项冲突、缺证据和缺值分别保留。

    不以剩余题目计算总等级。
    """
    scope, method, observed = example()
    observed.answers["q2"] = observed.answers["q2"].model_copy(update=change)
    result = _score(scope, method, observed)
    assert result.numerator is result.denominator is result.grade is None
    assert result.results["q2"].reason == reason
    assert result.results["q1"].score == "0.1"


def test_duplicate() -> None:
    """重复证据不能满足计数阈值。

    切换行业不能复用原方法。
    """
    scope, method, observed = example()
    with pytest.raises(DomainError):
        _score(scope.model_copy(update={"industry": "other"}), method, observed)
    obs = observed.answers["q1"]
    observed.answers["q1"] = obs.model_copy(update={"evidence": obs.evidence[:1] * 2})
    with pytest.raises(DomainError):
        _score(scope, method, observed)


@pytest.mark.parametrize("change", ["withdraw", "conflict", "replace_evidence", "same"])
def test_confirmed_reads_current_evidence_after_signature(change, monkeypatch) -> None:
    """签核返回前证据失效或冲突，不能再把原候选交给规划。

    问卷结果数值不变但换用另一份证据也要阻断。
    """
    scope, method, inputs = example()
    monkeypatch.setattr(diagnosis, "load_card", lambda *_: method)
    catalog = SimpleNamespace(
        transaction=lambda *_: nullcontext(), access=SimpleNamespace(authorize=lambda *_: None)
    )
    snapshot = [inputs]
    signer = uuid4()

    def read(*_):
        """模拟当前已批准的观测。

        权限撤销后拒绝读取。
        """
        if not snapshot:
            raise DomainError(ErrorCode.ACL_DENIED, "无权读取")
        return snapshot[0]

    def sign(*_):
        """在签核返回时更新相同问卷的实际证据。

        只有未变更的原候选允许通过。
        """
        if change == "withdraw":
            snapshot.clear()
        elif change != "same":
            revised = inputs.model_copy(deep=True)
            updates = (
                {"conflict": True} if change == "conflict" else {"evidence": (uuid4(), uuid4())}
            )
            revised.answers["q1"] = revised.answers["q1"].model_copy(update=updates)
            snapshot[0] = revised
        return signer

    service = diagnosis.Diagnosis(catalog, None, read, sign)
    candidate = service.candidate(scope)
    if change == "same":
        assert service.confirmed(scope, candidate.fingerprint(), uuid4()) == (candidate, signer)
    else:
        with pytest.raises(DomainError) as exc:
            service.confirmed(scope, candidate.fingerprint(), uuid4())
        assert exc.value.code == (
            ErrorCode.ACL_DENIED if change == "withdraw" else ErrorCode.VERSION_CONFLICT
        )


@pytest.mark.parametrize("changed", ["revoked", "reassigned"])
def test_revalidation_cannot_outlive_signature(changed, monkeypatch):
    """签核后复算期间原决定被撤销或改变签署人，不能交付确认结果。

    快照及评分完全相同，排除候选摘要变化导致的误拒绝。
    """
    scope, method, inputs = example()
    monkeypatch.setattr(diagnosis, "load_card", lambda *_: method)
    catalog = SimpleNamespace(
        transaction=lambda *_: nullcontext(), access=SimpleNamespace(authorize=lambda *_: None)
    )
    signer = [uuid4()]
    reads = []

    def read(*args):
        """复算发生时更改原签核身份。

        保持观测内容完全一致。
        """
        reads.append(True)
        if len(reads) == 2:
            signer[0] = None if changed == "revoked" else uuid4()
        return inputs

    report = diagnosis.Diagnosis(catalog, None, read, lambda *_: signer[0])
    with pytest.raises(DomainError) as exc:
        report.confirmed(scope, _score(scope, method, inputs).fingerprint(), uuid4())
    assert exc.value.code == ErrorCode.APPROVAL_REQUIRED
