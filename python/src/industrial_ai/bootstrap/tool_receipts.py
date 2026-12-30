"""将 M09 运行回执绑定到 M20 的工具调用端口。

由组合根提供已验签身份、原意图、租约及独立额度授权。工具不直接读取运行表。
"""

from collections.abc import Callable

from sqlalchemy import Connection

from industrial_ai.capabilities.tools.contracts import EffectReceipt, ToolCall, fingerprint
from industrial_ai.capabilities.tools.invocation import RuntimeReceipt
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.pg_access import PgAccess
from industrial_ai.runtime.task_engine.leases import Effect, Lease
from industrial_ai.runtime.task_engine.receipt_reader import read_receipt
from industrial_ai.runtime.task_engine.worker import WorkerRuntime


def tool_receipt_reader(
    runtime: WorkerRuntime,
    lease: Lease,
    access: PgAccess,
    effect: Effect,
    *,
    authorize_budget: Callable[[Connection, ToolCall, bool], bool],
) -> Callable[[Connection, ToolCall, bool], RuntimeReceipt]:
    """构造单个步骤的 InvocationPorts.receipt 回调。

    额度端口必须核对该任务已登记的预算引用和当前权限，对账不重复扣费。
    """
    original = Effect.model_validate(effect).model_copy(deep=True)
    claimed = Lease.model_validate(lease).model_copy(deep=True)

    def read(conn: Connection, invocation: ToolCall, review: bool) -> RuntimeReceipt:
        """校验当前请求主体、项目和业务参数，交由 M09 读取受控投影。

        新对账请求可有新的跟踪号，但必须来自本次验签的上下文。
        """
        call = ToolCall.model_validate(invocation).model_copy(deep=True)
        if (
            call.tenant_id != access.principal.tenant_id
            or call.principal_id != access.principal.principal_id
            or call.project_id != access.project_id
            or call.trace_id != access.trace_id
            or original.slot != "tool." + call.tool_key
            or original.args_digest != fingerprint(call.arguments)
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "调用身份或工具参数不匹配")
        view = read_receipt(
            conn,
            runtime,
            claimed,
            access,
            run_id=call.run_id,
            root_run_id=call.root_run_id,
            agent_id=call.agent_id,
            release_id=call.release_id,
            purpose=call.purpose,
            deadline=call.deadline,
            effect=original,
            key=call.effect_key,
            review=review,
            authorize_budget=lambda tx: (
                callable(authorize_budget)
                and authorize_budget(tx, call.model_copy(deep=True), review)
            ),
        )
        return RuntimeReceipt(
            receipt=EffectReceipt(
                receipt_id=view.receipt_id, run_id=call.run_id, effect_key=call.effect_key
            ),
            tenant_id=call.tenant_id,
            project_id=call.project_id,
            root_run_id=call.root_run_id,
            slot=original.slot,
            args_digest=original.args_digest,
            status=view.status,
            response_ref=view.response_ref,
        )

    return read
