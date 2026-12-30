"""把 M16 当前问题和已授权的子片作为一个动作提交给 M03。

一次重排只准使用已发布画像和现有根预算。问题和各原版分别核验外发权，
供应商只接收问题、按序排列的子片正文、返回数量及网关注入的模型名。
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from typing import Any, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.bootstrap.index_embeddings import _BatchAudit
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway import (
    CapabilityModelResponse,
    EndpointRegistry,
    GatewayError,
    HttpxProviderAdapter,
    ModelGateway,
    ModelKind,
    ModelProfile,
    ModelRequest,
    ProviderCatalog,
    RateLimiter,
    RerankerApiAdapter,
    ResolvedProvider,
    RoutePolicy,
    SecretProvider,
    StandardGovernancePort,
)
from industrial_ai.platform.resources.budget import PriceRegistry
from industrial_ai.platform.resources.ledger import (
    BudgetLedgerRepository,
    PgBudgetService,
    to_minor,
)
from industrial_ai.platform.security.contracts import Action, DataLevel, EgressGrant
from industrial_ai.platform.security.egress import EgressPolicy
from industrial_ai.platform.security.pg_access import PgAccess

type _Object = tuple[UUID, str]
type _Approvals = Mapping[_Object, frozenset[UUID]]

_STRICT = ConfigDict(
    frozen=True,
    extra="forbid",
    strict=True,
    revalidate_instances="always",
    hide_input_in_errors=True,
)


class RerankDocument(BaseModel):
    """一个已由主库核验的子片及其原版定位。

    不允许传入父片、摘要替身或截断后的片段。相同字面在不同原版上的批准独立。
    """

    model_config = _STRICT

    document_id: UUID
    version_id: UUID
    generation_id: UUID
    chunk_set_id: UUID
    chunk_id: UUID
    classification: str
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    text: str = Field(min_length=1, max_length=8192, repr=False)

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        """验证 M14 的字节边界、内容摘要和 M15 投递定位。

        在进入外发治理前排除版本缺失和正文被替换的候选。
        """
        ids = (
            self.document_id,
            self.version_id,
            self.generation_id,
            self.chunk_set_id,
            self.chunk_id,
        )
        if not all(ref.int for ref in ids) or self.classification not in DataLevel:
            raise ValueError("重排子片定位或分级无效")
        try:
            raw = self.text.encode()
        except UnicodeError:
            raise ValueError("重排子片包含无效字符") from None
        if (
            not self.text.strip()
            or "\x00" in self.text
            or len(raw) > 8192
            or sha256(raw).hexdigest() != self.content_hash
        ):
            raise ValueError("重排子片正文与固定摘要不符")
        return self


class RerankRequest(BaseModel):
    """工作进程按既有融合顺序形成的一次重排输入。

    问题使用自己的对象号、版本和分级。原始顺序决定外部索引含义，不能重排后复用批准。
    """

    model_config = _STRICT

    tenant_id: UUID
    project_id: UUID
    actor_id: UUID
    trace_id: UUID
    request_id: UUID
    root_run_id: UUID
    agent_ref: str = Field(min_length=1, max_length=256, pattern=r"^\S+$")
    purpose: str = Field(min_length=1, max_length=64)
    object_id: UUID
    object_version: str = Field(min_length=1, max_length=256, pattern=r"^[\w][\w.@:/-]*$")
    classification: str
    query: str = Field(min_length=1, max_length=2048, repr=False)
    documents: tuple[RerankDocument, ...] = Field(min_length=1, max_length=40, repr=False)
    top_n: int = Field(ge=1, le=10)

    @model_validator(mode="after")
    def validate_batch(self) -> Self:
        """拒绝不完整的问题、重复候选或同一原版的互相矛盾的定位。

        M16 在融合时已经按子片去重，不能借重复项扩大重排结果占比。
        """
        ids = (
            self.tenant_id,
            self.project_id,
            self.actor_id,
            self.trace_id,
            self.request_id,
            self.root_run_id,
            self.object_id,
        )
        if (
            not all(ref.int for ref in ids)
            or self.classification not in DataLevel
            or not self.query.strip()
            or "\x00" in self.query
            or self.top_n > len(self.documents)
            or len({doc.chunk_id for doc in self.documents}) != len(self.documents)
        ):
            raise ValueError("重排身份、查询或候选数量无效")
        try:
            self.query.encode()
        except UnicodeError:
            raise ValueError("重排问题包含无效字符") from None
        versions: dict[UUID, tuple[UUID, UUID, UUID, str]] = {}
        for doc in self.documents:
            binding = doc.document_id, doc.generation_id, doc.chunk_set_id, doc.classification
            if (
                self.object_id == doc.document_id
                or versions.setdefault(doc.version_id, binding) != binding
            ):
                raise ValueError("重排对象或原版绑定冲突")
        return self

    def digest(self, profile: ModelProfile) -> str:
        """绑定本次动作、根运行、问题和有序候选，以及批准的模型和价格版本。

        只与已登记的意图比较。追踪号与凭据另行核对，避免换追踪号绕过动作幂等。
        """
        canonical = json.dumps(
            [
                str(profile.profile_id),
                profile.revision,
                profile.provider_ref,
                profile.external_model_id or profile.model,
                profile.observed_provider_revision,
                profile.price_revision,
                self.model_dump(mode="json", exclude={"trace_id"}),
            ],
            sort_keys=True,
            separators=(",", ":"),
        )
        return sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True, slots=True, repr=False)
class RerankContext:
    """由运行时核验委派、根预算归属并一次性领取持久化动作后交付的票据。

    输入摘要来自先前登记的意图。批准映射按对象号和版本精确索引，
    同一原版的不同子片共享批准，不同对象不能借用同名版本的外发许可。
    """

    access: PgAccess
    root_run_id: UUID
    agent_ref: str
    purpose: str
    allowed_profiles: frozenset[UUID]
    should_cancel: Callable[[], bool]
    input_digest: str
    grant_ids: _Approvals


class _RerankAdapter(HttpxProviderAdapter):
    """沿用 M03 真实传输，在交给网关结算前收窄回执并检查计费依据。

    已受理但回执不可信的请求交由 M02 待对账，不能当作确定未调用而释放预留。
    """

    def execute(
        self,
        profile: ModelProfile,
        resolved: ResolvedProvider,
        payload: dict[str, Any],
        *,
        correlation_id: UUID | None = None,
        should_cancel: Callable[[], bool] | None = None,
        on_attempt: Callable[[int, str], None] | None = None,
    ) -> dict[str, Any]:
        """只接受固定模型的完整成功回执和明确的实际用量。

        供应商响应可能回显正文。仅保留验证后的数字、模型名和收据摘要，
        禁止把任意响应字段或未经处理的供应商请求号交给审计和账本。
        """
        if correlation_id is None or should_cancel is None:
            raise GatewayError(ErrorCode.AUTH_INVALID, "缺少重排动作或发送前授权探针")
        try:
            raw = super().execute(
                profile,
                resolved,
                payload,
                correlation_id=correlation_id,
                should_cancel=should_cancel,
                on_attempt=on_attempt,
            )
        except GatewayError as exc:
            # 区分明确拒绝与超时、断连、服务端故障及无法解析的成功响应。
            # 后者即使业务不采用结果，也不得按未发生处理。
            if exc.code == ErrorCode.MODEL_SCHEMA_INVALID or (
                exc.code == ErrorCode.PROVIDER_UNAVAILABLE
                and (
                    exc.retryable
                    or any(
                        d.type == "bad_request" and d.message in {"408", "499"} for d in exc.details
                    )
                )
            ):
                raise GatewayError(
                    ErrorCode.EFFECT_UNKNOWN, "重排调用结果未知，等待对账", correlation_id
                ) from None
            raise
        except DomainError:
            raise
        except Exception:
            # 传输层未分类异常也可能发生在请求发出后。异常对象可携带请求和密钥。
            raise GatewayError(
                ErrorCode.EFFECT_UNKNOWN, "重排传输异常，等待对账", correlation_id
            ) from None
        if (
            not isinstance(raw, dict)
            or raw.get("model") != payload["model"]
            or raw.get("model_revision", profile.observed_provider_revision)
            != profile.observed_provider_revision
            or raw.get("error") is not None
            or raw.get("partial", False) is not False
        ):
            raise GatewayError(ErrorCode.EFFECT_UNKNOWN, "重排回执身份不符", correlation_id)
        # M03 在普通结构错误时会释放预留。先调用同一能力校验器，确保缺项、
        # 重复索引、越界、非有限值等已受理异常能走未知费用分支。
        try:
            indices, scores = RerankerApiAdapter().validate_response(
                raw, len(payload["documents"]), payload["top_n"], correlation_id
            )
        except (DomainError, OverflowError):
            raise GatewayError(
                ErrorCode.EFFECT_UNKNOWN, "重排回执无效，等待对账", correlation_id
            ) from None
        usage = raw.get("usage")
        counts = [
            usage[key]
            for key in ("input_tokens", "prompt_tokens", "total_tokens")
            if isinstance(usage, dict) and key in usage
        ]
        if (
            not isinstance(usage, dict)
            or not counts
            or any(type(n) is not int or not 0 < n <= profile.effective_max_input() for n in counts)
            or len(set(counts)) != 1
            or any(
                type(usage[k]) is not int or usage[k] != 0
                for k in ("completion_tokens", "output_tokens")
                if k in usage
            )
        ):
            raise GatewayError(
                ErrorCode.EFFECT_UNKNOWN, "重排实际用量未确认，等待对账", correlation_id
            )
        receipt = raw.get("id")
        reference = f"internal:{correlation_id}"
        if isinstance(receipt, str) and receipt:
            reference = "sha256:" + sha256(receipt.encode(errors="surrogatepass")).hexdigest()
        return {
            "id": reference,
            "model": raw["model"],
            "usage": {"input_tokens": counts[0]},
            "results": [
                {"index": index, "score": score}
                for index, score in zip(indices, scores, strict=True)
            ],
        }


class GatewayReranker:
    """供 M16 使用的固定单画像路由，每次只允许一个受控重排动作。

    调用方负责按发布策略决定能否采用已有融合结果。此处不做本地推理、
    隐式重试、拆批或切换画像，也不在工作授权丢失时返回部分结果。
    """

    def __init__(
        self,
        profile: ModelProfile,
        *,
        engine: Engine,
        load_context: Callable[[RerankRequest], RerankContext],
        catalog: ProviderCatalog,
        prices: PriceRegistry,
        secrets: SecretProvider,
        limiter: RateLimiter,
        egress_policy: EgressPolicy,
        grants_loader: Callable[[UUID, UUID, str | None], list[EgressGrant]],
        region_allowlist: frozenset[str],
    ) -> None:
        """绑定已发布画像及真实治理端口，凭据和授权仅在工作期间读取。

        加载器必须按稳定动作号单次领取，不得在前一笔调用结果未知时重新签发。
        """
        if (
            profile.kind != ModelKind.RERANKER
            or not profile.profile_id.int
            or not (profile.provider_ref or "").strip()
            or not (profile.external_model_id or profile.model).strip()
        ):
            raise DomainError(ErrorCode.EGRESS_DENIED, "缺少已固定的重排画像或提供商")
        self._profile = profile
        self._engine = engine
        self._load = load_context
        self._catalog = catalog
        self._prices = prices
        self._budget = PgBudgetService(BudgetLedgerRepository(engine), prices)
        self._secrets = secrets
        self._limiter = limiter
        self._egress = egress_policy
        self._grants = grants_loader
        self._regions = region_allowlist

    @property
    def profile_id(self) -> UUID:
        """返回绑定画像编号。

        供调用方与当前发布清单核对。
        """
        return self._profile.profile_id

    @property
    def profile_revision(self) -> int:
        """返回绑定画像的精确修订。

        同名模型不得跨修订沿用授权。
        """
        return self._profile.revision

    def _approvals(self, req: RerankRequest, ctx: RerankContext) -> _Approvals:
        """核验工作意图及每个对象的专属批准集，复制后供本次发送复核。

        M01 的授权记录只携带版本字符串，不能直接用全体授权去匹配各个对象。
        """
        ref = req.request_id
        if not isinstance(ctx, RerankContext) or not isinstance(ctx.access, PgAccess):
            raise GatewayError(ErrorCode.AUTH_INVALID, "缺少已核验的重排票据", ref)
        access = ctx.access
        if (
            access.principal.tenant_id != req.tenant_id
            or access.project_id != req.project_id
            or access.principal.principal_id != req.actor_id
            or access.trace_id != req.trace_id
            or ctx.root_run_id != req.root_run_id
            or ctx.agent_ref != req.agent_ref
            or self.profile_id not in ctx.allowed_profiles
        ):
            raise GatewayError(ErrorCode.ACL_DENIED, "重排动作与当前工作票据不符", ref)
        expected = {(doc.document_id, str(doc.version_id)) for doc in req.documents}
        expected.add((req.object_id, req.object_version))
        if (
            not req.purpose.strip()
            or req.purpose == "*"
            or req.purpose != ctx.purpose
            or req.purpose not in self._profile.approved_purposes
            or req.digest(self._profile) != ctx.input_digest
            or not isinstance(ctx.grant_ids, Mapping)
            or set(ctx.grant_ids) != expected
        ):
            raise GatewayError(ErrorCode.EGRESS_DENIED, "重排意图、用途或批准范围不符", ref)
        approvals = {key: ctx.grant_ids[key] for key in sorted(expected)}
        used: set[UUID] = set()
        for ids in approvals.values():
            if (
                not isinstance(ids, frozenset)
                or not ids
                or any(not isinstance(item, UUID) or not item.int for item in ids)
                or not used.isdisjoint(ids)
            ):
                raise GatewayError(ErrorCode.EGRESS_DENIED, "缺少独立的版本外发批准", ref)
            used.update(ids)
        return approvals

    def _live(
        self, ctx: RerankContext, approvals: _Approvals, checkpoint: Callable[[], None]
    ) -> None:
        """短事务复核原问和每个原版的读权、外发权以及当前工作权限。

        调用方的检查点复核委派、发布、代际和正文证据。任一检查失败都属于
        工作条件失效，不能被视为可用既有融合结果降级的供应商错误。
        """
        try:
            checkpoint()
            if ctx.should_cancel():
                raise DomainError(ErrorCode.STALE_FENCE, "重排工作权已失效")
            with self._engine.begin() as conn:
                for resource, version in approvals:
                    ctx.access.authorize(conn, resource, Action.READ, version)
                    ctx.access.authorize(conn, resource, Action.EGRESS, version)
        except DomainError as exc:
            raise DomainError(exc.code, "重排工作条件复核未通过", retryable=False) from None
        except Exception:
            raise DomainError(
                ErrorCode.DEPENDENCY_UNAVAILABLE, "重排工作条件无法复核", retryable=False
            ) from None

    def _resolve(self, req: RerankRequest) -> ResolvedProvider:
        """解析真实目录并要求提供商明确批准用途和区域。

        目录停用归为提供商不可用，禁止内联端点或以通配批准绕过用途限制。
        """
        try:
            resolved = self._catalog.resolve(self._profile)
        except DomainError as exc:
            raise GatewayError(
                exc.code, "重排提供商目录不可用或出站被拒绝", req.request_id, retryable=False
            ) from None
        provider = resolved.provider
        if (
            provider is None
            or req.purpose not in provider.approved_purposes
            or not provider.region
            or provider.region not in self._regions
            or resolved.endpoint.region not in (None, provider.region)
        ):
            raise GatewayError(ErrorCode.EGRESS_DENIED, "重排提供商审批不匹配", req.request_id)
        return resolved

    def _check_price(self, ref: UUID) -> None:
        """核验 M02 微单位可精确表示重排单价和最坏预占金额。

        仅检验整笔预占无法排除实际用量结算时出现小数精度损失。
        """
        profile = self._profile
        try:
            for inputs, outputs in (
                (1, 0),
                (profile.effective_max_input(), profile.effective_max_output()),
            ):
                cost = self._prices.cost_of_revision(
                    self.profile_id, profile.price_revision, inputs, outputs
                )
                to_minor(cost.amount)
        except (ValueError, ArithmeticError):
            raise GatewayError(
                ErrorCode.PRICE_UNKNOWN, "重排单价或预占金额无法精确入账", ref
            ) from None

    def _invoke(
        self,
        req: RerankRequest,
        ctx: RerankContext,
        level: DataLevel,
        checkpoint: Callable[[], None],
    ) -> CapabilityModelResponse:
        """只向 M03 登记本次固定画像，逐项复核批准后执行一次调用。

        M03 的单对象字段保留原问题版本。文档使用自己的原版批准，在预占前
        和实际拨号前分别核验，不把多个版本拼接成一个虚构的授权对象。
        """
        ref = req.request_id
        approvals = self._approvals(req, ctx)
        self._live(ctx, approvals, checkpoint)
        self._check_price(ref)
        resolved = self._resolve(req)
        provider_ref = self._profile.provider_ref
        if resolved.provider is None or not provider_ref:
            raise GatewayError(ErrorCode.EGRESS_DENIED, "缺少受信提供商", ref)
        catalog = ProviderCatalog(
            EndpointRegistry([resolved.endpoint]), {provider_ref: resolved.provider}
        )
        question = req.object_id, req.object_version

        def current(
            tenant: UUID, actor: UUID, purpose: str | None, *, before_send: bool = False
        ) -> list[EgressGrant]:
            """按批准集过滤主库中仍生效的授权，整批采用最严格的血缘分级。

            预占前由标准治理端口核验问题，实际发送前的复核同时包含问题与原版。
            """
            if (tenant, actor, purpose) != (req.tenant_id, req.actor_id, req.purpose):
                raise GatewayError(ErrorCode.ACL_DENIED, "重排外发主体不符", ref)
            try:
                grants = self._grants(tenant, actor, purpose)
            except DomainError as exc:
                raise DomainError(exc.code, "重排批准加载失败", retryable=False) from None
            except Exception:
                raise DomainError(
                    ErrorCode.DEPENDENCY_UNAVAILABLE, "重排批准不可用", retryable=False
                ) from None
            query_grants: list[EgressGrant] = []
            for key, ids in approvals.items():
                selected = [g for g in grants if g.grant_id in ids and g.object_version == key[1]]
                if key == question:
                    query_grants = selected
                    if not before_send:
                        continue
                decision = self._egress.evaluate(
                    grants=selected,
                    data_level=level,
                    destination=resolved.endpoint.base_url,
                    purpose=req.purpose,
                    object_version=key[1],
                    tenant_id=tenant,
                    subject_id=actor,
                )
                if not decision.allowed or decision.grant_id not in ids:
                    raise GatewayError(ErrorCode.EGRESS_DENIED, "重排对象外发被拒绝", ref)
            return query_grants

        def probe() -> bool:
            """在 M03 已完成预占后、传输层尚未发送时再次复核。

            此时已知没有发送，明确拒绝抛出领域错误让 M03 释放未用预留。
            """
            self._live(ctx, approvals, checkpoint)
            if self._resolve(req) != resolved:
                raise GatewayError(ErrorCode.EGRESS_DENIED, "重排目的地审批已变化", ref)
            current(req.tenant_id, req.actor_id, req.purpose, before_send=True)
            return False

        policy = StandardGovernancePort(
            egress_policy=self._egress,
            grants_loader=current,
            budget_service=self._budget,
            prices=self._prices,
            audit_writer=_BatchAudit(self._engine, ctx.access, ref),
            rate_limiter=self._limiter,
            catalog=catalog,
            region_allowlist=set(self._regions),
        ).build()
        profiles = [self._profile]
        gateway = ModelGateway(
            _RerankAdapter(self._secrets, max_retries=0),
            profiles,
            self._prices,
            policy,
            self._secrets,
            catalog=catalog,
            route_policy=RoutePolicy(
                profiles, explicit_whitelist={ctx.agent_ref: {self.profile_id}}
            ),
        )
        model_request = ModelRequest(
            request_id=ref,
            tenant_id=req.tenant_id,
            principal_id=req.actor_id,
            agent_ref=ctx.agent_ref,
            profile_id=self.profile_id,
            kind=ModelKind.RERANKER,
            payload={
                "query": req.query,
                "documents": [doc.text for doc in req.documents],
                "top_n": req.top_n,
            },
            data_level=level,
            purpose=ctx.purpose,
            object_version=req.object_version,
            trace_id=req.trace_id,
            root_run_id=ctx.root_run_id,
        )
        reply = gateway.invoke(model_request, should_cancel=probe)
        # 远端等待期间不持有主库权限锁。先完成结算，再拒绝交付已被撤权的结果。
        self._live(ctx, approvals, checkpoint)
        if not isinstance(reply, CapabilityModelResponse):
            raise GatewayError(ErrorCode.BUDGET_PENDING, "缺少重排结算回执", ref)
        return reply

    def rerank(
        self, request: RerankRequest, *, checkpoint: Callable[[], None]
    ) -> tuple[tuple[int, float], ...]:
        """仅返回已结算且逐项核验的零基索引与外部分数，保留供应商原序。

        业务方只能按 M03 允许的网关失败分类判断可否降级。工作条件失效、
        审批拒绝或费用待核对时不得据此继续交付证据。
        """
        if not isinstance(request, RerankRequest):
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "重排输入类型无效")
        try:
            req = RerankRequest.model_validate(request)
        except ValidationError:
            raise DomainError(ErrorCode.MODEL_SCHEMA_INVALID, "重排输入无效") from None
        ref = req.request_id
        profile = self._profile
        levels = {DataLevel(doc.classification) for doc in req.documents}
        levels.add(DataLevel(req.classification))
        if not levels <= {DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL}:
            raise GatewayError(ErrorCode.DATA_RESTRICTED, "受限数据禁止普通重排外发", ref)
        level = DataLevel.D2_INTERNAL if DataLevel.D2_INTERNAL in levels else DataLevel.D1_PUBLIC
        if profile.data_classes and level not in profile.data_classes:
            raise GatewayError(ErrorCode.DATA_RESTRICTED, "分级超出重排画像许可", ref)
        limit = profile.effective_max_input()
        if profile.context_window is not None:
            limit = min(limit, profile.context_window)
        if len(req.query.encode()) + sum(len(doc.text.encode()) for doc in req.documents) > limit:
            raise GatewayError(ErrorCode.DOC_LIMIT, "重排输入超过固定画像窗口", ref)
        try:
            ctx = self._load(req)
        except DomainError as exc:
            raise DomainError(exc.code, "重排工作票据未获授权", retryable=False) from None
        except Exception:
            raise DomainError(
                ErrorCode.DEPENDENCY_UNAVAILABLE, "重排工作票据不可用", retryable=False
            ) from None
        try:
            reply = self._invoke(req, ctx, level, checkpoint)
        except GatewayError as exc:
            raise GatewayError(exc.code, "重排网关未放行结果", ref, retryable=False) from None
        except DomainError as exc:
            raise DomainError(exc.code, "重排工作授权或结算失败", retryable=False) from None
        except SQLAlchemyError:
            raise DomainError(
                ErrorCode.DEPENDENCY_UNAVAILABLE, "重排授权或预算存储不可用", retryable=False
            ) from None
        except Exception:
            raise DomainError(
                ErrorCode.DEPENDENCY_UNAVAILABLE, "重排调用状态无法确认", retryable=False
            ) from None
        if (
            reply.usage_status != "settled"
            or reply.cost is None
            or reply.usage_source != "provider"
            or reply.price_revision != profile.price_revision
            or reply.input_tokens <= 0
            or reply.output_tokens != 0
        ):
            raise GatewayError(ErrorCode.BUDGET_PENDING, "重排费用尚未确认", ref)
        indices, scores = reply.rerank_indices, reply.scores
        if (
            reply.partial
            or reply.request_id != ref
            or reply.profile_id != self.profile_id
            or reply.model != (profile.external_model_id or profile.model)
            or reply.batch_size != len(req.documents)
            or indices is None
            or scores is None
            or len(indices) != req.top_n
            or len(scores) != req.top_n
            or len(set(indices)) != req.top_n
            or any(not 0 <= index < len(req.documents) for index in indices)
            or not all(isfinite(score) for score in scores)
        ):
            raise GatewayError(ErrorCode.MODEL_SCHEMA_INVALID, "重排回执与批次不符", ref)
        return tuple(zip(indices, scores, strict=True))
