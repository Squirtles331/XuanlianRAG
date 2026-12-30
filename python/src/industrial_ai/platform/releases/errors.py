"""M04 发布域的统一类型化错误（ReleaseError）。

既有契约（contracts/errors.py）的 ``DomainError`` 已承载冻结错误码、
可重试分类与脱敏明细，但没有关联 ID 字段；本模块在不改动公共 contracts
的前提下扩展一个发布域专用子类：保留全部既有字段与 ``to_problem()``
结构，仅新增 ``correlation_id``（同时写入 details，便于通用调用方读取）。

约束：
- 错误码只允许使用冻结的 ``ErrorCode`` 枚举值，不新增语义；
- ``retryable`` 缺省沿用既有 ``RETRYABLE_BY_DEFAULT`` 分类，调用方可显式覆盖；
- message 与 details 仅含字段名/原因等脱敏诊断，不得包含配置原文或 secret。
"""

from uuid import uuid4

from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail


class ReleaseError(DomainError):
    """发布域类型化错误：冻结错误码 + 可重试性 + 关联 ID。

    使用方式与 ``DomainError`` 一致，额外保证 ``correlation_id`` 非空并
    暴露于 ``to_problem()`` 顶层及 ``details``（type=correlation_id）中，
    调用方可在日志/审计中以同一关联 ID 追踪一次发布操作的失败。
    """

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        details: list[ErrorDetail] | None = None,
        retryable: bool | None = None,
        correlation_id: str | None = None,
    ) -> None:
        """构造发布错误并补齐关联 ID。

        参数:
            code: 冻结错误码（不得自造扩展值）。
            message: 脱敏后的可诊断消息，不含配置原文/secret。
            details: 可选的脱敏明细列表（如字段名、依赖标识）。
            retryable: 显式覆盖默认可重试分类；None 时沿用错误码默认分类。
            correlation_id: 调用方关联 ID；缺省生成新的十六进制 UUID。
        """
        self.correlation_id = correlation_id or uuid4().hex
        merged: list[ErrorDetail] = list(details or [])
        merged.append(ErrorDetail(type="correlation_id", message=self.correlation_id))
        super().__init__(code, message, merged, retryable)

    def to_problem(self) -> dict[str, object]:
        """输出 RFC 风格 problem 结构，并补上关联 ID。

        返回:
            dict[str, object]: 保留既有 code/message/retryable/details，
            另含 correlation_id 顶层字段（原 details 不被吞掉）。
        """
        problem = dict(super().to_problem())
        problem["correlation_id"] = self.correlation_id
        return problem


class SuspendedRelease(ReleaseError):
    """可恢复的发布暂停，沿用对外版本冲突协议。

    只有确认清单或其固定依赖处于暂停状态才构造该类型，不按异常消息匹配。
    """

    def __init__(self, *, correlation_id: str | None = None) -> None:
        """保留冻结错误码及追踪号，不携带清单或依赖标识。

        列表可以跳过暂停项，点查和写入仍须明确拒绝。
        """
        super().__init__(
            ErrorCode.VERSION_CONFLICT, "发布或依赖已暂停", correlation_id=correlation_id
        )


def unavailable_in_list(exc: DomainError) -> bool:
    """识别授权列表中允许按项隐去的发布和资源。

    版本漂移、检查点损坏和基础设施异常必须继续抛出，不能把整页故障当成空结果。
    """
    return isinstance(exc, SuspendedRelease) or exc.code in {
        ErrorCode.ACL_DENIED,
        ErrorCode.REVOKED,
        ErrorCode.APPROVAL_REQUIRED,
        ErrorCode.NODE_DISABLED,
    }
