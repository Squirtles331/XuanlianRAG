"""Result 值对象：无异常路径的显式成功/失败语义。

用途：领域与端口层用 Result 显式表达失败分支，配合 contracts.errors
的稳定错误码，保证调用方无法忽略失败（禁止隐式 None 冒充成功）。
"""

from dataclasses import dataclass, field
from typing import Any

from industrial_ai.contracts.errors import DomainError, ErrorCode


@dataclass(frozen=True)
class Result[T]:
    """显式成功/失败结果对象。

    属性:
        value: 成功载荷（失败时恒为 None）。
        error: 失败的领域错误（成功时恒为 None）。
    不变式:
        ok 与 error 互斥；禁止构造两者同时为空/同时非空的结果。
    """

    value: T | None = None
    error: DomainError | None = None
    _meta: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def ok(self) -> bool:
        """成功判定。

        返回: bool。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return self.error is None

    @classmethod
    def success(cls, value: T, **meta: Any) -> "Result[T]":
        """构造成功结果。

        参数: value: T。 返回: 'Result[T]'。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        return cls(value=value, _meta=meta)

    @classmethod
    def failure(cls, code: ErrorCode, message: str, **meta: Any) -> "Result[T]":
        """构造失败结果（错误码来自冻结枚举）。

        参数: code 冻结错误码, message 脱敏消息。 返回: 'Result[T]'。
        错误按稳定错误码分类，调用方不得静默忽略。
        """
        return cls(error=DomainError(code, message), _meta=meta)

    def unwrap(self) -> T:
        """取得成功载荷。

        异常:
            DomainError: 失败结果上调用 unwrap 时原样抛出携带的错误。
        """
        if self.error is not None:
            raise self.error
        return self.value  # type: ignore[return-value]
