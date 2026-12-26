"""M03 治理端口装配（WP-016：M01 外发 + M02 预算/配额 + 审计，全部端口注入）。

M03-R01 规定网关依赖 M01/M02「不是直接 import，端口注入」。本模块把已
构造好的 M01/M02/审计对象适配为网关治理端口（GatewayPolicyPort）：
- M01 外发：egress_policy.evaluate（grants 经注入 loader；数据分级/
  目的地/用途/对象版本/主体/区域全匹配，fail-closed）；
- M02 预算：budget_service reserve/settle/release/settle_unknown——
  最坏费用原子预占、实际用量结算（幂等回执）、失败释放、未知转 PENDING；
- 配额：rate_limiter acquire/release（速率 + 并发，扣减一致）；
- 审计：audit_writer.record（append-only，细节脱敏）。
本模块只 import M01/M02 的契约值对象（resources.contracts/security 契约），
不 import 其实现模块；M01/M02 对象一律以注入参数传入（鸭子类型）。
"""
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway.contracts import ModelProfile, ModelRequest
from industrial_ai.platform.resources.contracts import (
    Money,
    ReservationStatus,
    UsageReceipt,
)


class StandardGovernancePort:
    """标准治理端口：把注入的 M01/M02/审计对象装配为网关端口。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        egress_policy: Any,
        grants_loader: Callable[[UUID, UUID, str | None], list[Any]],
        budget_service: Any,
        prices: Any,
        audit_writer: Any,
        rate_limiter: Any,
        catalog: Any,
        region_allowlist: set[str] | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        """绑定 M01/M02/审计对象（全部注入，本模块不直接耦合实现）。

        参数:
            egress_policy: M01 EgressPolicy（evaluate 方法）。
            grants_loader: (tenant_id, subject_id, purpose) → EgressGrant 列表。
            budget_service: M02 BudgetService（reserve/settle/release/settle_unknown）。
            prices: M02 PriceRegistry（current/cost_of）。
            audit_writer: M01 AuditWriter（record 方法）。
            rate_limiter: M03 RateLimiter（acquire/release）。
            catalog: ProviderCatalog（端点/提供商解析）。
            region_allowlist: 批准区域集合（None=缺省拒绝一切外发——F3 整改，
                生产必须显式提供；不再允许缺省跳过校验）。
            now_fn: 审计时间源（None 时用 UTC 当前时间）。
        """
        self._egress_policy = egress_policy
        self._grants_loader = grants_loader
        self._budget = budget_service
        self._prices = prices
        self._audit = audit_writer
        self._limiter = rate_limiter
        self._catalog = catalog
        self._regions = region_allowlist
        self._now = now_fn or (lambda: datetime.now(UTC))

    def build(self) -> Any:
        """装配并返回网关治理端口（闭包绑定本实例注入对象）。

        返回:
            GatewayPolicyPort: 已装配端口（延迟 import 避免网关反向依赖）。
        """
        from industrial_ai.platform.model_gateway.gateway import GatewayPolicyPort

        return GatewayPolicyPort(
            egress_checker=self._egress,
            budget_checker=self._budget_check,
            reserve=self._reserve,
            settle=self._settle,
            release=self._release,
            settle_pending=self._settle_pending,
            audit=self._audit_event,
            quota_acquire=self._quota_acquire_wrap,
            quota_release=self._quota_release_wrap,
            record_attempt=self._record_attempt,
        )

    def _quota_acquire_wrap(
        self, tenant_id: UUID, profile: ModelProfile
    ) -> None:
        """配额占用（先按画像注册配额，再占用；未注册拒绝——fail-closed）。

        参数:
            tenant_id: 租户。
            profile: 模型画像。

        异常:
            DomainError: QUOTA_EXCEEDED/RATE_LIMIT（限流器判定）。
        """
        self._limiter.configure(tenant_id, profile)
        self._limiter.acquire(tenant_id, profile)

    def _quota_release_wrap(
        self, tenant_id: UUID, profile: ModelProfile
    ) -> None:
        """配额释放（与占用严格对称）。

        参数:
            tenant_id: 租户。
            profile: 模型画像。
        """
        self._limiter.release(tenant_id, profile)

    def _egress(self, request: ModelRequest, profile: ModelProfile) -> None:
        """M01 外发判定：分级/目的地/用途/版本/主体/区域全匹配，fail-closed。

        参数:
            request: 模型请求。
            profile: 模型画像。

        异常:
            DomainError: EGRESS_DENIED/DATA_RESTRICTED（M01 判定拒绝）。
        """
        resolved = self._catalog.resolve(profile)
        # F9 生产硬闸：内联端点（无提供商画像批准）禁止经生产治理端口外发——
        # 生产必须注入已发布 ProviderProfile，缺省内联目录/通配用途不得
        # 静默绕过审批；原始 GatewayPolicyPort（测试基线）不受此闸约束。
        if resolved.provider is None:
            raise DomainError(
                ErrorCode.EGRESS_DENIED,
                "内联端点未获提供商批准（生产禁止）",
                retryable=False,
            )
        # 区域批准（F3 整改）：白名单缺省（None）即拒绝一切外发，不再跳过
        # 校验；未知区域（None）同样拒绝（fail-closed）。
        region = (
            resolved.provider.region
            if resolved.provider is not None
            else resolved.endpoint.region
        )
        if self._regions is None:
            raise DomainError(
                ErrorCode.EGRESS_DENIED,
                "区域白名单未配置，外发默认拒绝",
                retryable=False,
            )
        if region not in self._regions:
            raise DomainError(
                ErrorCode.EGRESS_DENIED,
                "提供商区域未获批准",
                retryable=False,
            )
        subject = request.principal_id
        if subject is None:
            # 调用主体缺失：外发默认拒绝（不可自证身份）。
            raise DomainError(
                ErrorCode.EGRESS_DENIED,
                "调用主体缺失，外发拒绝",
                retryable=False,
            )
        grants = self._grants_loader(request.tenant_id, subject, request.purpose)
        decision = self._egress_policy.evaluate(
            grants=grants,
            data_level=request.data_level,
            destination=resolved.endpoint.base_url,
            purpose=request.purpose or "general",
            object_version=request.object_version or f"profile:{profile.revision}",
            tenant_id=request.tenant_id,
            subject_id=subject,
            now=self._now(),
        )
        # 放行决策显式审计（拒绝由网关统一审计；M01 拒绝路径自身不记录原文）。
        self._audit_event(
            "egress.authorize",
            True,
            f"外发放行 grant={decision.grant_id}",
            details={"purpose": request.purpose or "general"},
            request=request,
        )

    def _budget_check(self, request: ModelRequest, profile: ModelProfile) -> None:
        """M02 预算前置校验：画像声明的价格 revision 必须当前有效。

        参数:
            request: 模型请求。
            profile: 模型画像。

        异常:
            DomainError: PRICE_UNKNOWN（价格未知，禁止付费调用）。
        """
        # WP-017：按画像声明的 price_revision 精确校验（未知/过期/错配均拒绝），
        # 不用「当前最新版本」悄悄替换画像价格引用。
        self._prices.revision(profile.profile_id, profile.price_revision)

    def _cost_for(
        self, profile: ModelProfile, input_tokens: int, output_tokens: int
    ) -> Money:
        """按画像 price_revision 计算费用（Decimal + 价格版本币种，禁 float）。

        参数:
            profile: 模型画像（price_revision 唯一）。
            input_tokens: 实际输入 token（Embedding/Rerank 为计费 token）。
            output_tokens: 实际输出 token（Embedding/Rerank 为 0）。

        返回:
            Money: 按画像价格 revision 计算的金额与币种。

        异常:
            DomainError: PRICE_UNKNOWN——声明价格版本未知或已过期。
        """
        price = self._prices.revision(profile.profile_id, profile.price_revision)
        amount = (
            Decimal(input_tokens) / Decimal(1000) * price.input_per_1k
            + Decimal(output_tokens) / Decimal(1000) * price.output_per_1k
        )
        return Money(amount=amount, currency=price.currency)

    def _reserve(self, request: ModelRequest, profile: ModelProfile) -> Any:
        """M02 最坏费用原子预占（worst_input + max_output，含价格版本）。

        D-034-02：显式传画像声明的 price_revision，M02 按该版本计价并写预留行
        （不得用 prices.current() 最新版顶替；与响应 cost/usage_receipt 同口径）。

        参数:
            request: 模型请求。
            profile: 模型画像。

        返回:
            BudgetReservation: 预留（供 settle/release/pending 引用）。

        异常:
            DomainError: PRICE_UNKNOWN/QUOTA_EXCEEDED（M02 原子判定）。
        """
        return self._budget.reserve(
            tenant_id=request.tenant_id,
            root_run_id=request.root_run_id or request.request_id,
            model_profile_id=profile.profile_id,
            worst_input_tokens=profile.effective_max_input(),
            worst_output_tokens=profile.effective_max_output(),
            call_count=1,
            parent_reservation_id=request.reservation_id,
            price_revision=profile.price_revision,
        )

    def _settle(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        reservation: Any,
        response: Any,
    ) -> Any:
        """M02 实际用量结算：幂等回执（provider 请求 ID 唯一键，不重复扣款）。

        参数:
            request: 模型请求。
            profile: 模型画像。
            reservation: 预留。
            response: 规范化响应（实际 token 用量）。

        返回:
            UsageReceipt: 已结算回执。

        异常:
            DomainError: QUOTA_EXCEEDED（预留终态）/PRICE_UNKNOWN。
        """
        # 与网关响应的成本口径一致：按画像声明的 price_revision 精确结算，
        # 避免 registry 追加新版本后把旧画像的用量按新价格计费。
        cost = self._cost_for(
            profile, response.input_tokens, response.output_tokens
        )
        receipt = UsageReceipt(
            tenant_id=request.tenant_id,
            reservation_id=reservation.reservation_id,
            actual_tokens=response.input_tokens + response.output_tokens,
            actual_cost=cost,
            status=ReservationStatus.RESERVED,
            provider_receipt_ref=response.provider_request_id,
            created_at=self._now(),
        )
        # 幂等键：provider 请求 ID（无则内部稳定 ID）+ 请求 ID，重复响应不重复计费。
        provider_key = response.provider_request_id or (
            "internal:" + str(response.response_id)
        )
        return self._budget.settle(
            receipt, idempotency_key=f"{provider_key}:{request.request_id}"
        )

    def _release(self, request: ModelRequest, profile: ModelProfile, reservation: Any) -> None:
        """M02 失败释放未用预留（仅 RESERVED 可释放，终态由 M02 拒绝）。

        参数:
            request: 模型请求。
            profile: 模型画像。
            reservation: 预留。
        """
        self._budget.release(reservation.reservation_id)

    def _settle_pending(
        self, request: ModelRequest, profile: ModelProfile, reservation: Any, reason: str
    ) -> None:
        """M02 未知费用转 PENDING 对账（流中断/取消：绝不伪造零成本）。

        参数:
            request: 模型请求。
            profile: 模型画像。
            reservation: 预留。
            reason: 未知原因（可诊断，不含原文）。
        """
        self._budget.settle_unknown(reservation.reservation_id)

    def _record_attempt(
        self,
        request: ModelRequest,
        profile: ModelProfile,
        reservation: Any,
        attempt_no: int,
        reason: str,
    ) -> None:
        """中间尝试对账登记（F6 整改：审计必写；M02 对账口径扩展接入点）。

        审计 append-only 记录每次被放弃的中间尝试（未知费用可追溯）；
        M02 侧落账依赖已验收 M02 的 attempt 对账扩展（基线旧版无该口径，
        duck-typed 调用，合并后按已验收签名对接）——代码侧先行登记，绝不
        伪造零费用。

        参数:
            request: 模型请求。
            profile: 模型画像。
            reservation: 预留（None 时仅审计，不触 M02）。
            attempt_no: 尝试序号（1 起）。
            reason: 可诊断分类（timeout/network/server_error/rate_limit/…）。
        """
        self._audit_event(
            "model_gateway.attempt",
            False,
            f"中间尝试失败 attempt={attempt_no}: {reason}",
            details={"attempt_no": attempt_no, "reason": reason},
            request=request,
        )
        if reservation is None:
            return
        hook = getattr(self._budget, "record_attempt", None)
        if callable(hook):
            # 已验收 M02 的对账口径扩展（reservation_id, attempt_no, reason）；
            # 合并时若签名不同，以已验收版为准由 A02 安排对接调整。
            hook(reservation.reservation_id, attempt_no, reason)

    def _audit_event(
        self,
        action: str,
        allowed: bool,
        reason: str,
        details: dict[str, Any] | None = None,
        request: ModelRequest | None = None,
    ) -> None:
        """审计记录（append-only，细节脱敏由 AuditWriter 完成）。

        参数:
            action: 动作名（model_gateway.*/egress.*）。
            allowed: 是否放行。
            reason: 脱敏原因。
            details: 可选细节（脱敏后入库）。
            request: 模型请求（提供 tenant/trace/主体；None 时主体匿名化）。
        """
        tenant_id = request.tenant_id if request is not None else uuid4()
        actor_id = (
            request.principal_id
            if request is not None and request.principal_id is not None
            else uuid4()
        )
        kind = request.kind if request is not None else "unknown"
        trace_id = request.trace_id if request is not None else None
        self._audit.record(
            tenant_id=tenant_id,
            actor_id=actor_id,
            action=action,
            object_ref=f"model:{getattr(kind, 'value', kind)}",
            allowed=allowed,
            reason=reason,
            details=details,
            trace_id=trace_id,
            at=self._now(),
        )
