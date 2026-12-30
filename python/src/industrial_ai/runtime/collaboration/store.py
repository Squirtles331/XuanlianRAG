"""只保存当前计划和修订，不写任务运行状态。

M09 调用者在外部开启短事务，持有运行租约并核对当前授权。
"""

from collections.abc import Callable
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.runtime.collaboration.plans import Authority, PlanRevision

_SCOPE = "tenant_id=:tenant AND project_id=:project AND plan_id=:plan"


def scope(auth: Authority, plan: UUID) -> dict[str, Any]:
    """将业务对象定位绑定到当前父运行和受信租户。

    授权端必须解析 M09 当前身份和工作权，不接受用户自报。
    """
    return dict(
        tenant=auth.scope.tenant_id,
        project=auth.scope.project_id,
        plan=plan,
        owner=auth.scope.principal_id,
        root=auth.root_run,
        parent=auth.parent_run,
        release=auth.master_release,
        trace=auth.trace_id,
        occ=auth.occurrence_id,
    )


class Plans:
    """在调用方事务内登记已编译并核准的精确计划。

    受信端口复查发布、决定、IR 指纹、父租约和发布允许的资源上限。
    """

    def __init__(self, check: Callable[[Connection, Authority, PlanRevision], bool]) -> None:
        """绑定当前已登记编译和授权核对端。

        没有实时检查不能放行后续调度。
        """
        self.check = check

    def require(self, conn: Connection, auth: Authority, rev: PlanRevision) -> dict[str, Any]:
        """核准目标租户及完整计划，版本失配时拒绝访问。

        通过身份复核才能读取有关修订。
        """
        if (
            not conn.in_transaction()
            or rev.authority_hash != auth.fingerprint()
            or self.check(conn, auth, rev) is not True
        ):
            raise DomainError(ErrorCode.DELEGATION_DENIED, "协同授权未通过")
        return scope(auth, rev.plan.plan_id)

    def head(self, conn: Connection, auth: Authority, rev: PlanRevision) -> dict[str, Any]:
        """在事务中锁住当前计划，旧修订不得继续委派。

        子运行状态不从计划表推断。
        """
        params = self.require(conn, auth, rev)
        current = conn.execute(
            text(f"""
            SELECT r.digest FROM collaboration_plan p JOIN plan_revision r
            USING(tenant_id,project_id,plan_id,revision)
            WHERE {_SCOPE} AND parent_run=:parent AND occurrence_id=:occ
              AND owner_id=:owner AND release_id=:release AND root_run=:root FOR SHARE OF p
        """),
            params,
        ).scalar_one_or_none()
        if current != rev.checksum:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "协同修订已失效")
        return params

    def restore(self, conn: Connection, auth: Authority, checksum: str) -> PlanRevision:
        """按 M09 父检查点中的固定摘要恢复协同计划。

        工作进程重启时只需当前身份、外层发生号和已登记摘要。重规划后的旧通知
        不得自动切换到新版本，调度仍在执行前锁定计划头并核验实时工作权。
        """
        if not conn.in_transaction():
            raise DomainError(ErrorCode.STALE_FENCE, "恢复协同计划需要父运行事务")
        # 先用发生号对应的唯一约束定位计划。读取时不锁计划头，避免多个唤醒
        # 同时持共享锁并在委派时互相等待升级。实际派发仍由 lock_head 串行化。
        row = conn.execute(
            text("""
                SELECT p.plan_id,p.revision,r.digest,r.ir_hash,r.body
                  FROM collaboration_plan p JOIN plan_revision r
                 USING(tenant_id,project_id,plan_id,revision)
                 WHERE p.tenant_id=:tenant AND p.project_id=:project
                   AND p.root_run=:root AND p.parent_run=:parent AND p.occurrence_id=:occ
                   AND p.owner_id=:owner AND p.release_id=:release AND r.digest=:checksum
            """),
            dict(
                tenant=auth.scope.tenant_id,
                project=auth.scope.project_id,
                root=auth.root_run,
                parent=auth.parent_run,
                occ=auth.occurrence_id,
                owner=auth.scope.principal_id,
                release=auth.master_release,
                checksum=checksum,
            ),
        ).one_or_none()
        if row is None or row.digest != checksum:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "协同检查点已失效")
        try:
            rev = PlanRevision.model_validate(row.body)
        except ValidationError:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "协同计划快照损坏") from None
        if (
            rev.plan.plan_id != row.plan_id
            or rev.plan.revision != row.revision
            or rev.ir_hash != row.ir_hash
            or rev.checksum != checksum
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "协同快照与登记信息不一致")
        self.require(conn, auth, rev)
        return rev

    def create(self, conn: Connection, auth: Authority, rev: PlanRevision) -> None:
        """一处外层节点只能首次登记一个计划，重复登记要求完全同一摘要。

        重规划走专门的后缀调整接口。
        """
        params = self.require(conn, auth, rev)
        if rev.plan.revision != 1:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "首版计划版本无效")
        created = conn.execute(
            text("""
            INSERT INTO collaboration_plan
                (tenant_id,project_id,plan_id,root_run,parent_run,occurrence_id,
                owner_id,release_id,revision,trace_id)
            VALUES (:tenant,:project,:plan,:root,:parent,:occ,:owner,:release,1,:trace)
            ON CONFLICT DO NOTHING RETURNING plan_id
        """),
            params,
        ).scalar_one_or_none()
        if created:
            self._append(conn, params, rev)
        else:
            self.head(conn, auth, rev)

    def _append(self, conn: Connection, params: dict[str, Any], rev: PlanRevision) -> None:
        """只追加新版本，保存规范的局部 IR 指纹。

        内容仅含引用和限额，不保存模型思维或客户正文。
        """
        conn.execute(
            text("""
            INSERT INTO plan_revision(
                tenant_id,project_id,plan_id,revision,digest,ir_hash,body,trace_id)
            VALUES (:tenant,:project,:plan,:rev,:hash,:ir,CAST(:body AS jsonb),:trace)
        """),
            {
                **params,
                "rev": rev.plan.revision,
                "hash": rev.checksum,
                "ir": rev.ir_hash,
                "body": rev.model_dump_json(),
            },
        )
