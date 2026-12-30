"""资料状态和受信回执的纯判断规则。

回执内容只能限制授权，不能替代访问前后 M01 复核以及状态行锁。
"""

from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.contracts import (
    GenerationRef,
    Original,
    ScanReceipt,
    State,
)
from industrial_ai.platform.security.contracts import DataLevel


def verified_scan(original: Original, receipt: ScanReceipt | None) -> ScanReceipt:
    """校验扫描回执和密级对应当前原件。

    仅凭摘要相同不能跨项目、文档或版本借用另一份回执。
    """
    if (
        not isinstance(receipt, ScanReceipt)
        or receipt.original != original
        or receipt.clean is not True
        or not receipt.receipt_id.int
        or not isinstance(receipt.classification, DataLevel)
    ):
        raise DomainError(ErrorCode.SCAN_REQUIRED, "原件未通过可信扫描")
    return receipt


def verified_generation(
    original: Original,
    level: DataLevel,
    result: GenerationRef | None,
    generation: UUID | None,
    approval: UUID | None,
) -> GenerationRef:
    """索引和审批必须同时有效，历史访问必须精确匹配登记的引用。

    上游负责在主库活检内容、范围及签核有效性，客户端不能直接提交证明。
    """
    if (
        not isinstance(result, GenerationRef)
        or result.original != original
        or result.classification != level
        or result.built is not True
        or result.verified is not True
        or not result.generation_id.int
        or generation not in (None, result.generation_id)
    ):
        raise DomainError(ErrorCode.INDEX_NOT_READY, "索引未通过核验")
    if (
        result.approved is not True
        or not result.approval_id.int
        or approval not in (None, result.approval_id)
    ):
        raise DomainError(ErrorCode.APPROVAL_REQUIRED, "缺少有效的资料发布批准")
    return result


def require_readable(
    state: State, level: DataLevel | None, generation: UUID | None, requested: UUID | None
) -> None:
    """区分已扫描原件访问和精确代际检索。

    未能分类、已撤销、已删除及禁止下载的版本在任何返回字节之前拒绝。
    """
    if state in (State.REVOKED, State.DELETED):
        raise DomainError(ErrorCode.ACL_DENIED, "资料不可用")
    if state not in (State.READY, State.PUBLISHED) or level is None:
        raise DomainError(ErrorCode.SCAN_REQUIRED, "原件仍在隔离")
    if requested is not None and (state != State.PUBLISHED or generation != requested):
        raise DomainError(ErrorCode.ACL_DENIED, "代际不可用")
    if level == DataLevel.D4_PROHIBITED:
        raise DomainError(ErrorCode.DATA_RESTRICTED, "原件禁止下载")
