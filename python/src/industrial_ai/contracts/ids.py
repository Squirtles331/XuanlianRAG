"""公共 ID 与 trace 标识生成工具。

约束（specs/contracts/06）：主键 UUID；trace_id 贯穿全链路日志与事件。
生成器集中在此，禁止业务代码自行拼装 ID 格式。
"""

from uuid import UUID, uuid4


def new_id() -> UUID:
    """生成实体主键 UUID（v4，随机）。

    返回: UUID。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    return uuid4()


def new_trace_id() -> str:
    """生成 32 位十六进制 trace_id（W3C trace-id 兼容格式）。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    return uuid4().hex


def new_command_id() -> str:
    """生成内部命令唯一 ID（CommandEnvelope.command_id）。

    返回: str。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    return uuid4().hex


def is_uuid(value: str) -> bool:
    """校验字符串是否为合法 UUID（入口边界校验用）。

    参数: value: str。 返回: bool。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    try:
        UUID(value)
    except ValueError:
        return False
    return True
