"""代际核验、审批活检和主库活动指针。

目录持有文档锁并负责授权、保留期和原版状态。索引模块只在该事务内
检查投影、复核真实审批并切换同一原版唯一的活动绑定，不代签审批。
"""

from collections.abc import Callable
from time import monotonic
from uuid import UUID

from sqlalchemy import Connection, text

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.indexing.contracts import (
    DocumentScope,
    EmbeddingSpace,
    IndexGeneration,
    IndexOrigin,
)
from industrial_ai.knowledge.indexing.qdrant import QdrantProjection
from industrial_ai.knowledge.indexing.reconcile import reconcile
from industrial_ai.knowledge.indexing.repository import fetch
from industrial_ai.knowledge.indexing.service import Policy, require_policy
from industrial_ai.knowledge.indexing.writer import guard

type Approval = Callable[
    [Connection, IndexGeneration, EmbeddingSpace, UUID, UUID | None], UUID | None
]


class Publication:
    """供受信目录调用的代际发布端口。

    每个请求绑定当前真实操作主体。审批服务必须按代际、空间、来源和用途
    复核签核是否有效，不能让 API 调用方直接指定批准引用。
    """

    def __init__(
        self,
        *,
        actor: UUID,
        trace: UUID,
        approve: Approval,
        policy: Policy,
        target: QdrantProjection,
    ) -> None:
        """绑定当前审计身份、授权、审批及可见性核验端口。

        当前绑定的读取不触发重建，不自动回退至其他空间。
        """
        self._actor = actor
        self._trace = trace
        self._approve = approve
        self._policy = policy
        self._target = target

    def _proof(
        self,
        conn: Connection,
        generation: IndexGeneration,
        space: EmbeddingSpace,
        prior: UUID | None,
    ) -> UUID:
        """只接受审批服务在当前主库事务中返回的有效编号。

        读取已发布版本必须复核原签核，不能静默替换为新批准。
        """
        if generation.state != "VERIFIED":
            raise DomainError(ErrorCode.INDEX_NOT_READY, "索引核验未通过")
        receipt = self._approve(conn, generation, space, self._actor, prior)
        if not isinstance(receipt, UUID) or not receipt.int or prior not in (None, receipt):
            raise DomainError(ErrorCode.APPROVAL_REQUIRED, "缺少有效代际审批")
        return receipt

    def active(self, conn: Connection, scope: DocumentScope) -> tuple[UUID, UUID]:
        """在当前文档授权事务里读取已绑定且仍获批准的代际。

        任何代际核验失效都会阻断读取，即使派生库仍保留旧点。
        """
        binding = conn.execute(
            text("""
            SELECT generation_id,approval_id FROM generation_binding
            WHERE tenant_id=:tenant_id AND project_id=:project_id
              AND document_id=:document_id AND version_id=:version_id FOR SHARE
        """),
            scope.model_dump(),
        ).first()
        if binding is None:
            raise DomainError(ErrorCode.INDEX_NOT_READY, "原版没有已激活代际")
        generation, space = fetch(conn, scope, binding.generation_id)
        origin = IndexOrigin(**scope.model_dump(), chunk_set_id=generation.chunk_set_id)
        require_policy(self._policy, conn, origin, self._actor, space, "read")
        return generation.generation_id, self._proof(conn, generation, space, binding.approval_id)

    def activate(
        self, conn: Connection, scope: DocumentScope, generation_id: UUID, prior: UUID | None
    ) -> tuple[UUID, UUID]:
        """在目录持锁期间重新核验目标并按旧指针比较交换。

        先核验批准再读取远端，提交前复核同一审批。超时、漂移、旧任务迟到
        或审批失效均中止事务，不能提前撤下仍可合法访问的前一代。
        """
        deadline = monotonic() + 60

        def check() -> None:
            """限制发布事务内的全量复查时间。

            到期禁止带着部分结果继续切换。
            """
            if monotonic() >= deadline:
                raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "发布核验超时")

        params = scope.model_dump()
        current = conn.execute(
            text("""
            SELECT b.generation_id,b.revision,g.build_order FROM generation_binding b
            JOIN index_generation g ON g.id=b.generation_id
            WHERE b.tenant_id=:tenant_id AND b.project_id=:project_id
              AND b.document_id=:document_id AND b.version_id=:version_id FOR UPDATE OF b
        """),
            params,
        ).first()
        if (current.generation_id if current is not None else None) != prior:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "原版绑定已变更")
        guard(conn, generation_id)
        generation, space = fetch(conn, scope, generation_id, lock=True)
        if current is not None and current.build_order >= generation.build_order:
            raise DomainError(ErrorCode.STALE_FENCE, "不能用较早的构建覆盖当前代际")
        origin = IndexOrigin(**params, chunk_set_id=generation.chunk_set_id)
        require_policy(self._policy, conn, origin, self._actor, space, "verify")
        approval = self._proof(conn, generation, space, None)
        report = reconcile(conn, generation, space, self._target, check)
        if not report.passed:
            raise DomainError(ErrorCode.INDEX_NOT_READY, "目标与已核验代际不一致")
        require_policy(self._policy, conn, origin, self._actor, space, "verify")
        self._proof(conn, generation, space, approval)
        check()
        params.update(target=generation_id, approval=approval, actor=self._actor, trace=self._trace)
        if current is None:
            saved = conn.scalar(
                text("""
                INSERT INTO generation_binding(tenant_id,project_id,document_id,version_id,
                    generation_id,approval_id,actor_id,trace_id)
                VALUES(:tenant_id,:project_id,:document_id,:version_id,
                    :target,:approval,:actor,:trace)
                ON CONFLICT DO NOTHING RETURNING generation_id
            """),
                params,
            )
        else:
            saved = conn.scalar(
                text("""
                UPDATE generation_binding SET generation_id=:target,approval_id=:approval,
                    actor_id=:actor,trace_id=:trace,revision=revision+1
                WHERE tenant_id=:tenant_id AND project_id=:project_id AND document_id=:document_id
                  AND version_id=:version_id AND generation_id=:prior AND revision=:revision
                RETURNING generation_id
            """),
                dict(**params, prior=prior, revision=current.revision),
            )
        if saved != generation_id:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "代际切换发生冲突")
        return generation_id, approval
