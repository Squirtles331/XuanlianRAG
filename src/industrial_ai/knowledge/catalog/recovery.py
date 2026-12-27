"""M11 隔离对象的只读核对和保守清理计划。

约束：按 A10 KB-1022 核对原件代次、引用、租约、提交结果与保留条件。
边界：本模块没有删除、补写或自动重试入口；候选计划不是清理授权。
"""

import hashlib
import stat
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.isolation import MAX_BYTES, QuarantineObjects
from industrial_ai.knowledge.catalog.models import CatalogState, State


class RecoveryAction(StrEnum):
    """区分已引用、阻塞、缺失和待复核清理候选。

    约束：所有动作都是报告类别，不执行文件变更。
    边界：PURGE_CANDIDATE 仍须权威事务和明确执行授权。
    """

    KEEP = "KEEP"
    HOLD = "HOLD"
    MISSING = "MISSING"
    CORRUPT = "CORRUPT"
    PURGE_CANDIDATE = "PURGE_CANDIDATE"


@dataclass(frozen=True)
class RecoveryReceipt:
    """表示受信事务适配器提供的上传/清理核对事实。

    约束：必须绑定精确 tenant/space/blob 和真实字节摘要；未知值保持阻塞。
    边界：没有真实 PG 适配时只供合成演练，不能当成调用者自报批准。
    """

    tenant_id: UUID
    space_id: UUID
    blob_id: UUID
    sha256: str
    size: int
    lease_until: datetime | None = None
    commit_resolved: bool = False
    references_cleared: bool = False
    legal_hold: bool | None = None
    replay_safe: bool = False


@dataclass(frozen=True)
class RecoveryPolicy:
    """记录已经明确的保留宽限窗口。

    约束：缺省 None 表示未批准策略，不能产生清理候选。
    边界：不内置猜测的生产保留参数。
    """

    grace: timedelta | None = None


@dataclass(frozen=True)
class RecoveryItem:
    """返回可核对但不含正文的差异记录。

    约束：未知归属对象的标识不返回；已知对象带物理身份和状态指纹。
    边界：指纹是复核线索，不是清理锁、权限或不可伪造凭据。
    """

    blob_id: UUID | None
    action: RecoveryAction
    reason: str
    fingerprint: str


def _aware(value: datetime) -> bool:
    """验证时刻能参与 UTC 比较。

    约束：禁止把无时区值默认为本机时区。
    边界：不读取或修改系统时钟。
    """
    return value.tzinfo is not None and value.utcoffset() is not None


def inspect_objects(
    objects: QuarantineObjects,
    state: CatalogState,
    tenant_id: UUID,
    space_id: UUID,
    receipts: tuple[RecoveryReceipt, ...],
    policy: RecoveryPolicy,
    now: datetime,
) -> tuple[RecoveryItem, ...]:
    """对单租户空间生成默认只读的差异与清理计划。

    约束：至多 256 个磁盘项，未知归属/提交/租约/保全/回放条件一律保留。
    边界：不枚举其他租户，不解引用链接，不删除或修复；超限明确失败。
    """
    if not _aware(now) or (policy.grace is not None and policy.grace < timedelta(0)):
        raise DomainError(ErrorCode.DOC_LIMIT, "对账时间或策略无效")
    if len(receipts) > 256 or len({r.blob_id for r in receipts}) != len(receipts):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "对账回执重复或超限")
    if any((r.tenant_id, r.space_id) != (tenant_id, space_id) for r in receipts):
        raise DomainError(ErrorCode.ACL_DENIED, "对账回执范围不匹配")
    versions = {
        v.blob_id: v
        for v in state.versions.values()
        if (v.tenant_id, v.space_id) == (tenant_id, space_id)
    }
    known_other = {
        v.blob_id.hex
        for v in state.versions.values()
        if v.tenant_id == tenant_id and v.space_id != space_id
    }
    if any(r.blob_id.hex in known_other for r in receipts):
        raise DomainError(ErrorCode.ACL_DENIED, "对象归属与回执范围冲突")
    receipt_by_id = {r.blob_id: r for r in receipts}
    namespace = objects.root / tenant_id.hex
    objects._check_parents(namespace)
    try:
        names: set[str] = set()
        if namespace.exists():
            for item in namespace.iterdir():
                if len(names) == 256:
                    raise DomainError(ErrorCode.DOC_LIMIT, "对象核对批次超过上限")
                names.add(item.name)
    except OSError as exc:
        raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "隔离目录核对失败") from exc
    result = []
    for blob_id in sorted(versions.keys() | receipt_by_id.keys(), key=lambda item: item.int):
        version = versions.get(blob_id)
        receipt = receipt_by_id.get(blob_id)
        expected_hash = version.sha256 if version else receipt_by_id[blob_id].sha256
        expected_size = version.size if version else receipt_by_id[blob_id].size
        path = namespace / blob_id.hex
        fingerprint = ""
        if blob_id.hex not in names:
            result.append(RecoveryItem(blob_id, RecoveryAction.MISSING, "object_missing", ""))
            continue
        try:
            objects._check_parents(path)
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES:
                raise DomainError(ErrorCode.DOC_CORRUPT, "不安全对象类型")
            with path.open("rb") as handle:
                data = handle.read(MAX_BYTES + 1)
            digest = hashlib.sha256(data).hexdigest()
            after = path.lstat()
            if (
                (info.st_ino, info.st_dev, info.st_mtime_ns, info.st_size)
                != (after.st_ino, after.st_dev, after.st_mtime_ns, after.st_size)
                or digest != expected_hash
                or len(data) != expected_size
            ):
                raise DomainError(ErrorCode.DOC_CORRUPT, "对象核对不一致")
            basis = (
                str(blob_id),
                info.st_ino,
                info.st_dev,
                info.st_mtime_ns,
                digest,
                version.row_version if version else None,
                version.state.value if version else None,
            )
            fingerprint = hashlib.sha256(repr(basis).encode()).hexdigest()
        except DomainError:
            result.append(RecoveryItem(blob_id, RecoveryAction.CORRUPT, "object_unsafe", ""))
            continue
        except OSError as exc:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "对象核对 I/O 失败") from exc
        if version and version.state not in {State.REVOKED, State.DELETED}:
            result.append(RecoveryItem(blob_id, RecoveryAction.KEEP, "referenced", fingerprint))
            continue
        reason = "eligible_for_authoritative_recheck"
        if receipt is None:
            reason = "authority_receipt_missing"
        elif (receipt.sha256, receipt.size) != (expected_hash, expected_size):
            reason = "receipt_mismatch"
        elif not receipt.commit_resolved:
            reason = "commit_unknown"
        elif (
            receipt.lease_until is None
            or not _aware(receipt.lease_until)
            or receipt.lease_until >= now
        ):
            reason = "lease_unknown_or_active"
        elif (
            not receipt.references_cleared
            or receipt.legal_hold is not False
            or not receipt.replay_safe
        ):
            reason = "reference_hold_or_replay_unresolved"
        elif policy.grace is None:
            reason = "policy_unapproved"
        elif now.timestamp() < info.st_mtime + policy.grace.total_seconds():
            reason = "grace_active"
        elif version and version.retention_until > now:
            reason = "retention_active"
        action = (
            RecoveryAction.PURGE_CANDIDATE
            if reason == "eligible_for_authoritative_recheck"
            else RecoveryAction.HOLD
        )
        result.append(RecoveryItem(blob_id, action, reason, fingerprint))
    known_names = {b.hex for b in versions.keys() | receipt_by_id.keys()} | known_other
    if names - known_names:
        result.append(RecoveryItem(None, RecoveryAction.HOLD, "unknown_ownership", ""))
    return tuple(result)
