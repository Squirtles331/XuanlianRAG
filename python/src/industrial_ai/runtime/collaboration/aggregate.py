"""对 M09 已提交的结果投影做确定性汇总。

引用只经受信端口读取，不在此持有私有上下文或直接变更事实状态。
"""

from collections import defaultdict
from typing import Literal
from uuid import UUID

from pydantic import Field, ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.plans import Hash, PlanRevision
from industrial_ai.runtime.workflow_definition.contracts import Contract


class Finding(Contract):
    """按语义键和带单位口径的值摘要发现矛盾。

    事实确认状态来自 M22 权威查询，附带已复核证据。
    """

    semantic_key: Hash
    value_hash: Hash
    fact_id: UUID
    revision: int = Field(strict=True, ge=1)
    state: Literal["confirmed", "candidate", "withdrawn"]
    evidence: tuple[UUID, ...] = Field(min_length=1, max_length=32)


class Outcome(Contract):
    """已按委派、子运行和结果合同复核的成功投影。

    每次汇总前重新解析，不能信任客户端传入结果或自行确认事实。
    """

    item_id: UUID
    child_run: UUID
    schema_hash: Hash
    result_ref: UUID
    findings: tuple[Finding, ...] = Field(default=(), max_length=64)


class Summary(Contract):
    """按任务固定顺序返回结论与所有证据。

    critical 缺失或关键冲突应进入人工处置，不作为成功结果发布。
    """

    outcomes: tuple[Outcome, ...]
    conflicts: tuple[Hash, ...]
    missing: tuple[UUID, ...]
    requires_human: bool


def aggregate(rev: PlanRevision, results: tuple[Outcome, ...]) -> Summary:
    """汇总已复核投影，不以数量或长度决定事实。

    关键任务中的未确认状态、撤销及冲突都必须保留并上提。
    """
    expected = {i.item_id: i for i in rev.plan.items}
    if len(results) > len(expected):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "子运行结果超出计划")
    # 先验证持久化投影，再参与去重和计票，禁止缺失证据的复制对象进入汇总。
    try:
        results = tuple(Outcome.model_validate(result) for result in results)
    except ValidationError:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "子运行结果合同损坏") from None
    if len({r.child_run for r in results}) != len(results):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "子运行结果重复")
    outcomes: dict[UUID, Outcome] = {}
    critical: set[str] = set()
    values: dict[str, set[str]] = defaultdict(set)
    human = False
    for r in results:
        item = expected.get(r.item_id)
        if (
            item is None
            or item.item_id in outcomes
            or item.schema_hash != r.schema_hash
            or not r.child_run.int
            or not r.result_ref.int
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "子任务或结果合同错误")
        outcomes[item.item_id] = r
        for f in r.findings:
            if (
                not f.fact_id.int
                or not all(ref.int for ref in f.evidence)
                or len(set(f.evidence)) != len(f.evidence)
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "事实或证据引用不完整")
            values[f.semantic_key].add(f.value_hash)
            if item.critical:
                critical.add(f.semantic_key)
                human |= f.state != "confirmed"
    conflicts = {k for k, v in values.items() if len(v) > 1}
    missing = tuple(k for k in expected if k not in outcomes)
    return Summary(
        outcomes=tuple(outcomes[k] for k in expected if k in outcomes),
        conflicts=tuple(sorted(conflicts)),
        missing=missing,
        requires_human=human
        or bool(critical & conflicts)
        or any(expected[k].critical for k in missing),
    )
