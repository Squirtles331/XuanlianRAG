"""M03 路由与回退链（WP-016，05 契约 AgentProfile 路由 + M03-R01 回退规则）。

路由优先级（05 契约）：
- 节点显式配置（request.profile_id，只允许在 Agent 白名单）→
  Agent 默认 → 企业默认；任何值均受平台硬限制（hard_max_*）。
回退链规则（M03-R01，逐条落实）：
- LLM/Judge/VLM/OCR：同能力 + 同授权等级（data_level_ceiling 相同）的
  provider 之间显式回退（fallback_refs 优先，其次同等级同能力画像）；
- Embedding：仅同已验证向量空间（space + dimensions + metric 三者一致）可
  回退，跨空间/跨维度/跨度量绝不隐式替换（新 generation 由上层处理）；
- Reranker：同能力画像按优先级回退（RRF 降级属 WP-017 范围）；
- 任何回退不携带已产出内容跨模型拼接（有输出后禁止换模型，见网关层）。
"""
from uuid import UUID

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.model_gateway.contracts import ModelKind, ModelProfile, ModelRequest


class RoutePolicy:
    """路由策略：显式白名单 → Agent 默认 → 企业默认，硬限制封顶。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        profiles: list[ModelProfile],
        agent_defaults: dict[str, UUID] | None = None,
        enterprise_default: UUID | None = None,
        explicit_whitelist: dict[str, set[UUID]] | None = None,
    ) -> None:
        """初始化路由策略（画像登记表 + 各级默认 + 显式白名单）。

        参数:
            profiles: 全部已发布画像。
            agent_defaults: agent_ref → 默认画像 ID。
            enterprise_default: 企业默认画像 ID（所有 Agent 兜底）。
            explicit_whitelist: agent_ref → 允许显式指定的画像 ID 集合。
        """
        self._by_id: dict[UUID, ModelProfile] = {p.profile_id: p for p in profiles}
        self._agent_defaults = dict(agent_defaults or {})
        self._enterprise_default = enterprise_default
        self._whitelist = {k: set(v) for k, v in (explicit_whitelist or {}).items()}

    def route(self, request: ModelRequest) -> tuple[list[ModelProfile], str]:
        """解析请求为 (主画像 + 回退链, 路由原因)。

        参数:
            request: 模型请求（profile_id 为显式路由，可为空）。

        返回:
            tuple: (回退链列表, 路由原因——审计可追溯)。

        异常:
            DomainError: ACL_DENIED（显式画像不在白名单）、
                PROVIDER_UNAVAILABLE（画像不存在/无默认且无法定位）。
        """
        primary = self._resolve_primary(request)
        # 硬限制封顶已内建于 profile.effective_max_*（调用方读取生效上限）。
        chain = [primary]
        chain.extend(self._fallback_chain(primary))
        reason = (
            f"explicit:{request.agent_ref or '?'}"
            if request.profile_id is not None
            else (
                f"agent_default:{request.agent_ref}"
                if request.agent_ref in self._agent_defaults
                else "enterprise_default"
            )
        )
        return chain, reason

    def _resolve_primary(self, request: ModelRequest) -> ModelProfile:
        """定位主画像：显式（白名单校验）→ Agent 默认 → 企业默认 → 单画像兜底。

        参数:
            request: 模型请求。

        返回:
            ModelProfile: 主画像。

        异常:
            DomainError: ACL_DENIED/PROVIDER_UNAVAILABLE（fail-closed）。
        """
        # 1. 显式配置：白名单已配置时仅登记 Agent 可显式路由（F4 整改）。
        #    白名单未配置（空）时为单机基线兼容语义（无「登记」概念，
        #    S02 冻结集成测试依赖）；一旦配置白名单即强制登记——未登记
        #    agent / 无 agent 主体一律拒绝（05 契约：节点显式配置只允许
        #    在 Agent 白名单）。
        if request.profile_id is not None:
            if self._whitelist:
                if (
                    request.agent_ref is None
                    or request.agent_ref not in self._whitelist
                ):
                    raise DomainError(
                        ErrorCode.ACL_DENIED,
                        "显式路由仅限白名单登记 Agent",
                        retryable=False,
                    )
                if request.profile_id not in self._whitelist[request.agent_ref]:
                    raise DomainError(
                        ErrorCode.ACL_DENIED,
                        "显式画像不在 Agent 白名单",
                        retryable=False,
                    )
            profile = self._by_id.get(request.profile_id)
            if profile is None:
                raise DomainError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    "模型画像不存在",
                    retryable=False,
                )
            return profile
        # 2. Agent 默认。
        if request.agent_ref is not None and request.agent_ref in self._agent_defaults:
            return self._require(self._agent_defaults[request.agent_ref])
        # 3. 企业默认。
        if self._enterprise_default is not None:
            return self._require(self._enterprise_default)
        # 4. 兜底：同能力画像唯一时取该画像（单机基线）；否则 fail-closed。
        candidates = [p for p in self._by_id.values() if p.kind == request.kind]
        if len(candidates) == 1:
            return candidates[0]
        raise DomainError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            "未指定画像且无唯一默认画像",
            retryable=False,
        )

    def _require(self, profile_id: UUID) -> ModelProfile:
        """按 ID 读取画像（不存在 fail-closed）。

        参数:
            profile_id: 画像 ID。

        返回:
            ModelProfile: 画像。

        异常:
            DomainError: PROVIDER_UNAVAILABLE。
        """
        profile = self._by_id.get(profile_id)
        if profile is None:
            raise DomainError(
                ErrorCode.PROVIDER_UNAVAILABLE, "默认画像不存在", retryable=False
            )
        return profile

    def _fallback_chain(self, primary: ModelProfile) -> list[ModelProfile]:
        """构建回退链：fallback_refs 优先，随后同等级同能力画像按优先级。

        参数:
            primary: 主画像。

        返回:
            list[ModelProfile]: 回退画像（有序，不含主画像）。
        """
        result: list[ModelProfile] = []
        seen: set[UUID] = {primary.profile_id}
        for ref in primary.fallback_refs:
            profile = self._by_id.get(ref)
            if profile is None or profile.profile_id in seen:
                continue
            if self._compatible(primary, profile):
                result.append(profile)
                seen.add(profile.profile_id)
        # 隐式回退候选：同能力、同授权等级、同向量空间（Embedding）按优先级。
        candidates = sorted(
            (p for p in self._by_id.values() if p.profile_id not in seen),
            key=lambda p: p.priority,
        )
        for profile in candidates:
            if profile.profile_id in seen:
                continue
            if not self._compatible(primary, profile):
                continue
            result.append(profile)
            seen.add(profile.profile_id)
        return result

    def _compatible(self, primary: ModelProfile, candidate: ModelProfile) -> bool:
        """回退兼容性判定（M03-R01：同能力同授权域；Embedding 同已验证空间）。

        参数:
            primary: 主画像。
            candidate: 候选回退画像。

        返回:
            bool: 是否允许回退。
        """
        if candidate.kind != primary.kind:
            return False
        if primary.kind == ModelKind.EMBEDDING:
            # Embedding 仅同已验证向量空间（空间 + 维度 + 度量一致）可回退，
            # 跨空间绝不隐式替换（防向量空间污染）；元数据不完整视为未验证，
            # 不进入任何回退链（调用前还会再拒绝，发送前 fail-closed）。
            primary_meta = primary.embedding_space_meta()
            candidate_meta = candidate.embedding_space_meta()
            if primary_meta is None or candidate_meta is None:
                return False
            return (
                candidate_meta.space == primary_meta.space
                and candidate_meta.dimensions == primary_meta.dimensions
                and candidate_meta.metric == primary_meta.metric
            )
        # 非 Embedding：同授权等级（数据分级上限相同）方可回退。
        return candidate.data_level_ceiling == primary.data_level_ceiling
