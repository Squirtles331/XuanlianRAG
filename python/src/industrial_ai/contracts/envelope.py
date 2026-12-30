"""内部命令信封与类型化结果契约（specs/contracts/07_API_SSE.md）。

CommandEnvelope 承载可信 principal、trace、root/run、release、scope、
deadline 与 schema_version；Port 返回 TypedResult。敏感内容以短授权
引用传递，不得嵌入原文。
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from industrial_ai.contracts.errors import ErrorCode, ErrorDetail


class Scope(BaseModel):
    """调用作用域：全部字段参与授权再校验（05 安全模型）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    user_id: str | None = None
    workspace_id: str | None = None
    purpose: str | None = None


class CommandEnvelope(BaseModel):
    """内部调用信封：跨边界输入的最小元数据契约。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    model_config = ConfigDict(extra="forbid")

    command_id: str = Field(description="命令唯一 ID")
    schema_version: str = Field(default="1.0", description="信封 schema 版本")
    principal_ref: str = Field(description="可信主体引用（禁止自报身份）")
    trace_id: str = Field(description="全链路追踪 ID")
    root_run_id: str | None = Field(default=None, description="根 run（工作流场景）")
    release_ref: str | None = Field(default=None, description="已发布版本引用")
    deadline: datetime | None = Field(default=None, description="执行截止时间（UTC）")
    scope: Scope
    payload_hash: str = Field(description="规范载荷摘要（载荷本体经引用传递）")


class TypedResult(BaseModel):
    """Port 返回类型化结果：输出经引用传递，错误为稳定结构。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    model_config = ConfigDict(extra="forbid")

    output_ref: str | None = Field(default=None, description="输出引用（不嵌原文）")
    warnings: list[str] = Field(default_factory=list)
    usage_refs: list[str] = Field(default_factory=list, description="用量收据引用")
    error_code: ErrorCode | None = None
    error_message: str | None = None
    retryable: bool = False
    details: list[ErrorDetail] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        """成功判定：无错误码即视为成功。

        返回: bool。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return self.error_code is None

    @classmethod
    def success(cls, output_ref: str | None = None, **kwargs: Any) -> "TypedResult":
        """构造成功结果。

        参数: output_ref 输出引用。 返回: 'TypedResult'。
        附加警告/用量/明细经 kwargs 传入（契约封闭字段）。
        """
        return cls(output_ref=output_ref, **kwargs)

    @classmethod
    def failure(cls, code: ErrorCode, message: str, **kwargs: Any) -> "TypedResult":
        """构造失败结果：错误码与可重试分类为必填语义。

        参数: code 冻结错误码, message 脱敏消息。 返回: 'TypedResult'。
        可重试分类默认取错误码归类（见 contracts.errors）。
        """
        return cls(
            error_code=code,
            error_message=message,
            retryable=kwargs.pop(
                "retryable",
                code
                in {
                    ErrorCode.QUOTA_EXCEEDED,
                    ErrorCode.RATE_LIMIT,
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    ErrorCode.DEPENDENCY_UNAVAILABLE,
                },
            ),
            **kwargs,
        )
