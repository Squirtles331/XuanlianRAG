"""M09 工作领取、稳定副作用标识及过期恢复的契约。

租约只是工作进程持有的快照。提交时由任务服务在同一事务内锁定当前尝试，
核对租约、运行状态、授权、版本与预算。这里不连接数据库，也不主动重试外部操作。
"""

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from pydantic import BeforeValidator, Field, TypeAdapter, ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.task_engine.contracts import StepStatus, _Digest, _TaskData, _Time


def _uuid(value: object) -> UUID:
    """只接受 UUID 对象或规范连字符文本，拒绝二进制和非标准别名。

    队列 JSON 与 PostgreSQL 读出的对象必须具有唯一的序列化形式。
    """
    if isinstance(value, UUID):
        return value
    if type(value) is str and len(value) == 36:
        parsed = UUID(value)
        if str(parsed) == value:
            return parsed
    raise ValueError("引用必须是规范 UUID")


_Ref = Annotated[UUID, BeforeValidator(_uuid)]
_Owner = Annotated[
    str,
    Field(strict=True, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.:@-]*$"),
]
_Slot = Annotated[
    str, Field(strict=True, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.:-]*$")
]
_OWNER = TypeAdapter(_Owner)


class Lease(_TaskData):
    """记录一次尝试在领取或续期时获得的工作凭据。

    同一工作进程可以再次领取同一步骤。只有当前尝试标识、栅栏和持有人均匹配，
    且权威租约尚未到期，才能继续向任务服务提交结果。
    """

    run_id: _Ref
    step_id: _Ref
    attempt_id: _Ref
    attempt_no: int = Field(strict=True, ge=1, le=2**31 - 1)
    fence: int = Field(strict=True, ge=1, le=2**63 - 1)
    owner: _Owner
    expires_at: _Time


class Effect(_TaskData):
    """发起副作用前登记的固定槽位、规范参数摘要和意图引用。

    不传原始参数，也不接受外部自报的执行结果、费用或幂等键。
    """

    slot: _Slot
    args_digest: _Digest
    intent_ref: _Ref


class Output(_TaskData):
    """执行输出的引用与内容摘要。

    输出对象必须先由上游验证完毕。任务只登记可复核的引用，禁止携带正文。
    """

    ref: _Ref
    digest: _Digest


def effect_key(tenant: UUID, root: UUID, step: UUID, effect: Effect) -> str:
    """按租户、根运行、逻辑步骤、槽位和规范参数摘要生成稳定操作标识。

    领取、尝试和意图引用均可能随恢复改变，不能参与去重键。相同槽位改参
    仍须由事务层核对原意图并拒绝，不能仅凭新摘要授权另一次外部写入。
    """
    if not all(isinstance(value, UUID) for value in (tenant, root, step)):
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "副作用范围无效")
    try:
        # model_copy(update=...) 不会自动验证，生成稳定标识前重新核对所有输入。
        verified = Effect.model_validate(effect)
    except ValidationError:
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "副作用登记无效") from None
    payload = {
        "tenant": str(tenant),
        "root": str(root),
        "step": str(step),
        "slot": verified.slot,
        "args_digest": verified.args_digest,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def validate_lease(owner: str, seconds: int) -> None:
    """检查领取者标识和有效秒数，禁止布尔值及单位不明的隐式转换。

    领取和续期共用同一约束，失败时只给出通用分类，不回显工作进程信息。
    """
    if type(seconds) is not int or not 1 <= seconds <= 3600:
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "租约时长必须是 1 至 3600 整秒")
    try:
        _OWNER.validate_python(owner)
    except ValidationError:
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "租约持有人标识无效") from None


def _utc(value: datetime) -> datetime:
    """只将有明确时区的权威时刻转换为 UTC。

    本地时间可能在夏令时切换时重复，比较前必须消除时区歧义。
    """
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("权威时刻缺少时区")
    return value.astimezone(UTC)


def check_fence(
    lease: Lease,
    attempt_id: UUID,
    fence: int,
    owner: str,
    expires_at: datetime,
    now: datetime,
) -> None:
    """将工作进程的凭据和 PostgreSQL 当前尝试的权威字段进行严格核对。

    原租约快照的到期时间可能已被续期。以当前数据库记录为准，等于到期时刻
    即失效。无效时间、错主体、过期或历史栅栏统一拒绝，不透露其他持有人的信息。
    """
    try:
        current = Lease.model_validate(lease)
        # 调用方按租户、运行和步骤锁定对应记录。这里不可仅比较工作进程名，
        # 否则同一进程重领任务后，旧回执仍然可能覆盖权威结果。
        valid = (
            isinstance(attempt_id, UUID)
            and current.attempt_id == attempt_id
            and type(fence) is int
            and current.fence == fence
            and type(owner) is str
            and current.owner == owner
            and _utc(now) < _utc(expires_at)
        )
    except (ValueError, TypeError, OverflowError):
        valid = False
    if not valid:
        raise DomainError(ErrorCode.STALE_FENCE, "工作租约已失效")


def recovery_target(has_intent: bool, cancel_requested: bool) -> StepStatus:
    """为过期尝试选择下一步骤状态，先处理结果未知的外部动作。

    已有未决意图时，即使同时收到取消请求也须先对账。只有确定没有未决动作
    且未取消时才进入退避，重新调度前仍须检查预算、截止时间和当前授权。
    """
    if type(has_intent) is not bool or type(cancel_requested) is not bool:
        raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "缺少明确的恢复条件")
    if has_intent:
        return StepStatus.WAITING_RECONCILIATION
    if cancel_requested:
        return StepStatus.CANCELLED
    return StepStatus.RETRY_WAIT
