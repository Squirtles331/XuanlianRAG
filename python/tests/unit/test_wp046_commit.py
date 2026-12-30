"""覆盖本次入模证据核验和候选写回期间发生的来源变更。

引用测试走真实 M17 规划与核验。提交测试只替换读端，事务使用独立内存连接。
"""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from industrial_ai.bootstrap.context import ContextAssembler
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.contracts.qa import answer_schema
from industrial_ai.knowledge.context.answers import EvidenceSet, check_answer
from industrial_ai.knowledge.context.contracts import (
    Citation,
    ContextInput,
    ContextProfile,
    ContextSlot,
    ModelWindow,
)
from industrial_ai.knowledge.context.planner import plan_context
from industrial_ai.platform.security.pg_access import PgAccess
from industrial_ai.runtime.agent_runtime.service import NoEvidence

pytestmark = pytest.mark.unit


def _source(text, kind="evidence", conflict=False):
    """将合成字面绑定本次生成的摘要和身份。

    记忆槽位不具有可引用证据的身份。
    """
    refs = ()
    if kind == "evidence":
        refs = (
            Citation(
                evidence_id=uuid4(),
                document_id=uuid4(),
                version_id=uuid4(),
                generation_id=uuid4(),
                chunk_set_id=uuid4(),
                chunk_id=uuid4(),
                content_hash=sha256(text.encode()).hexdigest(),
                rank=1,
                source_json="{}",
            ),
        )
    return ContextSlot(
        slot_id=uuid4(),
        source_version="1",
        kind=kind,
        priority="required",
        text=text,
        classification="D2_internal",
        citations=refs,
        warnings=("EVIDENCE_CONFLICT",) if conflict else (),
    )


def _input(*slots):
    """使用固定窗口和独立任务数据，避免访问远程模型。

    记忆更新时只改变来源，保留相同请求参数和模型。
    """
    return ContextInput(
        profile=ContextProfile(expected_output=300, safety_margin=50, require_evidence=False),
        window=ModelWindow(model="offline", context_window=32768, max_input=32000, max_output=1024),
        instructions="按证据回答",
        task_json="{}",
        output_schema_json="{}",
        classification="D2_internal",
        slots=slots,
    )


def _evidence(*slots):
    """从本轮的实际规划获取证据清单。

    禁止在测试中预填已经通过验证的引用结果。
    """
    data = _input(*slots)
    batch = plan_context(data).batches[0]
    return EvidenceSet.from_batch(batch, data.slots)


def _claim(slot, quote, answer, **offset):
    """组装仅携带模型允许字段的单条候选。

    显式偏移用于多处重复字面和越界场景。
    """
    return {
        "text": answer,
        "citations": [
            {"evidence_id": str(slot.citations[0].evidence_id), "quote": quote, **offset}
        ],
    }


@pytest.mark.parametrize("change", ["same", "revoke", "swap"])
def test_no_evidence_cannot_outlive_its_sources(monkeypatch, change):
    """在本地拒答产生后、结果登记前撤回源权限或替换同文任务。

    空命中不发起模型请求，仍必须携带本次 M09 提交事务的来源复核。
    """
    engine = create_engine("sqlite://")
    access = Mock(spec=PgAccess)
    ctx = ContextAssembler(engine, access, Mock(), Mock(), Mock(), Mock(), Mock(), Mock(), Mock())
    run = SimpleNamespace(
        project_id=uuid4(),
        run_id=uuid4(),
        release_id=uuid4(),
        deadline=datetime.now(UTC) + timedelta(minutes=1),
    )
    data = _input(_source("合成的会话文字", "session"))
    fixed = ((uuid4(), "1"),)
    reader = Mock(return_value=(data, fixed))
    monkeypatch.setattr(ContextAssembler, "_input", reader)
    spec = SimpleNamespace(output_schema=answer_schema())
    inp = Mock()
    with engine.begin() as conn:
        stamp = ctx._snapshot(conn, run, spec, inp)[2]
    plan = SimpleNamespace(status="CLARIFY", warnings=("EVIDENCE_REQUIRED",))
    monkeypatch.setattr(ContextAssembler, "_resolve", lambda *args: (plan, stamp, fixed[0], ()))
    refusal = ctx.assemble(run, spec, inp)
    assert isinstance(refusal, NoEvidence)
    assert refusal.task_ref == fixed[0]
    with engine.begin() as conn:
        if change == "same":
            refusal.guard_commit(conn)
            access.assert_live.assert_called_once_with(conn)
        else:
            if change == "revoke":
                reader.side_effect = DomainError(ErrorCode.ACL_DENIED, "撤销读取")
            else:
                reader.return_value = (data, ((uuid4(), "1"),))
            with pytest.raises(DomainError) as denied:
                refusal.guard_commit(conn)
            assert denied.value.code == (
                ErrorCode.ACL_DENIED if change == "revoke" else ErrorCode.VERSION_CONFLICT
            )
        assert reader.call_count == 2


@pytest.mark.parametrize("change", ["remove", "replace", "revoke", "swap", "no_tx", "same"])
def test_commit_checks_original_inputs(monkeypatch, change):
    """复核实际入模的记忆、会话和固定输入。

    相同内容不能代替原对象，读权被撤回也不能出具完成回执。
    """
    engine = create_engine("sqlite://")
    run = SimpleNamespace(project_id=uuid4(), deadline=datetime.now(UTC) + timedelta(minutes=1))
    access = Mock(spec=PgAccess)
    ctx = ContextAssembler(engine, access, Mock(), Mock(), Mock(), Mock(), Mock(), Mock(), Mock())
    memory, session = _source("虚构偏好", "memory"), _source("前轮问题", "session")
    data = _input(memory, session)
    batch = plan_context(data).batches[0]
    fixed = ((uuid4(), "1"),)
    reader = Mock(return_value=(data, fixed))
    monkeypatch.setattr(ContextAssembler, "_input", reader)
    spec, inp = Mock(), Mock()
    with engine.connect() as conn:
        stamp = ctx._snapshot(conn, run, spec, inp)[2]
        if change == "remove":
            reader.return_value = (_input(session), fixed)
        elif change == "replace":
            reader.return_value = (
                _input(memory, session.model_copy(update={"source_version": "2"})),
                fixed,
            )
        elif change == "swap":
            reader.return_value = (data, ((uuid4(), "1"),))
        elif change == "revoke":
            reader.side_effect = DomainError(ErrorCode.ACL_DENIED, "合成撤权")
        if change == "no_tx":
            with pytest.raises(DomainError, match="授权事务"):
                ctx._guard_commit(conn, run, batch, spec, inp, stamp)
            return
        with conn.begin():
            if change == "same":
                ctx._guard_commit(conn, run, batch, spec, inp, stamp)
                access.assert_live.assert_called_once_with(conn)
                return
            with pytest.raises(DomainError) as denied:
                ctx._guard_commit(conn, run, batch, spec, inp, stamp)
            assert denied.value.code == (
                ErrorCode.ACL_DENIED if change == "revoke" else ErrorCode.VERSION_CONFLICT
            )
            assert reader.call_count == 2
            access.audit.assert_not_called()


@pytest.mark.parametrize(
    ("quote", "claim", "offset"),
    [
        ("-12.5 MPa", "压力为-12.5 MPa", {}),
        ("12.5 MPa", "压力为12.5 MPa", {"start": 1, "end": 9}),
        ("-12.5", "压力为-12.5", {"start": 0, "end": 5}),
        ("-12.5 MPa", "压力为-12.5 kPa", {"start": 0, "end": 9}),
        ("-12.5 MPa", "压力为12.5 MPa", {"start": 0, "end": 9}),
        ("-12.5 MPa", "压力为-12.5 MPa", {"start": 0}),
        ("-12.5 MPa", "压力为-12.5 MPa", {"start": True, "end": 9}),
    ],
)
def test_reject_ambiguous_or_changed_quantity(quote, claim, offset):
    """重复引文必须唯一定位，不能减去负号、单位或替换断言数值。

    校验异常只携带固定诊断，不含原片段。
    """
    slot = _source("-12.5 MPa；-12.5 MPa")
    with pytest.raises(DomainError) as denied:
        check_answer(
            _evidence(slot), {"outcome": "ANSWER", "claims": [_claim(slot, quote, claim, **offset)]}
        )
    assert denied.value.code == ErrorCode.CITATION_INVALID
    assert "12.5" not in str(denied.value)


def test_only_selected_sources_can_be_quoted():
    """同一字面在不同版本下仍需绑定正确证据号。

    选择第二处时保留该处索引，拒答完全不保留引用。
    """
    a, b = _source("合格；合格"), _source("合格；合格")
    evidence = _evidence(a)
    claim = _claim(b, "合格", "检查合格", start=3, end=5)
    with pytest.raises(DomainError) as denied:
        check_answer(evidence, {"outcome": "ANSWER", "claims": [claim]})
    assert denied.value.code == ErrorCode.CITATION_INVALID
    claim = _claim(a, "合格", "检查合格", start=3, end=5)
    checked = check_answer(evidence, {"outcome": "ANSWER", "claims": [claim]})
    assert checked.quotes[0].start == 3 and checked.quotes[0].end == 5
    assert "SEMANTIC_SUPPORT_UNVERIFIED" in checked.warnings
    assert not check_answer(evidence, {"outcome": "NO_ANSWER", "claims": []}).quotes


def test_conflict_must_include_both_sources():
    """冲突版本必须同时出现，不能把单边结果显示为已确认。

    核实的是引用字面，业务判定仍留给人工。
    """
    a, b = _source("合格", conflict=True), _source("待查", conflict=True)
    evidence = _evidence(a, b)
    claims = [_claim(a, a.text, a.text), _claim(b, b.text, b.text)]
    for outcome, items in (("ANSWER", claims), ("CONFLICT", claims[:1]), ("NO_ANSWER", claims)):
        with pytest.raises(DomainError):
            check_answer(evidence, {"outcome": outcome, "claims": items})
    checked = check_answer(evidence, {"outcome": "CONFLICT", "claims": claims})
    assert len(checked.quotes) == 2 and "EVIDENCE_CONFLICT" in checked.warnings
