"""只保存按指名成员共享的业务引用，冲突独立保留。

共享权限、内容结构和有效期在每次消费前复核。
"""

from collections.abc import Callable
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field
from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.delegation import issued, lock_head
from industrial_ai.runtime.collaboration.plans import Authority, PlanRevision, Purpose
from industrial_ai.runtime.collaboration.store import _SCOPE, Plans
from industrial_ai.runtime.workflow_definition.contracts import Contract


class BlackboardEntry(Contract):
    """显式可读委派清单和受控结论。

    仅允许结构化内容引用，私有上下文和提示词不能成为共享种类。
    """

    command: UUID
    key: Purpose
    version: int = Field(strict=True, ge=1, le=128)
    writer: UUID
    readers: frozenset[UUID] = Field(min_length=1, max_length=12)
    kind: Literal["summary", "fact", "result"]
    content_ref: UUID
    evidence_refs: tuple[UUID, ...] = Field(min_length=1, max_length=32)
    expiry: AwareDatetime


class Publication(Contract):
    """冲突候选与正式项共存，用状态区别。

    冲突必须另作决定，不能在读取时自动合并。
    """

    entry: BlackboardEntry
    conflict: bool


class Blackboard:
    """授权端核对调用方对应的子运行、投递租约及所有被共享引用。

    重规划后，读取还须验证原结论没有被撤销或失效。
    """

    def __init__(
        self,
        plans: Plans,
        verify: Callable[[Connection, Authority, PlanRevision, BlackboardEntry, UUID, bool], bool],
    ) -> None:
        """每次访问执行实时授权。

        最后两项传入当前委派号以及是否写入，端口须结合可信身份复核。
        """
        self.plans = plans
        self.verify = verify

    def _require(
        self,
        conn: Connection,
        auth: Authority,
        rev: PlanRevision,
        entry: BlackboardEntry,
        actor: UUID,
        write: bool,
    ) -> None:
        """检查显式成员、权限、期限和引用。

        即使同一计划内，也不能自行选择其他子任务身份。
        """
        if (
            (entry.writer != actor if write else actor not in entry.readers)
            or not conn.execute(text("SELECT clock_timestamp()")).scalar_one()
            < entry.expiry
            <= auth.deadline
            or self.verify(conn, auth, rev, entry, actor, write) is not True
            or conn.execute(text("SELECT clock_timestamp()")).scalar_one() >= entry.expiry
        ):
            raise DomainError(ErrorCode.DELEGATION_DENIED, "共享项不可访问")

    def write(
        self, conn: Connection, auth: Authority, rev: PlanRevision, entry: BlackboardEntry
    ) -> Publication:
        """命令去重后执行期望版本加一的 CAS。

        不同命令竞争同版本时保留候选，并以正常返回使调用方可以提交候选。
        """
        # 拷贝更新可能绕过字段校验。私有记忆和缺失证据的结果不得进入共享端口。
        entry = BlackboardEntry.model_validate(entry)
        params = lock_head(self.plans, conn, auth, rev)
        self._require(conn, auth, rev, entry, entry.writer, True)
        if entry.writer not in issued(conn, params) or not entry.readers <= {
            i.item_id for i in rev.plan.items
        }:
            raise DomainError(ErrorCode.DELEGATION_DENIED, "共享成员不属于计划")
        params.update(command=entry.command, key=entry.key)
        row = conn.execute(
            text(f"SELECT body,conflict FROM blackboard_entry WHERE {_SCOPE} AND command=:command"),
            params,
        ).one_or_none()
        if row:
            if BlackboardEntry.model_validate(row.body) != entry:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "共享命令不一致")
            return Publication(entry=entry, conflict=row.conflict)
        total, current = conn.execute(
            text(f"""
          SELECT count(*),coalesce(max(version) FILTER (WHERE entry_key=:key AND NOT conflict),0)
          FROM blackboard_entry WHERE {_SCOPE}
        """),
            params,
        ).one()
        if total >= 128 or entry.version > current + 1:
            raise DomainError(ErrorCode.PLAN_LIMIT, "共享项超限或版本跳跃")
        conflict = entry.version != current + 1
        if current:
            # 新写者也必须有权访问原结论。禁止借重名键把无权读取的结果替掉。
            old = conn.execute(
                text(
                    f"SELECT body FROM blackboard_entry WHERE {_SCOPE} "
                    "AND entry_key=:key AND version=:v AND NOT conflict"
                ),
                {**params, "v": current},
            ).scalar_one()
            previous = BlackboardEntry.model_validate(old)
            # 同一作者也可能已经失去旧版的证据或内容访问权。对其复查原写入权限，
            # 不额外授予读取权限。其他写者仍须是旧版指定的读者。
            self._require(conn, auth, rev, previous, entry.writer, previous.writer == entry.writer)
            if previous.kind != entry.kind:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "共享项类型不一致")
        self._require(conn, auth, rev, entry, entry.writer, True)
        conn.execute(
            text("""
          INSERT INTO blackboard_entry(tenant_id,project_id,plan_id,revision,writer,command,
            entry_key,version,conflict,body,trace_id)
          VALUES (:tenant,:project,:plan,:rev,:writer,:command,:key,
                  :version,:conflict,CAST(:body AS jsonb),:trace)
        """),
            {
                **params,
                "rev": rev.plan.revision,
                "writer": entry.writer,
                "version": entry.version,
                "conflict": conflict,
                "body": entry.model_dump_json(),
            },
        )
        return Publication(entry=entry, conflict=conflict)

    def read(
        self, conn: Connection, auth: Authority, rev: PlanRevision, actor: UUID, key: str
    ) -> BlackboardEntry:
        """只读取最新无冲突版本，失效后禁止回退旧项。

        不能利用不同错误信息枚举对象存在性。
        """
        params = self.plans.head(conn, auth, rev)
        data = conn.execute(
            text(f"""
           SELECT body FROM blackboard_entry WHERE {_SCOPE} AND entry_key=:key
           AND NOT conflict ORDER BY version DESC LIMIT 1
        """),
            {**params, "key": key},
        ).scalar_one_or_none()
        if not data or actor not in issued(conn, params):
            raise DomainError(ErrorCode.DELEGATION_DENIED, "共享项不可访问")
        entry = BlackboardEntry.model_validate(data)
        self._require(conn, auth, rev, entry, actor, False)
        return entry
