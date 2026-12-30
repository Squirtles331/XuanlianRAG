"""组合 M01、M04、M05、M06、M09 实现按引用提交及独立工作进程消费。

HTTP 只登记已经检查的任务，工作进程用重验通过的授权重新装配。
对象、会话、预算、模型和技能端口均来自可信部署配置，无默认测试实现。
"""

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.bootstrap.qa_history import HistoryReader
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.contracts.qa import answer_schema
from industrial_ai.platform.security.contracts import Action
from industrial_ai.platform.security.pg_access import PgAccess
from industrial_ai.runtime.agent_registry.contracts import RevisionSpec
from industrial_ai.runtime.agent_registry.service import AgentRegistry
from industrial_ai.runtime.agent_runtime.contracts import (
    AgentInput,
    AgentResult,
    AgentSession,
    QuestionHistory,
    RunContext,
)
from industrial_ai.runtime.agent_runtime.journal import AgentJournal
from industrial_ai.runtime.agent_runtime.schema import validate_payload
from industrial_ai.runtime.agent_runtime.service import (
    AgentRuntime,
    NoEvidence,
    PreparedContext,
    RuntimePorts,
    Strategy,
)
from industrial_ai.runtime.task_engine.contracts import CreateTask, RunStatus
from industrial_ai.runtime.task_engine.leases import Effect, Lease, Output
from industrial_ai.runtime.task_engine.service import TaskService
from industrial_ai.runtime.task_engine.worker import EffectAdmission, WorkerRuntime


def content_digest(content: BaseModel) -> str:
    """固定输入和结果的规范 JSON 字节，供受控存储和执行前回读核对。

    任一字段变化都会使对象和批准引用不再匹配，不能继续执行。
    """
    raw = json.dumps(
        content.model_dump(mode="json"),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        allow_nan=False,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class ExecutionBindings:
    """服务端配置的输入输出和运行授权端口。

    scope 返回上游已授权的预算和会话引用，不在提交重放时重复扣款。
    save 只登记候选对象并校验字节，输出归属以 M09 有效提交为准。
    """

    scope: Callable[[PgAccess, CreateTask], tuple[UUID, AgentSession | None]]
    read: Callable[[PgAccess, UUID], AgentInput]
    save: Callable[[RunContext, AgentResult], Output]
    ports: Callable[[RunContext], RuntimePorts]
    strategies: Mapping[str, Strategy]
    intent: Callable[[RunContext, str], Effect] | None = None
    admit: EffectAdmission | None = None
    history: HistoryReader | None = None


class AgentRuns:
    """独立智能体的异步运行入口，HTTP 和工作进程使用同一受信装配协议。

    服务只保留请求级依赖。没有外部能力装配时禁止伪造答复。
    """

    def __init__(
        self,
        engine: Engine,
        access: PgAccess,
        registry: AgentRegistry,
        tasks: TaskService,
        *,
        bindings: ExecutionBindings,
    ) -> None:
        """为本次主体装配注册表、权威任务引擎及领域登记器。

        组合根确保工作进程也使用当前有效凭据，不能从队列接收主体声明。
        """
        self._db = engine
        self._access = access
        self._registry = registry
        self._tasks = tasks
        self._journal = AgentJournal(engine, access, registry)
        self._ports = bindings
        self.worker = WorkerRuntime(tasks, admit=bindings.admit)

    def _read(self, ref: UUID, digest: str) -> AgentInput:
        """在取回受控对象前核对引用权限，取回后验证完整内容。

        所有存储 I/O 均在数据库锁释放后，禁止信任外部声明的摘要。
        """
        try:
            with self._db.begin() as conn:
                self._access.authorize(conn, ref, Action.READ, digest)
                self._access.audit(
                    conn, "agent.input", ref, allowed=True, reason="ALLOW", version=digest
                )
            item = AgentInput.model_validate(self._ports.read(self._access, ref))
            if content_digest(item) != digest:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "输入已变更")
            if item.invocation_mode != "standalone":
                raise DomainError(ErrorCode.DELEGATION_DENIED, "提交入口仅接受独立运行")
            return item
        except DomainError as exc:
            code = exc.code
        except (SQLAlchemyError, OSError):
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except (ValueError, TypeError):
            code = ErrorCode.MODEL_SCHEMA_INVALID
        self._access.reject(self._db, "agent.input", ref, code)
        raise DomainError(code, "读取输入失败") from None

    def _fixed(self, agent: UUID, purpose: str, release: UUID) -> RevisionSpec:
        """只按发布标识重新获取明确定义，不能因为别名切换而改变画像。

        注册策略还必须在当前执行进程可用。
        """
        entry = self._registry.resolve(agent, purpose, release)
        spec = RevisionSpec.model_validate(entry["definition"])
        spec.check_strategy(frozenset(self._ports.strategies))
        return spec

    def submit(self, data: CreateTask, key: str) -> dict[str, Any]:
        """执行前置校验并返回异步回执，不在 HTTP 线程中等待推理。

        先校验固定发布及契约，预算由受信上游分配，领域详情与投递原子登记。
        """
        return self._submit(data, key, None)

    def _qa_spec(self, agent: UUID, purpose: str, release: UUID) -> RevisionSpec:
        """确认本次发布确实启用知识问答并声明引用结构。

        不允许把任意注册策略的通用文本当成有证据的回答。
        """
        spec = self._fixed(agent, purpose, release)
        if (
            spec.context_profile_ref is None
            or spec.retrieval_profile_ref is None
            or not spec.knowledge_bindings
            or spec.output_schema != answer_schema()
        ):
            raise DomainError(ErrorCode.NODE_DISABLED, "当前发布未配置引用问答")
        return spec

    def open_qa_session(
        self, agent: UUID, purpose: str, release: UUID, expires_at: datetime, key: str
    ) -> AgentSession:
        """创建绑定智能体、发布和用途的受权会话。

        服务端会话归属来自受信主体，不从问题正文读取。
        """
        self._qa_spec(agent, purpose, release)
        return self._journal.open_qa_session(agent, purpose, release, expires_at, key)

    def list_qa_sessions(
        self,
        agent: UUID,
        purpose: str,
        release: UUID,
        *,
        before: UUID | None = None,
        limit: int = 20,
    ) -> tuple[tuple[AgentSession, ...], UUID | None]:
        """按当前智能体配置复核会话列表。

        只处理可用问答发布，其他任务入口不能借此枚举会话。
        """
        self._qa_spec(agent, purpose, release)
        return self._journal.list_qa_sessions(agent, purpose, release, before=before, limit=limit)

    def submit_question(self, session_id: UUID, data: CreateTask, key: str) -> dict[str, Any]:
        """在本次会话授权范围内登记新的独立问答运行。

        同一幂等键会同时核验输入、会话版本和已分配的预算。
        """
        return self._submit(data, key, session_id)

    def _submit(self, data: CreateTask, key: str, session_id: UUID | None) -> dict[str, Any]:
        """复用 M09 原有任务、意图和回执，避免另建会话运行状态。

        路径选择的会话必须先通过授权。受信部署若已限定会话，不允许切换。
        """
        data = CreateTask.model_validate(data)
        requested = None
        if session_id is not None:
            requested = self._journal.require_session(
                session_id, data.agent_id, purpose=data.purpose, release=data.release_id
            )
            spec = self._qa_spec(data.agent_id, data.purpose, data.release_id)
        else:
            spec = self._fixed(data.agent_id, data.purpose, data.release_id)
        inp = self._read(data.input_ref, data.input_digest)
        validate_payload(inp.payload, spec.input_schema)
        if requested is not None:
            question = inp.payload.get("question")
            if not isinstance(question, str) or not question.strip() or len(question) > 2048:
                raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "问答必须提供有效问题")
            if data.deadline > requested.expires_at:
                raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "提问截止时间超出会话期限")
        if inp.expected_schema != spec.output_schema:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "输出契约不匹配")
        budget, session = self._ports.scope(self._access, data)
        if requested is not None:
            if session is not None and session != requested:
                raise DomainError(ErrorCode.ACL_DENIED, "任务范围与会话不一致")
            session = requested
        if not isinstance(budget, UUID):
            raise DomainError(ErrorCode.BUDGET_PENDING, "缺少授权预算")
        registration = self._journal.registration(budget, session)
        return self._tasks.create(
            data, key, registration=registration, registration_digest=registration.digest
        )

    def messages(
        self,
        session_id: UUID,
        agent: UUID,
        purpose: str,
        release: UUID,
        *,
        before: UUID | None = None,
        limit: int = 20,
    ) -> QuestionHistory:
        """分页返回仍然可见的已完成问答，整页核准后再交付。

        对象读取与主库事务分开。原件、任一输入输出对象失效，或等待期间
        会话换版时，不能返回部分历史和失效的页游标。
        """
        reader = self._ports.history
        if reader is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "未绑定会话结果读取端口")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "每页问答数量无效")
        session = self._journal.require_session(session_id, agent, purpose=purpose, release=release)
        spec = self._qa_spec(agent, purpose, release)
        turns, cursor = self._journal.qa_history(
            session_id, agent, purpose, release, before=before, limit=limit
        )
        operation = "qa.messages.read"
        try:
            current = []
            for turn in turns:
                inp = self._read(turn.input_ref, turn.input_digest)
                validate_payload(inp.payload, spec.input_schema)
                result = AgentResult.model_validate(
                    reader.read_result(self._access, turn.result_ref)
                )
                if content_digest(result) != turn.result_digest:
                    raise DomainError(ErrorCode.RECOVERY_REQUIRED, "问答对象摘要异常")
                current.append((turn, inp, result))
            with self._db.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                items = tuple(
                    reader.project(conn, self._access, session, turn, inp, result)
                    for turn, inp, result in current
                )
                self._access.assert_live(conn)
                self._access.audit(conn, operation, session_id, allowed=True, reason="ALLOW")
            if session != self._journal.require_session(
                session_id, agent, purpose=purpose, release=release
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "问答会话已变化")
            return QuestionHistory(items=items, next_cursor=cursor)
        except DomainError as exc:
            code = exc.code
        except (ValueError, TypeError, KeyError, OverflowError):
            code = ErrorCode.RECOVERY_REQUIRED
        except (SQLAlchemyError, OSError):
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        except Exception:
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        self._access.reject(self._db, operation, session_id, code)
        raise DomainError(code, "无法交付会话历史") from None

    def execute(self, lease: Lease) -> dict[str, Any]:
        """消费已领取的工作，完成后以单一栅栏提交结果、计费引用和运行详情。

        外部动作发起后遇到异常时不重试，由 M09 保留意图并转入对账。
        旧进程、取消和撤权不能通过本方法直接改变终态。
        """
        try:
            return self._execute(Lease.model_validate(lease))
        except DomainError as exc:
            code = exc.code
        except Exception:
            # 外部异常详情可能包含凭据，不能向用户回显或在此处写日志。
            code = ErrorCode.DEPENDENCY_UNAVAILABLE
        return self.worker.fail(lease, code)

    def _execute(self, lease: Lease) -> dict[str, Any]:
        """从主库和受控存储恢复独立上下文，每个边界复核当前任务。

        仅由显式签发并已持久化的动作标识驱动 M03，不在长调用期间持有 PG 锁。
        """
        run = self._tasks.get_run(lease.run_id)
        if run["status"] != RunStatus.RUNNING:
            raise DomainError(ErrorCode.STALE_FENCE, "运行不可用")
        ctx = self._journal.context(
            lease.run_id, datetime.fromisoformat(run["deadline"]), UUID(run["trace_id"])
        )
        detail, session = self._journal.load(ctx)
        cp = self._tasks.checkpoint(lease.run_id)
        if (
            cp.release_id != ctx.release_id
            or cp.input_ref != detail.input_ref
            or ctx.deadline <= datetime.now(UTC)
        ):
            raise DomainError(ErrorCode.RECOVERY_REQUIRED, "检查点或运行范围失效")
        inp = self._read(cp.input_ref, cp.input_digest)
        bindings = self._ports.ports(ctx)
        effect_key = None
        guard_commit: Callable[[Connection], None] | None = None

        def _cancelled(scope: RunContext) -> bool:
            """业务取消与主库停止信号取并集，不采信队列标记。

            同时拒绝已换持有者的旧尝试继续调用下游。
            """
            return bindings.cancelled(scope) or not self.worker.is_current(lease)

        def _resolve(scope: RunContext) -> RevisionSpec:
            """确认上游配置与受控发布和初始检查点指向同一份修订。

            网关路由不接受另一个项目的配置或私有覆盖。
            """
            spec = self._fixed(scope.agent_id, scope.purpose, scope.release_id)
            if spec.digest() != cp.ir_digest or bindings.resolve(scope).digest() != cp.ir_digest:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "固定修订已变更")
            return spec

        def _begin(scope: RunContext, slot: str) -> UUID:
            """为外部操作持久化意图，重试复用稳定键。

            外部调用还必须独立通过各自网关，不能以此标识代替真实授权。
            """
            nonlocal effect_key
            if self._ports.intent is None:
                raise DomainError(ErrorCode.NODE_DISABLED, "外部动作未装配")
            effect = self._ports.intent(scope, slot)
            if effect.slot != slot:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "外部动作不匹配")
            effect_key = self.worker.begin_effect(lease, effect)
            return uuid5(NAMESPACE_URL, "industrial-ai/effect/" + effect_key)

        def _session(scope: RunContext) -> AgentSession:
            """在实际每次访问时核实会话未到期且版本未被变更。

            不从之前的会话对象直接推断当前仍可复用。
            """
            current = self._journal.load(scope)[1]
            if session is None or current != session:
                raise DomainError(ErrorCode.ACL_DENIED, "会话已失效")
            return session

        def _assemble(
            scope: RunContext, spec: RevisionSpec, data: AgentInput
        ) -> PreparedContext | NoEvidence:
            """将上下文任务对象绑定到本次租约的输入检查点。

            两份相同正文可能有不同的资源授权，不能只凭正文一致借用外发批准。
            """
            nonlocal guard_commit
            prepared = bindings.assemble(scope, spec, data)
            binding = prepared if isinstance(prepared, NoEvidence) else prepared.binding
            if binding is not None and binding.task_ref != (
                cp.input_ref,
                cp.input_digest,
            ):
                raise DomainError(ErrorCode.VERSION_CONFLICT, "上下文任务与运行检查点不一致")
            # 本地拒答和调用模型的回答共用同一提交边界，不能在候选保存后
            # 仅凭组装时的权限写入已撤回的会话。
            guard_commit = binding.guard_commit if binding is not None else None
            if spec.output_schema == answer_schema() and guard_commit is None:
                raise DomainError(ErrorCode.NODE_DISABLED, "问答未绑定提交前授权核验")
            return prepared

        ports = replace(
            bindings,
            cancelled=_cancelled,
            resolve=_resolve,
            session=_session,
            begin=_begin,
            assemble=_assemble,
        )
        result = AgentRuntime(ports, self._ports.strategies).execute(ctx, inp)
        if result.error is not None:
            return self.worker.fail(lease, result.error)
        digest = content_digest(result)
        output = self._ports.save(ctx, result)
        if output.digest != digest or content_digest(result) != digest:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "结果摘要不匹配")

        def record(conn: Connection, run: UUID, ref: UUID, checksum: str) -> None:
            """写入最终运行结果前，在 M09 的提交事务中锁住当前证据版本。

            候选对象写入期间若资料被撤销，必须和本次终态一并回滚，不能重发模型。
            """
            if guard_commit is not None:
                guard_commit(conn)
            self._journal.complete(conn, run, ref, checksum)

        receipt = result.usage_receipt_refs[0] if result.usage_receipt_refs else None
        return self.worker.complete(
            lease,
            output,
            effect_key=effect_key,
            record=record,
            partial=result.partial,
            budget_receipt_id=receipt,
        )
