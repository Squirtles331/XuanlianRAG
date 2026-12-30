"""为 M06 装配 M17 的固定上下文，在当前工作权下逐项核对外发。

检索、模型和计费均保留原有权威。这里不执行推理、不持有网络事务、
不分配新动作，也不允许从业务请求中指定指令、优先级或预留。
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.bootstrap.citation_sources import SourceQuote, verify_sources
from industrial_ai.bootstrap.context_budget import require_capacity
from industrial_ai.bootstrap.context_evidence import evidence_slots
from industrial_ai.bootstrap.execution import content_digest
from industrial_ai.bootstrap.retrieval import RetrievedEvidence
from industrial_ai.contracts.chat import encode
from industrial_ai.contracts.errors import DomainError, ErrorCode, ErrorDetail
from industrial_ai.contracts.qa import answer_schema
from industrial_ai.knowledge.catalog.service import Catalog
from industrial_ai.knowledge.context.answers import QA_INSTRUCTIONS, EvidenceSet, check_answer
from industrial_ai.knowledge.context.contracts import (
    ContextBatch,
    ContextInput,
    ContextPlan,
    ContextProfile,
    ContextSlot,
    Level,
    ModelWindow,
)
from industrial_ai.knowledge.context.planner import plan_context
from industrial_ai.knowledge.rag.contracts import Citation as RetrievalCitation
from industrial_ai.platform.model_gateway.contracts import ModelKind, ModelProfile
from industrial_ai.platform.releases.contracts import ReleaseManifest
from industrial_ai.platform.releases.governed import GovernedReleases
from industrial_ai.platform.resources.budget import PriceRegistry
from industrial_ai.platform.resources.ledger import BudgetLedgerRepository
from industrial_ai.platform.security.contracts import Action, DataLevel, EgressGrant
from industrial_ai.platform.security.egress import EgressPolicy
from industrial_ai.platform.security.pg_access import PgAccess
from industrial_ai.runtime.agent_registry.contracts import ResourceRef, RevisionSpec
from industrial_ai.runtime.agent_registry.service import AgentRegistry
from industrial_ai.runtime.agent_runtime.contracts import (
    AgentInput,
    AgentResult,
    CitationDetail,
    RunContext,
)
from industrial_ai.runtime.agent_runtime.schema import check_text, checked_schema, validate_payload
from industrial_ai.runtime.agent_runtime.service import ContextBinding, NoEvidence, PreparedContext

type ObjectVersion = tuple[UUID, str]


class ContextSources(BaseModel):
    """由受信端口在事务内按运行、主体及会话读取的任务和非检索资料。

    端口先核对原对象的所有权、版本、TTL、确认状态和可见范围，再读取内容。
    任务原件用于比对运行输入。冲突组及必需编号来自任务约束，不采信正文声明。
    """

    model_config = ConfigDict(
        frozen=True,
        strict=True,
        extra="forbid",
        hide_input_in_errors=True,
        revalidate_instances="always",
    )
    task_id: UUID
    task_version: str = Field(min_length=1, max_length=256, pattern=r"^[\w][\w.@:/-]*$")
    task: AgentInput = Field(repr=False)
    classification: DataLevel
    question: ObjectVersion | None = None
    slots: tuple[ContextSlot, ...] = Field(default=(), max_length=512, repr=False)
    required: frozenset[UUID] | None = Field(default=None, max_length=128)
    conflicts: tuple[frozenset[UUID], ...] = Field(default=(), max_length=128)


type ReadSources = Callable[[Connection, RunContext, RevisionSpec], ContextSources]
type ReadGrants = Callable[
    [Connection, RunContext, ModelProfile, tuple[ObjectVersion, ...]],
    Mapping[ObjectVersion, EgressGrant],
]


def _window(run: RunContext, manifest: ReleaseManifest, model: ModelProfile) -> ModelWindow:
    """将受信网关画像和 M04 的直接依赖按标识与修订精确绑定。

    不猜测缺失的窗口大小，也不将内联地址或通配用途当作外发审批。
    """
    config = manifest.config
    if (
        config.get("profile_id") != str(model.profile_id)
        or type(config.get("revision")) is not int
        or config["revision"] != model.revision
        or model.kind != ModelKind.CHAT
        or model.context_window is None
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "对话画像、修订或窗口无效")
    if not model.provider_ref or run.purpose == "*" or run.purpose not in model.approved_purposes:
        raise DomainError(ErrorCode.EGRESS_DENIED, "对话画像未批准该用途")
    return ModelWindow(
        model=model.external_model_id or model.model,
        context_window=model.context_window,
        max_input=model.effective_max_input(),
        max_output=model.effective_max_output(),
    )


def _sources(
    run: RunContext,
    spec: RevisionSpec,
    sources: ContextSources,
    retrieved: RetrievedEvidence | None,
) -> tuple[ContextSlot, ...]:
    """只允许同一次受信检索的交付证据声明引用，拒绝跨任务重用。

    会话、记忆和工具结果不能通过通用槽位获得发布中不存在的能力。
    """
    for slot in sources.slots:
        if (
            slot.kind == "evidence"
            or (slot.kind == "memory" and spec.memory_policy_ref is None)
            or (slot.kind == "session" and run.session_id is None)
            or (slot.kind == "tool_output" and not spec.tool_refs)
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "未授权的上下文来源")
    if retrieved is None:
        if sources.question is not None or sources.required or sources.conflicts:
            raise DomainError(ErrorCode.NO_EVIDENCE, "任务绑定的检索证据缺失")
        return sources.slots
    question = retrieved.question
    if (
        spec.retrieval_profile_ref is None
        or sources.question != (question.object_id, question.object_version)
        or retrieved.result.plan.original != question.text
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "检索与当前任务的问题版本不一致")
    if spec.output_schema == answer_schema() and retrieved.result.outcome == "NO_EVIDENCE":
        # 只有本次受权查询产生的空结果可本地拒答。召回故障及超出正文额度
        # 由原有分支分别诊断，不能把失败伪装成一轮成功的无答案。
        if "EVIDENCE_BUDGET_EXCEEDED" in retrieved.result.warnings:
            raise DomainError(ErrorCode.PLAN_LIMIT, "检索证据超出正文额度")
        if retrieved.result.ranking is not None and retrieved.result.ranking.passages:
            raise DomainError(ErrorCode.CITATION_INVALID, "空证据状态与登记片段不符")
        if sources.required or sources.conflicts:
            raise DomainError(ErrorCode.CITATION_INVALID, "空检索结果缺少任务指定的证据")
        return sources.slots
    passages = evidence_slots(
        run,
        retrieved.scope,
        retrieved.result,
        required=sources.required,
        conflicts=sources.conflicts,
        budget=retrieved.budget,
    )
    # 同一优先级下先放证据，再按来源端提供的相关性顺序选择会话等补充材料。
    return (*passages, *sources.slots)


@dataclass(frozen=True, slots=True, repr=False)
class ContextAssembler:
    """单次工作进程的上下文装配器，assemble 可绑定到 M06 的同名端口。

    画像由网关目录装配。批准读取端口必须从主库按对象标识和版本取得批准，
    不能按相同版本号在不同资源之间复用。工作检查点由 M09 提供。
    """

    engine: Engine
    access: PgAccess
    registry: AgentRegistry
    model: ModelProfile
    prices: PriceRegistry
    egress: EgressPolicy
    read_sources: ReadSources
    read_grants: ReadGrants
    checkpoint: Callable[[RunContext], None]
    retrieved: RetrievedEvidence | None = None
    catalog: Catalog | None = None
    require_tool: Callable[[Connection, ReleaseManifest], None] | None = None

    def _check(self, run: RunContext) -> None:
        """先复核身份与工作权，再进入访问正文的短事务。

        复用的检索证据另经 M16 原始端口检查，不在本层重建授权或代际状态。
        """
        if (
            run.principal != self.access.principal
            or run.project_id != self.access.project_id
            or run.trace_id != self.access.trace_id
            or (self.retrieved is not None and self.retrieved.run != run)
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "上下文主体、项目或运行不一致")
        if datetime.now(UTC) >= run.deadline:
            raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "上下文工作已到期")
        self.checkpoint(run)
        if self.retrieved is not None:
            self.retrieved.recheck()

    def _published(
        self, conn: Connection, run: RunContext, spec: RevisionSpec
    ) -> tuple[ReleaseManifest, ReleaseManifest, ReleaseManifest, tuple[ReleaseManifest, ...]]:
        """核验当前任务所用完整修订，按固定键和版本读取批准的直接依赖。

        工具列表严格按声明顺序构造，防止利用间接依赖或浮动别名注入新工具。
        """
        entry = self.registry.resolve_for_task(
            conn, self.access, run.agent_id, run.purpose, run.release_id
        )
        if RevisionSpec.model_validate(entry["definition"]).digest() != spec.digest():
            raise DomainError(ErrorCode.VERSION_CONFLICT, "智能体修订与上下文不一致")
        if spec.context_profile_ref is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "发布未绑定上下文画像")
        manifests = GovernedReleases(self.engine, self.access).resolve_dependencies(
            run.release_id,
            frozenset({"context_profile", "prompt_revision", "model_profile", "tool"}),
            conn=conn,
        )
        fixed = {(m.resource_kind, m.resource_key, m.version): m for m in manifests}
        if len(fixed) != len(manifests) or len(fixed) != 3 + len(spec.tool_refs):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "上下文依赖不完整或重复")

        def get(kind: str, ref: ResourceRef) -> ReleaseManifest:
            """仅允许精确版本依赖。

            缺项不能回退到同名活动版本。
            """
            item = fixed.get((kind, ref.resource_key, ref.version))
            if item is None:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "上下文依赖版本不符")
            return item

        # 发布仍在批准期内时，M20 也可能已单独撤销执行器或连接器。
        # 描述同样属于受控数据，必须在读取参数定义之前检查固定修订。
        tools = tuple(get("tool", tool) for tool in spec.tool_refs)
        for tool in tools:
            if self.require_tool is None:
                raise DomainError(ErrorCode.NODE_DISABLED, "缺少工具目录的实时复核端口")
            self.require_tool(conn, tool)
        return (
            get("context_profile", spec.context_profile_ref),
            get("prompt_revision", spec.prompt_ref),
            get("model_profile", spec.model_profile_ref),
            tools,
        )

    def _input(
        self, conn: Connection, run: RunContext, spec: RevisionSpec, inp: AgentInput
    ) -> tuple[ContextInput, tuple[ObjectVersion, ...]]:
        """组织受信指令和数据区，固定字段逐项核实来源和最高分级。

        仅投影已发布工具的名称、版本及输入结构。连接信息、执行器、秘密引用
        和原始发布配置不进入消息。工具执行仍由单独的受控能力负责。
        """
        context, prompt, model, tools = self._published(conn, run, spec)
        window = _window(run, model, self.model)
        validate_payload(inp.payload, spec.input_schema)
        if inp.expected_schema != spec.output_schema:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "输出结构与发布不符")
        sources = ContextSources.model_validate(self.read_sources(conn, run, spec))
        # 主库 JSONB 可能重排对象键。按 M09 登记使用的规范编码核对对象，
        # 发送时仍以实际业务输入的键序封装，避免计量与外发字节不同。
        if not sources.task_id.int or content_digest(sources.task) != content_digest(inp):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "任务正文或引用与当前版本不一致")
        objects = [(sources.task_id, sources.task_version)]
        objects.extend((m.manifest_id, m.version) for m in (prompt, *tools))
        levels = [
            sources.classification,
            *(DataLevel(m.config["classification"]) for m in (prompt, *tools)),
        ]
        if self.retrieved is not None:
            q = self.retrieved.question
            objects.append((q.object_id, q.object_version))
            levels.append(q.classification)
        if DataLevel.D4_PROHIBITED in levels:
            raise DomainError(ErrorCode.DATA_RESTRICTED, "禁止处理该级别的固定输入")
        for resource, version in objects:
            self.access.authorize(conn, resource, Action.READ, version)
        for slot in sources.slots:
            self.access.authorize(conn, slot.slot_id, Action.READ, slot.source_version)
        schemas = [
            {
                "name": check_text(tool.resource_key),
                "version": tool.version,
                "input_schema": checked_schema(tool.config["input_schema"]),
            }
            for tool in tools
        ]
        instructions = prompt.config["instructions"]
        if not isinstance(instructions, str):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "发布缺少有效指令")
        profile = ContextProfile.model_validate(context.config)
        if spec.output_schema == answer_schema():
            if not profile.require_evidence or self.retrieved is None:
                raise DomainError(ErrorCode.NODE_DISABLED, "问答必须绑定本轮授权检索并要求证据")
            if inp.payload.get("question") != self.retrieved.question.text:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "检索问题与当前提问不符")
            instructions += "\n\n" + QA_INSTRUCTIONS
        data = ContextInput(
            profile=profile,
            window=window,
            instructions=check_text(instructions),
            task_json=encode(inp.payload),
            output_schema_json=encode(checked_schema(spec.output_schema)),
            tools_json=encode(schemas),
            classification=cast(Level, max(levels).value),
            slots=_sources(run, spec, sources, self.retrieved),
        )
        return data, tuple(objects)

    def _authorize(
        self,
        conn: Connection,
        run: RunContext,
        batch: ContextBatch,
        fixed: tuple[ObjectVersion, ...],
        data: ContextInput,
    ) -> None:
        """逐项核对实际外发的来源版本、目的地、用途和整批最高分级。

        来源级 ACL 与外发批准缺一不可。未入选的可选材料不申请外发权限，
        不用文档权限代替问题、任务、指令或工具结构的授权。
        """
        level = DataLevel(batch.classification)
        if (
            level not in {DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL}
            or level > self.model.data_level_ceiling
            or (self.model.data_classes and level not in self.model.data_classes)
        ):
            raise DomainError(ErrorCode.DATA_RESTRICTED, "上下文分级不允许外发")
        selected = set(batch.slot_ids)
        for source in data.slots:
            if source.slot_id in selected:
                check_text(source.text)
        objects = set(fixed)
        objects.update(
            (s.slot_id, s.source_version)
            for s in data.slots
            if s.slot_id in selected and s.kind != "evidence"
        )
        objects.update((c.document_id, str(c.version_id)) for c in batch.citations)
        ordered = tuple(sorted(objects))
        for resource, version in ordered:
            self.access.authorize(conn, resource, Action.EGRESS, version)
        grants = self.read_grants(conn, run, self.model, ordered)
        if (
            set(grants) != objects
            or any(not isinstance(g, EgressGrant) or not g.grant_id.int for g in grants.values())
            or len({g.grant_id for g in grants.values()}) != len(objects)
        ):
            raise DomainError(ErrorCode.EGRESS_DENIED, "外发批准缺失、重复或越界")
        for key in ordered:
            grant = grants[key]
            decision = self.egress.evaluate(
                grants=[grant],
                data_level=level,
                destination=self.model.api_endpoint,
                purpose=run.purpose,
                object_version=key[1],
                tenant_id=run.principal.tenant_id,
                subject_id=run.principal.principal_id,
            )
            if not decision.allowed or decision.grant_id != grant.grant_id:
                raise DomainError(ErrorCode.EGRESS_DENIED, "上下文对象未获外发批准")

    def _snapshot(
        self, conn: Connection, run: RunContext, spec: RevisionSpec, inp: AgentInput
    ) -> tuple[ContextInput, tuple[ObjectVersion, ...], str]:
        """读取并绑定本轮授权的任务、固定版本和各槽位内容。

        发送前和提交前使用同一摘要算法。正文相同的不同对象也必须分别授权，
        因此将对象身份、版本与实际组装的消息一起纳入摘要。
        """
        data, fixed = self._input(conn, run, spec, inp)
        digest = sha256(data.model_dump_json().encode())
        digest.update(encode([(str(key), version) for key, version in fixed]).encode())
        return data, fixed, digest.hexdigest()

    def _resolve(
        self,
        run: RunContext,
        spec: RevisionSpec,
        inp: AgentInput,
        *,
        expected: str | None = None,
    ) -> tuple[ContextPlan, str, ObjectVersion, tuple[ContextSlot, ...]]:
        """在短事务中取得当前计划并对全部来源和版本做不可逆摘要。

        发送前重新读取并比对原计划。网关预占后的复核不再检查已划拨的父余额，
        也不持有授权事务等待模型或另一个数据库连接。
        """
        operation = "knowledge.context"
        try:
            self._check(run)
            with self.engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout='3s'"))
                conn.execute(text("SET LOCAL statement_timeout='10s'"))
                self.access.authorize(conn, run.project_id, Action.READ, "1")
                data, fixed, stamp = self._snapshot(conn, run, spec, inp)
                if expected is not None and stamp != expected:
                    raise DomainError(ErrorCode.VERSION_CONFLICT, "上下文来源已变化")
                plan = plan_context(data)
                for batch in plan.batches:
                    self._authorize(conn, run, batch, fixed, data)
                self.access.assert_live(conn)
                if datetime.now(UTC) >= run.deadline:
                    raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "上下文工作已到期")
                self.access.audit(
                    conn,
                    "knowledge.context.read",
                    run.run_id,
                    allowed=True,
                    reason=plan.status,
                    version=stamp,
                )
            if expected is None and plan.batches:
                require_capacity(
                    BudgetLedgerRepository(self.engine),
                    self.prices,
                    run,
                    self.model,
                    calls=len(plan.batches),
                )
            return plan, stamp, fixed[0], data.slots
        except DomainError as exc:
            code, retryable = exc.code, exc.retryable
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            code, retryable = ErrorCode.MODEL_SCHEMA_INVALID, False
        except (SQLAlchemyError, OSError):
            code, retryable = ErrorCode.DEPENDENCY_UNAVAILABLE, True
        except Exception:
            # 端口异常一律拒绝，不能把第三方异常或业务字面交给网关日志。
            code, retryable = ErrorCode.DEPENDENCY_UNAVAILABLE, False
        self.access.reject(self.engine, operation, run.run_id, code)
        detail = ErrorDetail(type="correlation_id", message=str(run.trace_id))
        raise DomainError(code, "上下文授权或预算核对失败", [detail], retryable=retryable) from None

    def plan(self, run: RunContext, spec: RevisionSpec, inp: AgentInput) -> ContextPlan:
        """返回任务澄清原因或所有已核算的批次，供 M09 决定下一步。

        仅交给受信工作进程，持久记录只取各批 usage，不保存计划正文。
        """
        return self._resolve(run, spec, inp)[0]

    def _answer(
        self, run: RunContext, evidence: EvidenceSet, payload: dict[str, Any]
    ) -> AgentResult:
        """核对已入选的引文和原文字符范围，按断言顺序分配展示编号。

        只保留真实使用过的证据号。模型拒答不附加任何参考资料。来源权限、
        目录或代际变化时拒绝整批结果，不能删去失效条目后继续交付答案。
        """
        if self.catalog is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "缺少原文核验端口")
        checked = check_answer(evidence, payload)
        quotes = tuple(SourceQuote(q.citation, q.text, q.start, q.end) for q in checked.quotes)
        locations = (
            verify_sources(self.engine, self.access, self.catalog, run, quotes) if quotes else ()
        )
        self._check(run)
        details = tuple(
            CitationDetail(
                claim_index=q.claim_index,
                evidence_id=q.citation.evidence_id,
                document_id=q.citation.document_id,
                version_id=q.citation.version_id,
                generation_id=q.citation.generation_id,
                chunk_set_id=q.citation.chunk_set_id,
                chunk_id=q.citation.chunk_id,
                content_hash=q.citation.content_hash,
                start=q.start,
                end=q.end,
                locations=spans,
            )
            for q, spans in zip(checked.quotes, locations, strict=True)
        )
        return AgentResult(
            answer=checked.answer,
            structured_output=checked.payload,
            citations=tuple(dict.fromkeys(d.evidence_id for d in details)),
            citation_details=details,
            warnings=checked.warnings,
        )

    def _guard_commit(
        self,
        conn: Connection,
        run: RunContext,
        batch: ContextBatch | None,
        spec: RevisionSpec,
        inp: AgentInput,
        expected: str,
    ) -> None:
        """在 M09 已持有的连接中复核实际入模原版、代际、审批及父子片读权。

        此阶段只锁主库记录。原件字节和字符位置已在授权回查时核对，
        禁止在提交锁内请求外部存储、计费或模型服务。
        """
        if conn.engine is not self.engine or not conn.in_transaction():
            raise DomainError(ErrorCode.ACL_DENIED, "上下文提交与授权事务不一致")
        if datetime.now(UTC) >= run.deadline:
            raise DomainError(ErrorCode.DEADLINE_EXCEEDED, "上下文提交已到期")
        # 在候选写入后，提交可能与记忆删除、会话撤权、事实换版并发。只回读
        # 此事务的主库来源，不再次检索、预占费用或获取另一个工作租约。
        self.access.authorize(conn, run.project_id, Action.READ, "1")
        try:
            _, _, stamp = self._snapshot(conn, run, spec, inp)
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise DomainError(ErrorCode.VERSION_CONFLICT, "提交时上下文来源已失效") from None
        if stamp != expected:
            raise DomainError(ErrorCode.VERSION_CONFLICT, "提交时上下文来源已变化")
        if batch is None or not batch.citations:
            self.access.assert_live(conn)
            return
        if self.catalog is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "未配置引用原文目录")
        versions = set()
        resources = set()
        for ref in sorted(batch.citations, key=lambda entry: entry.document_id):
            original = RetrievalCitation.model_validate_json(ref.source_json)
            binding = original.binding
            if binding.version_id not in versions:
                doc, approval = self.catalog.retrieval_version(
                    conn,
                    self.access,
                    run.agent_id,
                    ref.document_id,
                    ref.version_id,
                    ref.generation_id,
                    verify_bytes=False,
                )
                if (
                    doc.revision != binding.document_revision
                    or approval != binding.approval_id
                    or doc.space_id != binding.knowledge_space_id
                    or doc.source_ref != original.source_ref
                ):
                    raise DomainError(ErrorCode.EVIDENCE_REVOKED, "问答提交前资料授权已变化")
                versions.add(binding.version_id)
            resources.add((ref.chunk_id, str(ref.chunk_set_id)))
            resources.update(
                (hit.candidate.source.chunk_id, str(ref.chunk_set_id)) for hit in original.matches
            )
        for resource, version in sorted(resources):
            self.access.authorize(conn, resource, Action.READ, version)
        self.access.audit(
            conn,
            "knowledge.citation.access",
            run.run_id,
            allowed=True,
            reason="ALLOW",
            version=batch.usage.request_digest,
        )

    def assemble(
        self, run: RunContext, spec: RevisionSpec, inp: AgentInput
    ) -> PreparedContext | NoEvidence:
        """只有完整单批可以直接交给 M06。其他情况交回运行权威决策。

        拆分不能默认只发第一批，也不能在一次动作下追加多次收费调用。
        """
        plan, stamp, task_ref, slots = self._resolve(run, spec, inp)
        qa = spec.output_schema == answer_schema()
        if qa and plan.status == "CLARIFY" and "EVIDENCE_REQUIRED" in plan.warnings:
            # 空命中没有外发批次，但拒答仍然会产生可见的会话结果。等待落库期间
            # 如果任务、会话或来源授权改变，必须像有引用的回答一样停止提交。
            return NoEvidence(
                run.run_id,
                run.release_id,
                task_ref,
                lambda: self._check(run),
                lambda conn: self._guard_commit(conn, run, None, spec, inp, stamp),
            )
        if plan.status != "READY" or spec.context_profile_ref is None:
            code = (
                ErrorCode.NO_EVIDENCE
                if "EVIDENCE_REQUIRED" in plan.warnings
                else ErrorCode.PLAN_LIMIT
            )
            raise DomainError(
                code,
                "需补充证据、澄清任务或单独调度各批",
                [
                    ErrorDetail(type="correlation_id", message=str(run.trace_id)),
                    *(ErrorDetail(type="context", message=w) for w in plan.warnings),
                ],
            )
        batch = plan.batches[0]
        if batch.citations and not qa:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "证据回答需要已发布的引用输出结构")
        if qa and self.catalog is None:
            raise DomainError(ErrorCode.NODE_DISABLED, "未配置引用原文目录")
        evidence = EvidenceSet.from_batch(batch, slots) if qa else None

        def recheck() -> None:
            """复核已装配请求的来源活性及外发条件，不创造新的动作。

            除了保留的正文，也检查任务、分类、版本、工具定义和证据坐标。
            """
            self._resolve(run, spec, inp, expected=stamp)

        def verify(payload: dict[str, Any]) -> AgentResult:
            """将结构化输出限定在当前消息摘要对应的证据范围内。

            给失败附加受信关联号，不能传播原始引文或数据源异常。
            """
            if evidence is None or evidence.request_digest != batch.usage.request_digest:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "回答与入模证据不一致")
            try:
                return self._answer(run, evidence, payload)
            except DomainError as exc:
                code, retryable = exc.code, exc.retryable
            except (ValueError, TypeError, OverflowError):
                code, retryable = ErrorCode.CITATION_INVALID, False
            self.access.reject(self.engine, "knowledge.citation", run.run_id, code)
            detail = ErrorDetail(type="correlation_id", message=str(run.trace_id))
            raise DomainError(code, "引用未通过核验", [detail], retryable=retryable) from None

        return PreparedContext(
            release_id=run.release_id,
            profile=spec.model_profile_ref,
            profile_id=self.model.profile_id,
            prompt=spec.prompt_ref,
            instructions=batch.instructions,
            content=batch.content,
            level=DataLevel(batch.classification),
            citations=tuple(c.evidence_id for c in batch.citations),
            binding=ContextBinding(
                ref=spec.context_profile_ref,
                task_ref=task_ref,
                model=self.model,
                max_tokens=batch.usage.output_reserved,
                request_digest=batch.usage.request_digest,
                recheck=recheck,
                warnings=batch.usage.warnings,
                verify_answer=verify if qa else None,
                guard_commit=lambda conn: self._guard_commit(conn, run, batch, spec, inp, stamp),
            ),
        )
