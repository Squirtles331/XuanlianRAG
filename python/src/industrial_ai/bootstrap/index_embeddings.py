"""将受权的索引批次交给 M03 的独立单画像路由。

调用票据来自服务端。M01 在每批出站前检查主体与精确版本外发授权，
M02 用已存在的根预算预占、结算或登记未知费用。索引器不能自行发放授权。
"""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.indexing.contracts import EmbeddingBatch, EmbeddingSpace, Vector
from industrial_ai.platform.model_gateway import (
    CapabilityModelResponse,
    EmbeddingApiAdapter,
    EndpointRegistry,
    GatewayError,
    HttpxProviderAdapter,
    ModelGateway,
    ModelKind,
    ModelProfile,
    ModelRequest,
    ProviderCatalog,
    RateLimiter,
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


def embedding_space(profile: ModelProfile, *, security_domain: UUID) -> EmbeddingSpace:
    """仅按已登记的外部画像确定空间，缺少供应商修订时拒绝建立索引。

    绑定供应商目录引用和实际发送的外部模型名，避免用显示名称判断兼容性。
    """
    meta = profile.embedding_space_meta()
    if not meta or not profile.provider_ref or not meta.observed_provider_revision:
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "缺少已固定的外部向量画像或供应商修订")
    try:
        return EmbeddingSpace.model_validate(
            dict(
                profile_id=profile.profile_id,
                profile_revision=profile.revision,
                provider=profile.provider_ref,
                model=profile.external_model_id or profile.model,
                model_revision=meta.observed_provider_revision,
                name=meta.space,
                dimensions=meta.dimensions,
                metric=meta.metric,
                security_domain=security_domain,
            )
        )
    except ValidationError:
        raise DomainError(ErrorCode.EMBED_SPACE_MISMATCH, "向量画像的空间参数无效") from None


@dataclass(frozen=True, slots=True, repr=False)
class EmbeddingContext:
    """工作进程逐批核验委派、发布清单、根预算归属和租约后交付的上下文。

    禁止由 HTTP 参数、消息体或文档内容拼装。白名单来自已发布的 Agent 配置。
    """

    access: PgAccess
    root_run_id: UUID
    security_domain: UUID
    agent_ref: str
    purpose: str
    allowed_profiles: frozenset[UUID]
    should_cancel: Callable[[], bool]


@dataclass(frozen=True, slots=True, repr=False)
class _BatchAudit:
    """将标准治理端口的调用事件写入 M01 主库审计表。

    不记录供应商响应、输入、自由文本原因或错误堆栈。批次号串联代际与模型调用。
    """

    engine: Engine
    access: PgAccess
    batch_id: UUID

    def record(
        self,
        *,
        tenant_id: UUID,
        actor_id: UUID,
        trace_id: UUID,
        action: str,
        allowed: bool,
        **_: Any,
    ) -> None:
        """复核审计主体，拒绝不同租户或请求复用审计上下文。

        独立短事务确保拒绝记录不随业务失败回滚。
        """
        principal = self.access.principal
        if (tenant_id, actor_id, trace_id) != (
            principal.tenant_id,
            principal.principal_id,
            self.access.trace_id,
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "向量调用审计上下文不匹配")
        with self.engine.begin() as conn:
            self.access.audit(
                conn, action, self.batch_id, allowed=allowed, reason="ALLOW" if allowed else "DENY"
            )


class _IndexAdapter(HttpxProviderAdapter):
    """复用 M03 的真实 HTTP 传输，保留已发出但计费未知的调用。

    超时、断线和服务端失败不能通过自动重发或释放预算伪装成未发生的调用。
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
        """只有带明确模型身份的成功响应可进入向量校验。

        不允许借用画像的默认模型名补齐供应商未返回的模型名。
        """
        if correlation_id is None:
            raise GatewayError(ErrorCode.AUTH_INVALID, "缺少向量批次编号")
        try:
            raw = super().execute(
                profile,
                resolved,
                payload,
                correlation_id=correlation_id,
                should_cancel=should_cancel,
                on_attempt=on_attempt,
            )
        except DomainError as exc:
            if exc.code == ErrorCode.MODEL_SCHEMA_INVALID or (
                exc.code == ErrorCode.PROVIDER_UNAVAILABLE and exc.retryable
            ):
                raise GatewayError(
                    ErrorCode.EFFECT_UNKNOWN, "向量调用结果未知，等待费用对账", correlation_id
                ) from None
            raise
        if (
            not isinstance(raw, dict)
            or raw.get("model") != payload["model"]
            or raw.get("model_revision", profile.observed_provider_revision)
            != profile.observed_provider_revision
        ):
            raise GatewayError(
                ErrorCode.EFFECT_UNKNOWN, "外部模型回执不匹配，等待对账", correlation_id
            )
        # 供应商已接受请求。M03 在规范化阶段碰到结构错误会释放预留，故先用
        # 同一个能力适配器校验；失败显式标记未知，保留 M02 预留供后续对账。
        try:
            vectors, _ = EmbeddingApiAdapter().validate_response(
                raw, profile, len(payload["input"]), correlation_id
            )
        except (DomainError, OverflowError):
            raise GatewayError(
                ErrorCode.EFFECT_UNKNOWN, "向量结果无效，等待费用对账", correlation_id
            ) from None
        usage = raw.get("usage")
        counts = {
            key: usage[key]
            for key in ("prompt_tokens", "input_tokens", "total_tokens")
            if isinstance(usage, dict) and key in usage
        }
        # 向量不计输出 token。拒绝将缺失、冲突或超过预占窗口的用量作为
        # 真实结算回执，避免把估算金额误记为供应商实际费用。
        if (
            not counts
            or any(
                type(n) is not int or not 0 < n <= profile.effective_max_input()
                for n in counts.values()
            )
            or len(set(counts.values())) != 1
        ):
            raise GatewayError(
                ErrorCode.EFFECT_UNKNOWN, "向量用量未确认，等待费用对账", correlation_id
            )
        # M03 会在回执键后追加批次 UUID。只传固定长度摘要，避免原始 id
        # 夹带正文或令牌进入账本。未返回供应商编号时明示使用内部批次号。
        receipt = raw.get("id")
        reference = f"internal:{correlation_id}"
        if isinstance(receipt, str) and receipt:
            reference = "sha256:" + sha256(receipt.encode(errors="surrogatepass")).hexdigest()
        return {
            "id": reference,
            "model": raw["model"],
            "usage": counts,
            "data": [{"index": i, "embedding": row} for i, row in enumerate(vectors)],
        }


class GatewayEmbeddings:
    """索引专用的 M03 网关装配，所有外发均要求当前身份和独立授权。

    限流器、价格和提供商目录在各批之间共享。每批单独构造审计和路由，
    避免并发任务串用主体或在失败后换到另一个同维度的模型。
    """

    def __init__(
        self,
        profile: ModelProfile,
        *,
        security_domain: UUID,
        engine: Engine,
        load_context: Callable[[EmbeddingBatch], EmbeddingContext],
        catalog: ProviderCatalog,
        prices: PriceRegistry,
        secrets: SecretProvider,
        limiter: RateLimiter,
        egress_policy: EgressPolicy,
        grants_loader: Callable[[UUID, UUID, str | None], list[EgressGrant]],
        region_allowlist: frozenset[str],
    ) -> None:
        """绑定服务端发布的画像、审批和预算端口，不创建额度或默认凭据。

        仅在调用时取密钥和加载授权。模型输入按画像窗口和 UTF-8 字节保守限批。
        """
        self.space = embedding_space(profile, security_domain=security_domain)
        self.batch_limit = min(512, profile.effective_batch_limit)
        self.input_limit = profile.effective_max_input()
        if profile.context_window is not None:
            self.input_limit = min(self.input_limit, profile.context_window)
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

    def _gateway(self, batch: EmbeddingBatch, ctx: EmbeddingContext) -> ModelGateway:
        """将受信工作票据与文档、主体及画像绑定，然后创建单画像网关。

        同名向量空间也可能使用不同的模型修订。只向路由器登记当前固定画像，
        防止 M03 按空间名、维度和距离选出另一条可回退路由。
        """
        access = ctx.access
        if (
            access.principal.tenant_id != batch.tenant_id
            or access.project_id != batch.project_id
            or access.principal.principal_id != batch.actor_id
            or access.trace_id != batch.trace_id
            or ctx.security_domain != self.space.security_domain
            or not ctx.root_run_id.int
            or not ctx.agent_ref.strip()
            or self.space.profile_id not in ctx.allowed_profiles
        ):
            raise GatewayError(ErrorCode.ACL_DENIED, "索引批次与有效工作票据不匹配", batch.batch_id)
        if (
            not ctx.purpose.strip()
            or ctx.purpose == "*"
            or ctx.purpose not in self._profile.approved_purposes
        ):
            raise GatewayError(ErrorCode.EGRESS_DENIED, "画像未授权该索引用途", batch.batch_id)
        if ctx.should_cancel():
            raise GatewayError(ErrorCode.STALE_FENCE, "索引批次工作权已失效", batch.batch_id)
        with self._engine.begin() as conn:
            access.authorize(conn, batch.document_id, Action.READ, str(batch.version_id))
        # M02 账本只接受可精确表示的微单位。最坏预占能整数入账，并不表示
        # 任意实际 token 数也能结算。分别校验单个输入 token 和整笔预占。
        try:
            for inputs, outputs in (
                (1, 0),
                (self._profile.effective_max_input(), self._profile.effective_max_output()),
            ):
                cost = self._prices.cost_of_revision(
                    self.space.profile_id, self._profile.price_revision, inputs, outputs
                )
                to_minor(cost.amount)
        except (ValueError, ArithmeticError):
            raise GatewayError(
                ErrorCode.PRICE_UNKNOWN, "向量单价或预占金额无法精确入账", batch.batch_id
            ) from None
        # 网关与授权端口会分别解析提供商。固定本批次的注册表快照，防止并发更新
        # 后用于检查授权和实际发出请求的目的地不同。下一批重新解析并检查停用状态。
        resolved = self._catalog.resolve(self._profile)
        if resolved.provider is None or ctx.purpose not in resolved.provider.approved_purposes:
            raise GatewayError(ErrorCode.EGRESS_DENIED, "提供商未批准索引用途", batch.batch_id)
        catalog = ProviderCatalog(
            EndpointRegistry([resolved.endpoint]), {self.space.provider: resolved.provider}
        )
        # 外发必须同时经过 M01 的精确版本授权和 M02 已有根预算，不能把目录读权
        # 当作外发许可。禁止给失败批次分配新的根任务来绕过原有预算。
        policy = StandardGovernancePort(
            egress_policy=self._egress,
            grants_loader=self._grants,
            budget_service=self._budget,
            prices=self._prices,
            audit_writer=_BatchAudit(self._engine, access, batch.batch_id),
            rate_limiter=self._limiter,
            catalog=catalog,
            region_allowlist=set(self._regions),
        ).build()
        profiles = [self._profile]
        route = RoutePolicy(profiles, explicit_whitelist={ctx.agent_ref: set(ctx.allowed_profiles)})
        return ModelGateway(
            _IndexAdapter(self._secrets, max_retries=0),
            profiles,
            self._prices,
            policy,
            self._secrets,
            catalog=catalog,
            route_policy=route,
        )

    def embed(self, space: EmbeddingSpace, batch: EmbeddingBatch) -> tuple[Vector, ...]:
        """只发子片原文，按原输入顺序交回通过核验的向量。

        批次编号沿用投递意图的稳定编号。M03 的能力适配器校验并恢复供应商
        index 顺序，此处复核空间、批量、计费回执与模型身份，再交给 M15。
        """
        ref = batch.batch_id
        if space != self.space:
            raise GatewayError(ErrorCode.EMBED_SPACE_MISMATCH, "索引请求的向量空间不匹配", ref)
        if (
            len(batch.texts) > self.batch_limit
            or sum(len(value.encode()) for value in batch.texts) > self.input_limit
        ):
            raise GatewayError(ErrorCode.DOC_LIMIT, "索引批次超过画像输入上限", ref)
        level = DataLevel(batch.classification)
        if level not in (DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL) or (
            self._profile.data_classes and level not in self._profile.data_classes
        ):
            raise GatewayError(ErrorCode.DATA_RESTRICTED, "资料分级不允许向量外发", ref)
        try:
            ctx = self._load(batch)
            if not isinstance(ctx, EmbeddingContext) or not isinstance(ctx.access, PgAccess):
                raise GatewayError(ErrorCode.AUTH_INVALID, "缺少受信索引票据", ref)
            gateway = self._gateway(batch, ctx)
            request = ModelRequest(
                request_id=ref,
                tenant_id=batch.tenant_id,
                principal_id=batch.actor_id,
                agent_ref=ctx.agent_ref,
                profile_id=space.profile_id,
                kind=ModelKind.EMBEDDING,
                payload={"input": list(batch.texts)},
                data_level=level,
                purpose=ctx.purpose,
                object_version=str(batch.version_id),
                trace_id=batch.trace_id,
                root_run_id=ctx.root_run_id,
            )
            reply = gateway.invoke(request, should_cancel=ctx.should_cancel)
        except SQLAlchemyError:
            raise GatewayError(
                ErrorCode.DEPENDENCY_UNAVAILABLE, "向量授权或预算存储不可用", ref
            ) from None
        if not isinstance(reply, CapabilityModelResponse):
            raise GatewayError(ErrorCode.EMBED_SPACE_MISMATCH, "缺少向量能力回执", ref)
        if (
            reply.usage_status != "settled"
            or reply.cost is None
            or reply.usage_source != "provider"
        ):
            raise GatewayError(ErrorCode.BUDGET_PENDING, "向量批次尚未结算", ref)
        if (
            reply.partial
            or reply.request_id != ref
            or reply.profile_id != space.profile_id
            or reply.model != space.model
            or reply.price_revision != self._profile.price_revision
            or reply.embedding_space != self._profile.embedding_space_meta()
            or reply.batch_size != len(batch.chunk_ids)
            or reply.vectors is None
            or len(reply.vectors) != len(batch.chunk_ids)
            or any(
                len(v) != space.dimensions or not all(isfinite(x) for x in v) for v in reply.vectors
            )
        ):
            raise GatewayError(ErrorCode.EMBED_SPACE_MISMATCH, "向量回执与锁定批次不符", ref)
        return tuple(tuple(row) for row in reply.vectors)
