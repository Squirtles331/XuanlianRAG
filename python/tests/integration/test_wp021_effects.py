"""WP-021 运行副作用的 PostgreSQL 事务与恢复测试。

仅使用随机租户、虚构的动作摘要和 UUID 引用。每个测试都回滚其外层事务，
不发起外部调用，不改动其他任务或租户。
"""

import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.effects import (
    commit_effect,
    has_intent,
    mark_unknown,
    record_intent,
)
from industrial_ai.runtime.task_engine.leases import Effect, Output, effect_key

pytestmark = pytest.mark.integration


@pytest.fixture()
def receipt_case():
    """在真实外键和索引约束下创建独立步骤。

    夹具在一个事务内插入任务、运行与步骤，对新行持有写锁，模拟调度者已经
    通过授权和租约检查的内部调用环境。
    """
    dsn = os.getenv("INDUSTRIAL_TEST_PG_URL")
    if not dsn:
        pytest.skip("缺少显式测试数据库")
    engine = create_engine(dsn)
    tenant, root, step = uuid4(), uuid4(), uuid4()
    ids = {"tenant": tenant, "root": root, "step": step, "task": uuid4(), "owner": uuid4()}
    try:
        with engine.connect() as conn:
            transaction = conn.begin()
            conn.execute(
                text(
                    "INSERT INTO task(id,tenant_id,idempotency_key,payload_hash,owner,"
                    "request_type,status) VALUES (:task,:tenant,'fixture',:hash,:owner,"
                    "'agent','open')"
                ),
                {**ids, "hash": "a" * 64},
            )
            conn.execute(
                text(
                    "INSERT INTO task_run(id,tenant_id,task_id,root_run_id,run_kind,status) "
                    "VALUES (:root,:tenant,:task,:root,'agent','running')"
                ),
                ids,
            )
            conn.execute(
                text(
                    "INSERT INTO step_run(id,tenant_id,run_id,logical_node_id,occurrence,"
                    "step_status,effect_policy) VALUES (:step,:tenant,:root,'fixture',1,"
                    "'running','receipt')"
                ),
                ids,
            )
            yield (
                conn,
                tenant,
                root,
                step,
                Effect(slot="notify", args_digest="b" * 64, intent_ref=uuid4()),
                Output(ref=uuid4(), digest="c" * 64),
            )
            assert transaction.is_active
            transaction.rollback()
    finally:
        engine.dispose()


def _read(conn, tenant, step):
    """确认同一步最多一条回执。

    只观察本测试事务内的步骤，包含状态、来源摘要及数据库提交时间。
    """
    return (
        conn.execute(
            text("SELECT * FROM execution_receipt WHERE tenant_id=:tenant AND step_id=:step"),
            {"tenant": tenant, "step": step},
        )
        .mappings()
        .one_or_none()
    )


def test_one_intent_and_one_matching_result(receipt_case):
    """一次意图只允许使用原有的键提交一次。

    回执引用和数据库时间仅在成功时写入，结果摘要不能覆盖输入参数摘要。
    """
    conn, tenant, root, step, effect, output = receipt_case
    assert not has_intent(conn, tenant, step)
    key = record_intent(conn, tenant, root, step, effect)
    assert key == effect_key(tenant, root, step, effect)
    pending = _read(conn, tenant, step)
    assert has_intent(conn, tenant, step)
    assert pending["effect_key"] == pending["external_idempotency_key"] == key
    assert pending["effect_status"] == "intent" and pending["effect_slot"] == effect.slot
    assert pending["intent_ref"] == str(effect.intent_ref)
    assert pending["canonical_args_hash"] == effect.args_digest
    assert pending["response_ref"] is None and pending["committed_at"] is None

    for wrong in (None, "", "d" * 64):
        with pytest.raises(DomainError) as exc:
            commit_effect(conn, tenant, step, wrong, output)
        assert exc.value.code == ErrorCode.VERSION_CONFLICT
        assert _read(conn, tenant, step) == pending

    commit_effect(conn, tenant, step, key, output)
    final = _read(conn, tenant, step)
    assert not has_intent(conn, tenant, step)
    assert final["id"] == pending["id"] and final["effect_status"] == "committed"
    assert final["response_ref"] == str(output.ref) and final["committed_at"] is not None
    assert final["canonical_args_hash"] == effect.args_digest
    for provided in (key, None):
        with pytest.raises(DomainError) as exc:
            commit_effect(conn, tenant, step, provided, output.model_copy(update={"ref": uuid4()}))
        assert exc.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(DomainError):
        record_intent(conn, tenant, root, step, effect)
    with pytest.raises(DomainError):
        mark_unknown(conn, tenant, step)
    assert _read(conn, tenant, step) == final


def test_no_receipt_for_pure_computation(receipt_case):
    """纯计算只在没有记录且未带动作键时通过。

    无法把未登记的动作伪造成已知的外部结果或需要对账的意图。
    """
    conn, tenant, root, step, effect, output = receipt_case
    commit_effect(conn, tenant, step, None, output)
    with pytest.raises(DomainError):
        commit_effect(conn, tenant, step, effect_key(tenant, root, step, effect), output)
    with pytest.raises(DomainError):
        mark_unknown(conn, tenant, step)
    assert _read(conn, tenant, step) is None


@pytest.mark.security
def test_tenant_and_root_must_own_the_step(receipt_case):
    """知道其他租户的步骤标识和动作键也不能创建或更改其回执。

    新增动作时还需核对根运行，杜绝用错误的根标识换取新键。
    """
    conn, tenant, root, step, effect, output = receipt_case
    other = uuid4()
    for wrong_tenant, wrong_root in ((other, root), (tenant, uuid4())):
        with pytest.raises(DomainError):
            record_intent(conn, wrong_tenant, wrong_root, step, effect)
    assert _read(conn, other, step) is None and _read(conn, tenant, step) is None
    key = record_intent(conn, tenant, root, step, effect)
    assert not has_intent(conn, other, step)
    with pytest.raises(DomainError):
        commit_effect(conn, other, step, key, output)
    with pytest.raises(DomainError):
        mark_unknown(conn, other, step)
    assert _read(conn, tenant, step)["effect_status"] == "intent"


@pytest.mark.security
@pytest.mark.parametrize(
    "update", [{}, {"slot": "upload"}, {"args_digest": "e" * 64}, {"intent_ref": uuid4()}]
)
def test_repeat_and_changed_intent_cannot_reissue_key(receipt_case, update):
    """相同意图不能重取调用机会，改变槽位、参数或引用也不能发起新动作。

    数据库仅保留原始意图，异常不得附带可用的外部动作键。
    """
    conn, tenant, root, step, effect, _ = receipt_case
    key = record_intent(conn, tenant, root, step, effect)
    original = _read(conn, tenant, step)
    with pytest.raises(DomainError) as exc:
        record_intent(conn, tenant, root, step, effect.model_copy(update=update))
    assert exc.value.code == (ErrorCode.VERSION_CONFLICT if update else ErrorCode.EFFECT_UNKNOWN)
    assert not exc.value.retryable and key not in str(exc.value)
    assert _read(conn, tenant, step) == original


@pytest.mark.security
def test_unvalidated_reference_cannot_enter_receipt(receipt_case):
    """即使上层复制模型时跳过校验，动作或结果的原文也不能作为引用入库。

    拒绝异常不得附带待验证的用户输入。
    """
    conn, tenant, root, step, effect, output = receipt_case
    invalid = effect.model_copy(update={"intent_ref": "private-input"})
    with pytest.raises(DomainError) as exc:
        record_intent(conn, tenant, root, step, invalid)
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID and "private-input" not in str(
        exc.value
    )
    assert _read(conn, tenant, step) is None
    key = record_intent(conn, tenant, root, step, effect)
    invalid_output = output.model_copy(update={"ref": "private-output"})
    with pytest.raises(DomainError) as exc:
        commit_effect(conn, tenant, step, key, invalid_output)
    assert exc.value.code == ErrorCode.MODEL_SCHEMA_INVALID and "private-output" not in str(
        exc.value
    )
    assert _read(conn, tenant, step)["response_ref"] is None


@pytest.mark.recovery
def test_multiple_historical_receipts_require_reconciliation(receipt_case):
    """恢复时遇到同一步历史上多笔不同动作，不允许自行选择一笔确认。

    模拟历史数据只写入受外层事务保护的本次测试步骤。
    """
    conn, tenant, root, step, effect, output = receipt_case
    key = record_intent(conn, tenant, root, step, effect)
    conn.execute(
        text(
            "INSERT INTO execution_receipt(id,tenant_id,step_id,effect_slot,effect_key,"
            "canonical_args_hash,effect_status) "
            "VALUES (:id,:tenant,:step,'prior','historical',:digest,'intent')"
        ),
        {"id": uuid4(), "tenant": tenant, "step": step, "digest": "d" * 64},
    )
    for action in (
        lambda: commit_effect(conn, tenant, step, key, output),
        lambda: record_intent(conn, tenant, root, step, effect),
        lambda: mark_unknown(conn, tenant, step),
        lambda: has_intent(conn, tenant, step),
    ):
        with pytest.raises(DomainError) as exc:
            action()
        assert exc.value.code == ErrorCode.EFFECT_UNKNOWN
    assert (
        conn.scalar(
            text(
                "SELECT count(*) FROM execution_receipt WHERE tenant_id=:tenant AND step_id=:step "
                "AND effect_status='intent' AND committed_at IS NULL"
            ),
            {"tenant": tenant, "step": step},
        )
        == 2
    )


@pytest.mark.security
def test_conflicting_key_on_another_step_is_not_reused(receipt_case):
    """同租户的错误历史绑定占用了动作键时，禁止返回其他步骤的调用凭据。

    数据库唯一索引发出冲突后，调用事务仍能继续检查原始记录。
    """
    conn, tenant, root, step, effect, _ = receipt_case
    other = uuid4()
    conn.execute(
        text(
            "INSERT INTO step_run(id,tenant_id,run_id,logical_node_id,occurrence,"
            "step_status,effect_policy) VALUES (:step,:tenant,:root,'prior',1,"
            "'running','receipt')"
        ),
        {"step": other, "tenant": tenant, "root": root},
    )
    key = effect_key(tenant, root, step, effect)
    conn.execute(
        text(
            "INSERT INTO execution_receipt(id,tenant_id,step_id,effect_slot,effect_key,"
            "canonical_args_hash,effect_status) "
            "VALUES (:id,:tenant,:other,'prior',:key,:digest,'intent')"
        ),
        {"id": uuid4(), "tenant": tenant, "other": other, "key": key, "digest": "e" * 64},
    )
    with pytest.raises(DomainError) as exc:
        record_intent(conn, tenant, root, step, effect)
    assert exc.value.code == ErrorCode.VERSION_CONFLICT
    assert _read(conn, tenant, step) is None
    assert _read(conn, tenant, other)["effect_key"] == key


@pytest.mark.recovery
def test_uncertain_effect_cannot_be_replayed_or_completed(receipt_case):
    """失去回执后进入未知状态，迟到的结果不能代替人工对账。

    本测试仅验证持久化分支，运行级 WAITING_RECONCILIATION 由调度测试验证。
    """
    conn, tenant, root, step, effect, output = receipt_case
    key = record_intent(conn, tenant, root, step, effect)
    mark_unknown(conn, tenant, step)
    assert has_intent(conn, tenant, step)
    unknown = _read(conn, tenant, step)
    assert unknown["effect_status"] == "unknown"
    assert unknown["response_ref"] is None and unknown["committed_at"] is None
    for action in (
        lambda: record_intent(conn, tenant, root, step, effect),
        lambda: commit_effect(conn, tenant, step, key, output),
        lambda: commit_effect(conn, tenant, step, None, output),
        lambda: mark_unknown(conn, tenant, step),
    ):
        with pytest.raises(DomainError) as exc:
            action()
        assert exc.value.code == ErrorCode.EFFECT_UNKNOWN and not exc.value.retryable
    assert _read(conn, tenant, step) == unknown


@pytest.mark.recovery
def test_receipt_uses_callers_transaction(receipt_case):
    """真实保存点回滚同时撤销意图或回执，不留下独立提交的动作。

    在回执和检查点共同提交前出现故障时，恢复只能看到未确认的意图。
    """
    conn, tenant, root, step, effect, output = receipt_case
    before_intent = conn.begin_nested()
    key = record_intent(conn, tenant, root, step, effect)
    before_intent.rollback()
    assert _read(conn, tenant, step) is None
    assert record_intent(conn, tenant, root, step, effect) == key
    before_result = conn.begin_nested()
    commit_effect(conn, tenant, step, key, output)
    assert _read(conn, tenant, step)["effect_status"] == "committed"
    before_result.rollback()
    assert has_intent(conn, tenant, step)
    pending = _read(conn, tenant, step)
    assert pending["response_ref"] is None and pending["committed_at"] is None
    mark_unknown(conn, tenant, step)
    assert _read(conn, tenant, step)["effect_status"] == "unknown"
