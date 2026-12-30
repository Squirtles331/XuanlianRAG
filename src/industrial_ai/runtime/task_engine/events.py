"""M09 根运行事件的授权读取和一致性快照。

每次查询只读一个持久事件并结束事务，不在等待客户端时持有数据库连接。
所有历史数据沿用 TaskService 的项目、所有者、发布和输入输出授权校验。
"""

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, RowMapping, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.contracts import Action, Principal
from industrial_ai.runtime.task_engine.contracts import TERMINAL, RunStatus, StepStatus
from industrial_ai.runtime.task_engine.service import TaskService, _view

type _Data = dict[str, Any]

_HUMAN = frozenset({"human.waiting", "human.decision"})
_TYPES = _HUMAN | {
    "run.state",
    "step.state",
    "child.linked",
    "artifact.ready",
    "usage.updated",
    "error",
}


@dataclass(frozen=True)
class Cursor:
    """客户端可持有的根运行及最近消费的序号。

    只有服务端查询到的连续记录可以推进事件游标。
    """

    root: UUID
    seq: int

    def __str__(self) -> str:
        """序列化为 SSE 与快照共用的稳定标识。

        仅包含根运行 UUID 和十进制序号。
        """
        return f"{self.root}:{self.seq}"


def parse_cursor(value: str | None) -> Cursor | None:
    """严格解析 Last-Event-ID，拒绝别名、歧义输入和数值溢出。

    不传游标表示从首条事件开始；零只代表尚未消费的快照起点。
    """
    if value is None:
        return None
    if not re.fullmatch(r"[0-9a-f-]{36}:(?:0|[1-9][0-9]{0,18})", value):
        raise ValueError("游标格式无效")
    root, seq = value.split(":")
    cursor = Cursor(UUID(root), int(seq))
    if str(cursor) != value or cursor.seq > 2**63 - 1:
        raise ValueError("游标范围无效")
    return cursor


@dataclass(frozen=True)
class EventBatch:
    """一次授权查询允许发出的单条事件。

    无事件时 kind 为空，由传输层定时复查。重置提示和末尾终态都会结束流。
    """

    cursor: Cursor
    kind: str | None
    data: _Data
    finished: bool


def _unique(pairs: list[tuple[str, Any]]) -> _Data:
    """拒绝存储文本内有歧义的重复键。

    避免两种 JSON 解析方式对同一状态给出不同解释。
    """
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("事件字段重复")
    return obj


def public_data(kind: str, raw: str) -> _Data:
    """从已登记的事件中提取明确可展示的状态字段。

    即使历史数据含额外字段，也不回显输入、模型内容、签字人、决定、凭据或待办主体。
    仅允许持久化类型进入根运行序列，临时增量不能占用事件游标。
    """
    if kind not in _TYPES or not isinstance(raw, str):
        raise ValueError("不支持的事件")
    try:
        data = json.loads(raw, object_pairs_hook=_unique)
    except RecursionError:
        raise ValueError("事件层级过深") from None
    if not isinstance(data, dict):
        raise ValueError("事件格式错误")
    version = data.get("row_version")
    if type(version) is not int or not 1 <= version < 2**63:
        raise ValueError("事件版本错误")
    if not isinstance(data.get("status"), str):
        raise ValueError("缺少事件状态")
    status = StepStatus if kind == "step.state" else RunStatus
    error = data.get("error_code")
    result: _Data = {
        "status": status(data["status"]).value,
        "row_version": version,
        "error_code": ErrorCode(error).value if error is not None else None,
    }
    if kind in _HUMAN:
        result["action_id"] = str(UUID(str(data.get("action_id"))))
    if kind == "step.state":
        result["step_id"] = str(UUID(str(data.get("step_id"))))
        if data.get("attempt_id") is not None:
            result["attempt_id"] = str(UUID(str(data["attempt_id"])))
    return result


def _verify_links(
    service: TaskService, conn: Connection, tenant: UUID, run: UUID, data: _Data
) -> None:
    """仅允许公开与当前租户及运行相连的步骤、尝试和待办标识。

    不能把历史事件中的 UUID 当作授权证明。缺失或指向其他运行的关联拒绝传播。
    """
    params = {"tenant": tenant, "run": run}
    if "step_id" in data:
        step = UUID(data["step_id"])
        attempt = UUID(data["attempt_id"]) if "attempt_id" in data else None
        allowed = conn.scalar(
            text(
                "SELECT 1 FROM step_run s WHERE s.tenant_id=:tenant AND s.run_id=:run "
                "AND s.id=:step AND (CAST(:attempt AS uuid) IS NULL OR EXISTS ("
                "SELECT 1 FROM step_attempt a WHERE a.tenant_id=s.tenant_id "
                "AND a.step_id=s.id AND a.id=:attempt))"
            ),
            {**params, "step": step, "attempt": attempt},
        )
    elif "action_id" in data:
        # 待办的对象可以独立于任务输入被撤权。即使历史事件只有 action_id，
        # 重放这个引用前也要复核当前读取权限，且只让相应角色看到待办标识。
        subject = (
            conn.execute(
                text(
                    "SELECT subject_ref,subject_version,required_role FROM human_action_request "
                    "WHERE tenant_id=:tenant AND run_id=:run AND id=:action FOR SHARE"
                ),
                {**params, "action": UUID(data["action_id"])},
            )
            .mappings()
            .first()
        )
        if subject is None:
            raise DomainError(ErrorCode.ACL_DENIED, "事件关联不可访问")
        service._access.authorize(
            conn, UUID(subject["subject_ref"]), Action.READ, str(subject["subject_version"])
        )
        if subject["required_role"] not in service._access.principal.roles:
            data.pop("action_id")
        return
    else:
        return
    if not allowed:
        raise DomainError(ErrorCode.ACL_DENIED, "事件关联不可访问")


def _envelope(
    service: TaskService, conn: Connection, run: _Data, row: RowMapping, cursor: Cursor
) -> _Data:
    """用已授权的运行补齐事件信封并检查正文的有限枚举。

    身份、租户、任务和发布版本不能由历史 JSON 自行声明。所有时间统一为 UTC。
    """
    if row["event_version"] != "1":
        raise ValueError("事件版本不受支持")
    data = public_data(row["event_type"], row["body"])
    _verify_links(service, conn, run["tenant_id"], run["id"], data)
    return {
        "event_id": str(cursor),
        "seq": cursor.seq,
        "event_version": "1",
        "type": row["event_type"],
        "root_run_id": str(cursor.root),
        "run_id": str(run["id"]),
        "task_id": str(run["task_id"]),
        "parent_run_id": str(run["parent_run_id"]) if run["parent_run_id"] else None,
        "step_id": data.pop("step_id", None),
        "attempt_id": data.pop("attempt_id", None),
        "agent_release_id": str(run["release_id"]),
        "trace_id": str(UUID(row["trace_id"])),
        "occurred_at": row["occurred_at"].astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "data": data,
    }


class EventReader:
    """一次流或快照专用的授权读取器。

    每批从服务端重新解析凭据。即使令牌解析器随后换成了其他合法主体，
    也禁止将同一条连接转给新的项目、角色或权限版本。
    """

    def __init__(self, factory: Callable[[], TaskService], run_id: UUID) -> None:
        """记录服务端请求工厂与目标运行。

        不缓存数据库会话、已授权的数据或旧的允许结果。
        """
        self._factory = factory
        self._run = run_id
        self._identity: tuple[Principal, UUID] | None = None

    @contextmanager
    def _read(self, operation: str) -> Iterator[tuple[TaskService, Connection, _Data, Cursor]]:
        """在同一个授权事务中取得运行投影和根序列最新位置。

        写事件时持有根运行排他锁，读时持有对应共享锁，避免快照和游标错位。
        """
        service = self._factory()
        with service._transaction(operation, Action.READ, self._run) as conn:
            identity = (service._access.principal, service._project)
            if self._identity is not None and self._identity != identity:
                raise DomainError(ErrorCode.REVOKED, "订阅主体或权限已变化")
            self._identity = identity
            run = service._load(conn, self._run)
            service._snapshot(conn, run)
            root = run["root_run_id"]
            if root != self._run:
                parent = service._load(conn, root)
                service._snapshot(conn, parent)
                if parent["root_run_id"] != root:
                    raise DomainError(ErrorCode.ACL_DENIED, "不允许访问该事件序列")
            high = conn.scalar(
                text(
                    "SELECT COALESCE(max(seq),0) FROM task_event WHERE tenant_id=:tenant "
                    "AND root_run_id=:root"
                ),
                {"tenant": run["tenant_id"], "root": root},
            )
            yield service, conn, run, Cursor(root, high)

    def snapshot(self) -> _Data:
        """返回当前有权看到的运行摘要和可恢复的事件游标。

        不下发内部检查点、输入输出引用或其他受限数据。
        """
        with self._read("task.snapshot") as (_, _, run, high):
            view = _view(run)
            if view["error_code"] is not None:
                view["error_code"] = ErrorCode(view["error_code"]).value
            return {"run": view, "cursor": str(high)}

    def read(self, after: Cursor | None) -> EventBatch:
        """最多读取下一条连续事件；对过旧的游标给出重置提示。

        越界和跨序列游标在完成授权后才会被拒绝，避免通过错误类型探测运行。
        若历史保留窗口移动或出现中间缺口，客户端必须先获取快照。
        """
        with self._read("task.events") as (service, conn, run, high):
            after = after or Cursor(high.root, 0)
            if after.root != high.root or after.seq > high.seq:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "游标与授权的事件序列不一致")
            terminal = RunStatus(run["status"]) in TERMINAL
            if after == high:
                return EventBatch(high, None, {}, terminal)
            # 一次只加载一条数据，限制单条正文大小。客户端阻塞时既不再预读，
            # 也不占用数据库连接或把下一条已授权事件留到撤权之后发送。
            row = (
                conn.execute(
                    text(
                        "SELECT seq,event_type,event_version,run_id,trace_id,occurred_at,"
                        "CASE WHEN octet_length(sanitized_data)<=16384 "
                        "THEN sanitized_data END AS body "
                        "FROM task_event WHERE tenant_id=:tenant AND root_run_id=:root "
                        "AND seq>:after ORDER BY seq LIMIT 1"
                    ),
                    {"tenant": run["tenant_id"], "root": high.root, "after": after.seq},
                )
                .mappings()
                .first()
            )
            if row is None or row["seq"] != after.seq + 1:
                return EventBatch(
                    high,
                    "reset.required",
                    {
                        "code": "RESET_REQUIRED",
                        "cursor": str(high),
                        "snapshot_url": f"/api/v1/runs/{self._run}/snapshot",
                    },
                    True,
                )
            if row["run_id"] != self._run:
                run = service._load(conn, row["run_id"])
                if run["root_run_id"] != high.root:
                    raise DomainError(ErrorCode.ACL_DENIED, "事件不属于该运行")
                service._snapshot(conn, run)
            cursor = Cursor(high.root, row["seq"])
            return EventBatch(
                cursor,
                row["event_type"],
                _envelope(service, conn, run, row, cursor),
                terminal and cursor == high,
            )
