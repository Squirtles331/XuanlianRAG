"""校验现有对象适配器返回的本地扫描结果，不接受业务请求自报通过。

约束：结果绑定精确元数据、对象代次、策略和有限时窗，正文仍须重新核验。
边界：内部结果不是外部凭证；真实扫描服务认证、PG 证据持久化仍未装配。
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import DocumentVersion

TEXT_POLICY = "wp037-text-policy-1"
RESULT_LIFETIME = timedelta(seconds=30)
TEXT_TYPES = {".txt": "text/plain", ".md": "text/markdown", ".csv": "text/csv"}


@dataclass(frozen=True)
class ScanResult:
    """携带适配器实际扫描产生的有限结果。

    约束：subject 为完整不可变版本元数据快照；对象内容另由 get 校验。
    边界：不导出 DTO，不对外接收该对象，不把预检结果转换为本类型。
    """

    id: UUID
    subject: str
    policy_revision: str
    started_at: datetime
    completed_at: datetime
    expires_at: datetime
    passed: bool


def validate_result(version: DocumentVersion, result: ScanResult | None, now: datetime) -> str:
    """在状态推进前校验可信端口结果和精确版本。

    约束：无结果、错范围/来源/摘要/代次、过期或未知策略均不能转 READY。
    边界：完整 model_dump_json 还绑定文件类型、保留、所有者与 row_version。
    """
    if not isinstance(result, ScanResult):
        raise DomainError(ErrorCode.SCAN_REQUIRED, "可信扫描结果未就绪")
    moments = (now, result.started_at, result.completed_at, result.expires_at)
    if (
        not isinstance(result.id, UUID)
        or result.passed is not True
        or result.subject != version.model_dump_json()
        or result.policy_revision != TEXT_POLICY
        or TEXT_TYPES.get(Path(version.filename).suffix.lower()) != version.media_type
        or any(t.tzinfo is None or t.utcoffset() is None for t in moments)
        or not version.created_at <= result.started_at <= result.completed_at <= now
        or not now < result.expires_at <= result.started_at + RESULT_LIFETIME
    ):
        raise DomainError(ErrorCode.SCAN_REQUIRED, "扫描结果失效或绑定不匹配")
    return result.policy_revision


def require_scanned_format(version: DocumentVersion) -> None:
    """拒绝把二进制预检或任意政策字符串当作可读资格。

    约束：仅现有文本政策可进入既有读取/发布控制路径。
    边界：真实可信二进制扫描未装配，因此即使状态被错误标记也拒绝。
    """
    if (
        version.scanner_revision != TEXT_POLICY
        or TEXT_TYPES.get(Path(version.filename).suffix.lower()) != version.media_type
    ):
        raise DomainError(ErrorCode.SCAN_REQUIRED, "该格式没有可信扫描资格")
