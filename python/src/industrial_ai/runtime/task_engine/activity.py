"""M09 在当前事务中读取本人的近期任务。

只读 task_run 和权威检查点，不建立工作台缓存或额外运行状态。
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.contracts import Action
from industrial_ai.runtime.task_engine.service import _RUN, TaskService

if TYPE_CHECKING:
    from industrial_ai.platform.security.pg_access import PgAccess


@dataclass(frozen=True, slots=True)
class Activity:
    """可定位到具体运行版本的最小任务投影。

    只用于导航，操作时必须由 M09 再次核权并核对版本。
    """

    kind: Literal["task", "pending", "exception"]
    task: UUID
    run: UUID
    revision: int


def _activity(row: dict[str, Any]) -> Activity:
    """根据 M09 的实际运行状态判断快捷项类别。

    有待确认的任务和需要对账的异常需直接定位到对应运行。
    """
    kind: Literal["task", "pending", "exception"] = "task"
    if row["status"] == "waiting_human":
        kind = "pending"
    elif row["status"] in {"failed", "partial_succeeded", "waiting_reconciliation"}:
        kind = "exception"
    return Activity(kind, row["task_id"], row["id"], row["row_version"])


@dataclass(frozen=True, slots=True)
class RecentRuns:
    """通过 M09 已授权的检查点和注册表读取近期任务。

    调用方复用同一个请求和连接，避免在读取中切换主体或 project。
    """

    tasks: TaskService

    @contextmanager
    def transaction(self, operation: str, ref: UUID, action: Action) -> Iterator[Connection]:
        """复用任务服务的项目授权、超时和审计。

        反馈等操作保留自身的操作名和权限要求，不会降格为一般查询。
        """
        with self.tasks._transaction(operation, action, ref) as conn:
            yield conn

    def _allowed(self, conn: Connection, row: dict[str, Any]) -> bool:
        """核对当前发布、输入和已产生输出的实时权限。

        失去访问权的任务逐条过滤，检查点损坏与数据库故障不能隐藏。
        """
        try:
            self.tasks._snapshot(conn, row)
        except DomainError as exc:
            if exc.code not in {
                ErrorCode.ACL_DENIED,
                ErrorCode.REVOKED,
                ErrorCode.APPROVAL_REQUIRED,
                ErrorCode.NODE_DISABLED,
            }:
                raise
            self.tasks._access.audit(
                conn, "task.filter", row["id"], allowed=False, reason=exc.code.value
            )
            return False
        return True

    def recent(self, conn: Connection, access: "PgAccess", limit: int) -> Iterator[Activity]:
        """只选每项任务的最新根运行，以更新时间和编号稳定排序。

        先过滤租户和所有人，再限量读取并逐条核权。被撤权项不向更早的历史无限回填。
        """
        if access is not self.tasks._access:
            raise DomainError(ErrorCode.ACL_DENIED, "任务读取主体不一致")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "任务窗口无效")
        statement = text(
            _RUN + "AND r.parent_run_id IS NULL AND NOT EXISTS ("
            "SELECT 1 FROM task_run newer WHERE newer.tenant_id=r.tenant_id "
            "AND newer.task_id=r.task_id AND newer.parent_run_id IS NULL AND newer.retry_of=r.id"
            ") ORDER BY r.updated_at DESC,r.id DESC LIMIT :size"
        )
        for row in conn.execute(statement, {**self.tasks._scope, "size": limit}).mappings():
            data = dict(row)
            if self._allowed(conn, data):
                yield _activity(data)

    def visible(self, conn: Connection, access: "PgAccess", item: Activity) -> bool:
        """交付前持锁复核所选运行，过滤新出现的重试和版本变化。

        不用旧版本状态拼接新运行，也不能回退到失败的上一次任务。
        """
        if access is not self.tasks._access:
            raise DomainError(ErrorCode.ACL_DENIED, "任务读取主体不一致")
        row = self.tasks._load(conn, item.run)
        if row["parent_run_id"] is not None or _activity(row) != item:
            return False
        if conn.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM task_run WHERE tenant_id=:tenant "
                "AND task_id=:task AND parent_run_id IS NULL AND retry_of=:old)"
            ),
            {**self.tasks._scope, "task": item.task, "old": item.run},
        ):
            return False
        return self._allowed(conn, row)
