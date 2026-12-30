"""M09 单步骤的副作用意图和执行回执。

调用方先在当前事务锁定运行和步骤、核验权限及租约。这里仅使用传入的连接，
意图随该事务提交后才允许调用外部服务，结果与步骤及检查点在后续事务一同提交。
"""

from collections.abc import Callable, Mapping
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import Connection, RowMapping, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.leases import Effect, Output, effect_key


def _conflict() -> DomainError:
    """隐藏其他租户的步骤、参数和回执信息。

    关联不符、重复提交及非法状态变化均不可直接重试。
    """
    return DomainError(ErrorCode.VERSION_CONFLICT, "副作用登记或回执状态冲突")


def _unknown() -> DomainError:
    """未确认的对外动作必须先对账。

    禁止向重试调用者再次发放动作键或暗示可以自动重发请求。
    """
    return DomainError(ErrorCode.EFFECT_UNKNOWN, "副作用尚未确认，需先对账")


def _locked_root(conn: Connection, tenant: UUID, step: UUID) -> UUID:
    """核对步骤、运行和租户归属，并沿用调用方的步骤行锁。

    回执表的步骤外键不包含租户。先锁定共同的父行，再单独查询现有回执，
    让并发登记在读取时能够看到先行事务已提交的其他槽位和参数。
    """
    root = conn.scalar(
        text(
            "SELECT r.root_run_id FROM step_run s JOIN task_run r "
            "ON r.id=s.run_id AND r.tenant_id=s.tenant_id "
            "WHERE s.tenant_id=:tenant AND s.id=:step FOR UPDATE OF s"
        ),
        {"tenant": tenant, "step": step},
    )
    if not isinstance(root, UUID):
        raise _conflict()
    return root


def _receipt(conn: Connection, tenant: UUID, step: UUID) -> RowMapping | None:
    """按租户和步骤查询并锁定唯一一条回执。

    数据库唯一键只约束动作键。如果历史记录出现多条候选，禁止任选其一提交。
    """
    rows = (
        conn.execute(
            text(
                "SELECT id,effect_key,effect_status,intent_ref,effect_slot,canonical_args_hash,"
                "external_idempotency_key FROM execution_receipt "
                "WHERE tenant_id=:tenant AND step_id=:step LIMIT 2 FOR UPDATE"
            ),
            {"tenant": tenant, "step": step},
        )
        .mappings()
        .all()
    )
    if len(rows) > 1:
        raise _unknown()
    return rows[0] if rows else None


def record_intent(conn: Connection, tenant: UUID, root: UUID, step: UUID, effect: Effect) -> str:
    """登记一次对外动作，只向首次登记者返回稳定幂等键。

    同一步只允许一笔动作。即使重新领取时参数完全一致，已有意图也可能已经
    发出，不能重复授权。只有提交当前事务后才可使用返回键。
    """
    try:
        effect = Effect.model_validate(effect)
    except ValidationError:
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "副作用登记无效") from None
    key = effect_key(tenant, root, step, effect)
    if root != _locked_root(conn, tenant, step):
        raise _conflict()
    existing = _receipt(conn, tenant, step)
    if existing is not None:
        if existing["effect_status"] == "unknown" or (
            existing["effect_status"] == "intent"
            and existing["effect_key"] == key
            and existing["intent_ref"] == str(effect.intent_ref)
        ):
            raise _unknown()
        raise _conflict()

    # 父行锁约束同一步不同键的并发登记，数据库唯一键再防止同键重复。
    # 遇到冲突绝不能使用旧记录作为成功结果，否则可能重复执行外部写入。
    inserted = conn.scalar(
        text(
            "INSERT INTO execution_receipt "
            "(id,tenant_id,step_id,effect_key,effect_slot,canonical_args_hash,intent_ref,"
            "external_idempotency_key,effect_status) "
            "VALUES (:id,:tenant,:step,:key,:slot,:digest,:intent,:key,'intent') "
            "ON CONFLICT (tenant_id,effect_key) DO NOTHING RETURNING id"
        ),
        {
            "id": uuid4(),
            "tenant": tenant,
            "step": step,
            "key": key,
            "slot": effect.slot,
            "digest": effect.args_digest,
            "intent": str(effect.intent_ref),
        },
    )
    if inserted is None:
        raise _conflict()
    return key


def has_intent(conn: Connection, tenant: UUID, step: UUID) -> bool:
    """判断当前步骤是否有依然可能产生外部影响的动作。

    意图已登记和结果未知均须阻断自动重试。已提交的结果另由完成状态保护。
    """
    receipt = _receipt(conn, tenant, step)
    return receipt is not None and receipt["effect_status"] in {"intent", "unknown"}


def mark_unknown(conn: Connection, tenant: UUID, step: UUID) -> None:
    """将已登记但结果不明的动作交给对账流程。

    仅接受未确认的原始意图，不为未登记步骤补建回执，不覆盖已提交的结果。
    """
    receipt = _receipt(conn, tenant, step)
    if receipt is None:
        raise _conflict()
    if receipt["effect_status"] == "unknown":
        raise _unknown()
    changed = conn.scalar(
        text(
            "UPDATE execution_receipt SET effect_status='unknown' "
            "WHERE tenant_id=:tenant AND step_id=:step AND id=:id AND effect_status='intent' "
            "AND response_ref IS NULL AND committed_at IS NULL RETURNING id"
        ),
        {"tenant": tenant, "step": step, "id": receipt["id"]},
    )
    if changed is None:
        raise _conflict()


def _confirmed_intent(
    tenant: UUID,
    root: UUID,
    step: UUID,
    receipt: RowMapping | Mapping[str, object],
    key: str | None,
) -> Effect:
    """用已登记的原始范围和参数复算动作键。

    工作者只回传键，不能用新的动作引用、槽位或参数替换旧记录。
    意图状态、外部幂等标识、原始动作键任一不符都不能登记成功。
    """
    if receipt["effect_status"] == "unknown":
        raise _unknown()
    if (
        receipt["effect_status"] != "intent"
        or type(key) is not str
        or key != receipt["effect_key"]
        or key != receipt["external_idempotency_key"]
    ):
        raise _conflict()
    try:
        intent = Effect.model_validate(
            {
                "slot": receipt["effect_slot"],
                "intent_ref": receipt["intent_ref"],
                "args_digest": receipt["canonical_args_hash"],
            }
        )
    except ValidationError:
        raise _conflict() from None
    if key != effect_key(tenant, root, step, intent):
        raise _conflict()
    return intent


def commit_effect(
    conn: Connection,
    tenant: UUID,
    step: UUID,
    key: str | None,
    output: Output,
    *,
    authorize: Callable[[Effect], None] | None = None,
) -> None:
    """在当前工作事务中登记唯一的确定结果。

    只有从未登记动作的纯计算可以省略动作键。保留原始意图和参数摘要，
    输出正文不入库，输出摘要随调用方的运行检查点保存。
    """
    try:
        output = Output.model_validate(output)
    except ValidationError:
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "副作用输出无效") from None
    root = _locked_root(conn, tenant, step)
    receipt = _receipt(conn, tenant, step)
    if receipt is None:
        if key is not None:
            raise _conflict()
        return
    intent = _confirmed_intent(tenant, root, step, receipt, key)
    if authorize is not None:
        authorize(intent)

    # 迟到提交不能把未知或已确认的结果改成成功。条件更新再次核对原意图和
    # 状态，使用数据库时钟记录实际写入时刻，不接收工作进程自报的时间。
    changed = conn.scalar(
        text(
            "UPDATE execution_receipt SET effect_status='committed',response_ref=:ref,"
            "committed_at=clock_timestamp() WHERE tenant_id=:tenant AND step_id=:step "
            "AND id=:id AND effect_key=:key AND effect_status='intent' "
            "AND response_ref IS NULL AND committed_at IS NULL RETURNING id"
        ),
        {
            "tenant": tenant,
            "step": step,
            "id": receipt["id"],
            "key": key,
            "ref": str(output.ref),
        },
    )
    if changed is None:
        raise _conflict()
