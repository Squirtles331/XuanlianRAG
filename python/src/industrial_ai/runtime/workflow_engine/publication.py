"""把固定图 N19 派发接入 M24 审核及 M25 文件登记。

对象渲染和上传发生在 M09 最终事务之外。只有持权的任务提交能同时写入
成果登记和运行回执，失败重试继续使用原派发的同一命令号。
"""

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.artifact.delivery import Delivery as Artifacts
from industrial_ai.engines.artifact.delivery import Publication
from industrial_ai.engines.artifact.render import Format
from industrial_ai.engines.writing.material import MaterialIR, Reference
from industrial_ai.runtime.task_engine.leases import Output
from industrial_ai.runtime.workflow_definition.catalog import NodeCatalog
from industrial_ai.runtime.workflow_definition.compiler import CompiledIR
from industrial_ai.runtime.workflow_definition.contracts import Contract
from industrial_ai.runtime.workflow_engine.delivery import Delivery, Handover, deliver_dispatch
from industrial_ai.runtime.workflow_engine.driver import Proposal, resolve_service


class PublicationDispatch(Contract):
    """已由任务端登记的正式出件命令。

    命令号同时作为受控对象和最终成果的定位符，每个逻辑步骤只能分配一次。
    不接受来自 HTTP、通知或模型的自报工作权。
    """

    actor_id: UUID
    draft_id: UUID
    command_id: UUID
    request: Delivery


type ReadPublication = Callable[
    [Connection, UUID, UUID], tuple[CompiledIR, Proposal, PublicationDispatch]
]


@dataclass(frozen=True, slots=True)
class PreparedHandover:
    """提供 M09 需要的输出引用和同事务登记端口。

    仅准备好候选对象，不代表签核有效或任务已经成功。
    """

    run_id: UUID
    output: Output
    commit: Callable[[Connection], Handover]

    def record(self, conn: Connection, run_id: UUID, ref: UUID, digest: str) -> None:
        """匹配 M09 的输出登记回调，在父运行事务内完成最终复核。

        调用方继续负责最终租约栅栏，任何异常应回滚整个事务。
        """
        if (run_id, ref, digest) != (self.run_id, self.output.ref, self.output.digest):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "任务回执与候选文件不一致")
        self.commit(conn)


def prepare_handover(
    artifacts: Artifacts,
    run_id: UUID,
    step_id: UUID,
    *,
    catalog: NodeCatalog,
    read: ReadPublication,
) -> PreparedHandover:
    """按真实派发准备文件并返回短事务登记操作。

    read 必须用当前主体在原连接复查 M09 工作权、取消、用途、固定发布及原始派发。
    M24 决定和 M25 文件摘要均从真实服务读取，不由调用方另行填写。
    """
    # 先从持权检查点取得准确的草稿和命令号，避免按最新材料猜测发布对象。
    with artifacts.engine.begin() as conn:
        graph, proposal, stored = read(conn, run_id, step_id)
        job = PublicationDispatch.model_validate(stored)
        target = job.request
        principal = artifacts.access.principal
        if (
            target.tenant_id != principal.tenant_id
            or target.project_id != artifacts.store.project
            or job.actor_id != principal.principal_id
            or target.run_id != run_id
            or target.step_id != step_id
            or not all(
                x.int
                for x in (
                    run_id,
                    step_id,
                    job.actor_id,
                    job.draft_id,
                    job.command_id,
                    target.material_id,
                    target.report_id,
                    target.proof_id,
                )
            )
            or job.command_id == job.draft_id
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "发布命令与运行身份不符")
        ir = CompiledIR.model_validate(graph)
        batch = Proposal.model_validate(proposal)
        node, item = resolve_service(catalog, ir, batch, target.node_id, run_id, "artifact")
        if (
            ir.fingerprint() != target.ir_digest
            or item.values != {"material": str(target.material_id)}
            or node.config != {"mode": "formal", "format": target.format}
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "正式出件与初始派发不一致")
        batch_key = batch.key()

    def reload(current: Connection, run: UUID, step: UUID) -> tuple[CompiledIR, Proposal, Delivery]:
        """隔离对象准备和登记之间再次读取已有绑定。

        身份、派发、签核、草稿或命令号变化均不能继续使用旧候选。
        """
        if current.engine is not artifacts.engine or not current.in_transaction():
            raise DomainError(ErrorCode.STALE_FENCE, "成果回传缺少同库运行事务")
        graph, batch, stored = read(current, run, step)
        if PublicationDispatch.model_validate(stored) != job or batch.key() != batch_key:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "出件派发已更新")
        return graph, batch, target

    def source(current: Connection, doc: MaterialIR, fmt: Format) -> None:
        """在上传正式候选前核对原图和草稿对应的权威版本。

        同一材料的其他版式或相同字节的不同材料都不能替换。
        """
        graph, batch, _ = reload(current, run_id, step_id)
        _, item = resolve_service(catalog, graph, batch, target.node_id, run_id, "artifact")
        if (
            item.values != {"material": str(target.material_id)}
            or doc.material_id != target.material_id
            or doc.digest() != target.material_digest
            or fmt != target.format
        ):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "草稿不属于派发指定的材料版本")

    approval = Publication(
        report_id=target.report_id,
        proof=Reference(ref=target.proof_id, digest_hex=target.proof_digest),
    )
    prepared = artifacts.prepare_publication(
        job.draft_id, approval, job.command_id, check_source=source
    )
    output = Output(ref=prepared.id, digest=prepared.content_hash)

    def require(current: Connection, request: Delivery) -> str:
        """由 M24 按独立决定原件和登记行复核审批。

        工作流自身的人工节点通过状态不作为正式签核依据。
        """
        return artifacts.gate.require(current, prepared.document, request.report_id, approval.proof)

    def register(current: Connection, request: Delivery, signature: str, key: str) -> Handover:
        """注册真实文件并映射 M25 版本到 N19。

        当前关系表以正式成果主键同时标识发布行，禁止借草稿编号回传。
        """
        manifest = prepared.register(current)
        if (
            not manifest.formal
            or manifest.id != job.command_id
            or manifest.format != request.format
            or manifest.material_id != request.material_id
            or manifest.revision != prepared.document.revision
            or manifest.content_hash != output.digest
        ):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "登记回执与候选成果不一致")
        return Handover(
            command_digest=key,
            decision_digest=signature,
            publication_id=manifest.id,
            artifact_id=manifest.id,
            file_digest=manifest.content_hash,
            mode="formal",
        )

    def commit(current: Connection) -> Handover:
        """在父事务中复查工作权、中央审批和已生成候选。

        不重新渲染、上传或启动另一个提交事务。
        """
        return deliver_dispatch(
            current, target, catalog=catalog, read=reload, require=require, register=register
        )

    return PreparedHandover(run_id, output, commit)
