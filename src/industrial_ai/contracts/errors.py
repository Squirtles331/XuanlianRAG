"""稳定错误结构与错误码枚举（specs/contracts/08 最小枚举冻结）。

约束：
- 错误结构对调用方稳定（code/message/retryable/details）；
- 不暴露堆栈、secret 与越权资源存在性；
- 细分错误码禁止私自扩充语义，新增须经契约评审。
"""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ErrorCode(StrEnum):
    """错误码枚举（08 状态/错误最小枚举冻结值 + 模块规格授权补全）。

    PRICE_UNKNOWN 为 M02 模块规格（"价格未知不自动调用付费API"）授权
    补全码：最小枚举语义不变，仅扩展可诊断分类。
    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    AUTH_INVALID = "AUTH_INVALID"
    PRICE_UNKNOWN = "PRICE_UNKNOWN"
    ACL_DENIED = "ACL_DENIED"
    REVOKED = "REVOKED"
    EGRESS_DENIED = "EGRESS_DENIED"
    DATA_RESTRICTED = "DATA_RESTRICTED"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
    RATE_LIMIT = "RATE_LIMIT"
    BUDGET_PENDING = "BUDGET_PENDING"
    PROVIDER_AUTH = "PROVIDER_AUTH"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    MODEL_SCHEMA_INVALID = "MODEL_SCHEMA_INVALID"
    EMBED_SPACE_MISMATCH = "EMBED_SPACE_MISMATCH"
    INDEX_NOT_READY = "INDEX_NOT_READY"
    DOC_UNSUPPORTED = "DOC_UNSUPPORTED"
    DOC_CORRUPT = "DOC_CORRUPT"
    SCAN_REQUIRED = "SCAN_REQUIRED"
    DOC_LIMIT = "DOC_LIMIT"
    NO_EVIDENCE = "NO_EVIDENCE"
    EVIDENCE_REVOKED = "EVIDENCE_REVOKED"
    CITATION_INVALID = "CITATION_INVALID"
    FLOW_INVALID = "FLOW_INVALID"
    NODE_DISABLED = "NODE_DISABLED"
    VARIABLE_CONFLICT = "VARIABLE_CONFLICT"
    PLAN_LIMIT = "PLAN_LIMIT"
    DELEGATION_DENIED = "DELEGATION_DENIED"
    DEADLINE_EXCEEDED = "DEADLINE_EXCEEDED"
    VERSION_CONFLICT = "VERSION_CONFLICT"
    STALE_FENCE = "STALE_FENCE"
    EFFECT_UNKNOWN = "EFFECT_UNKNOWN"
    HUMAN_EXPIRED = "HUMAN_EXPIRED"
    REVIEW_BLOCKED = "REVIEW_BLOCKED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"


# 可自动重试分类（08 调用者处理列）：权限/非法输入/未知副作用不自动重试。
RETRYABLE_BY_DEFAULT = frozenset(
    {
        ErrorCode.QUOTA_EXCEEDED,
        ErrorCode.RATE_LIMIT,
        ErrorCode.PROVIDER_UNAVAILABLE,
        ErrorCode.INDEX_NOT_READY,
        ErrorCode.DEPENDENCY_UNAVAILABLE,
    }
)


class ErrorDetail(BaseModel):
    """错误明细项：结构稳定，禁止自由扩展字段。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    model_config = ConfigDict(extra="forbid")

    type: str = Field(description="明细类型标识，如字段名或资源类型")
    message: str = Field(default="", description="脱敏说明，不含原文与 secret")


class DomainError(Exception):
    """领域层可分类错误：携带稳定错误码与脱敏明细。

    用法:
        raise DomainError(ErrorCode.VARIABLE_CONFLICT, "变量版本冲突")
    异常语义:
        上层必须按 code 分类处理，不得吞掉或转为通用 500。
    """

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        details: list[ErrorDetail] | None = None,
        retryable: bool | None = None,
    ) -> None:
        """构造错误。

        参数:
            code: 冻结错误码。
            message: 脱敏消息（不含原文/secret/堆栈）。
            details: 可选明细列表。
            retryable: 显式覆盖默认可重试分类；None 时按 code 默认值。
        """
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = self._normalize(details)
        self.retryable = (
            bool(retryable) if retryable is not None else (code in RETRYABLE_BY_DEFAULT)
        )

    @staticmethod
    def _normalize(details: list[ErrorDetail] | None) -> list[ErrorDetail]:
        """明细归一化：容忍 dict 入参，统一为 ErrorDetail 保证结构稳定。"""
        result: list[ErrorDetail] = []
        for d in details or []:
            result.append(d if isinstance(d, ErrorDetail) else ErrorDetail(**d))
        return result

    def to_problem(self) -> dict[str, Any]:
        """输出 RFC 风格 problem 结构（07 API 契约：不暴露堆栈/secret）。

        返回: dict[str, Any]。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return {
            "code": self.code.value,
            "message": self.message,
            "retryable": self.retryable,
            "details": [d.model_dump() for d in self.details],
        }
