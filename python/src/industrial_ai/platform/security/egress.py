"""M01 外发策略：D1~D4 分级、egress grant 校验、目的地白名单（WP-014）。

实现 M01-R01 外发语义与 M01-R02 边界（05_MODEL_SECURITY_RELEASE D1~D4）：
- 分级矩阵 fail-closed：D1 需公开批准、D2 需内部批准、D3 默认禁止（专用
  脱敏+复核通道未实现即拒绝，不得假成功）、D4 一律禁止；无有效 grant 拒绝。
- grant 必须绑定对象版本/用途/目的地/分级上限/有效期/租户/主体/策略版本，
  任一不匹配或过期/撤权/策略降级即拒绝（旧授权重放不得通过）。
- 目的地白名单 + 重定向控制：仅 https 且端口 443，拒绝 userinfo/IP 直连/
  私网/DNS rebinding；非白名单目的地拒绝；白名单条目声明 allow_redirect
  语义（仅 allow_redirect=True 的主机可作为重定向目标，防任意重定向）。
- 审计：所有拒绝与放行经注入的 AuditWriter 记录（脱敏），审计失败不吞掉
  或替换原始 fail-closed 判定（对齐 WP-013 可注入审计端口模式）。
- 无 secret 日志：不记录原文/凭据/token；目的地细节仅记录归一化主机名，
  复用 bootstrap.logging.sanitize 作为脱敏真源（M01-R02）。
"""

from contextlib import suppress
from datetime import UTC, datetime
from ipaddress import ip_address
from typing import NoReturn
from urllib.parse import urlparse
from uuid import UUID, uuid4

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.audit import AuditWriter
from industrial_ai.platform.security.contracts import (
    DataLevel,
    EgressDecision,
    EgressGrant,
)


def _normalize_host(host: str) -> str:
    """主机名归一化：小写 + 去尾点（防大小写/尾点变体绕过白名单）。

    参数:
        host: 原始主机名。

    返回:
        str: 归一化主机名。
    """
    return host.lower().rstrip(".")


def _is_ip_literal(host: str) -> bool:
    """判断主机名是否为 IP 字面量（IPv4/IPv6，容忍区域索引）。

    参数:
        host: 待判定主机名。

    返回:
        bool: 是否为 IP 字面量。
    """
    candidate = host.split("%", 1)[0]
    try:
        ip_address(candidate)
        return True
    except ValueError:
        return False


def _level_rank(level: DataLevel) -> int:
    """分级序值（D1 < D2 < D3 < D4），用于授权上限比较。"""
    order = [
        DataLevel.D1_PUBLIC,
        DataLevel.D2_INTERNAL,
        DataLevel.D3_RESTRICTED,
        DataLevel.D4_PROHIBITED,
    ]
    return order.index(level)


def _emit_audit(
    audit: AuditWriter | None,
    *,
    tenant_id: UUID,
    actor_id: UUID,
    action: str,
    object_ref: str,
    allowed: bool,
    reason: str,
    details: dict | None = None,
) -> None:
    """经注入审计端口记录外发决策（best-effort，脱敏）。

    边界：audit 未注入（None）时跳过；audit.record 异常被隔离，不得吞掉或
    替换原始 fail-closed 判定（M01-R02 安全优先，对齐 WP-013 模式）。
    """
    if audit is None:
        return
    with suppress(Exception):
        audit.record(
            tenant_id=tenant_id,
            actor_id=actor_id,
            action=action,
            object_ref=object_ref,
            allowed=allowed,
            reason=reason,
            details=details,
        )


class EgressPolicy:
    """外发策略评估器：fail-closed，判定即审计。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        destination_allowlist: dict[str, bool],
        approved_data_levels: set[DataLevel],
        policy_revision: int,
        audit: AuditWriter | None = None,
    ) -> None:
        """初始化外发策略。

        参数:
            destination_allowlist: 主机 → 是否允许作为重定向目标（其余主机全拒）。
            approved_data_levels: 当前审批批准的可外发分级集合（D1/D2）。
            policy_revision: 当前策略版本（授权必须绑定同版本，降级后旧授权失效）。
            audit: 可选审计端口；None 时不审计（向后兼容）。
        """
        self._allowlist = {
            _normalize_host(host): allow_redirect
            for host, allow_redirect in destination_allowlist.items()
        }
        self._approved_levels = set(approved_data_levels)
        self._policy_revision = policy_revision
        self._audit = audit

    def evaluate(
        self,
        grants: list[EgressGrant],
        data_level: DataLevel,
        destination: str,
        purpose: str,
        object_version: str,
        tenant_id: UUID,
        subject_id: UUID,
        now: datetime | None = None,
    ) -> EgressDecision:
        """判定一次外发是否允许。

        参数:
            grants: 主体当前持有的外发授权（仓储按当前策略版本加载）。
            data_level: 待外发内容的最高分级。
            destination: 目的地 URL（重定向链由调用方逐跳送验）。
            purpose: 用途声明（须与 grant 绑定用途一致）。
            object_version: 外发对象版本。
            tenant_id: 租户。
            subject_id: 主体。
            now: 当前时刻（测试须注入冻结时钟，缺省墙钟仅运行时使用）。

        返回:
            EgressDecision: fail-closed 判定（携带策略版本）。

        异常:
            DomainError: EGRESS_DENIED/DATA_RESTRICTED，原因可诊断。
        """
        now = now or datetime.now(UTC)
        decision_id = uuid4()
        base_details = {
            "data_level": data_level.value,
            "purpose": purpose,
            "object_version": object_version,
            "policy_revision": self._policy_revision,
            "decision_id": str(decision_id),
        }
        # 1. D4 一律禁止；D3 默认禁止（专项脱敏+复核通道未实现即拒绝，不得假成功）。
        if data_level == DataLevel.D4_PROHIBITED:
            self._deny(
                ErrorCode.DATA_RESTRICTED,
                "D4 数据禁止外发",
                tenant_id,
                subject_id,
                decision_id,
                base_details,
            )
        if data_level == DataLevel.D3_RESTRICTED:
            self._deny(
                ErrorCode.DATA_RESTRICTED,
                "D3 受限数据默认禁止外发（专用脱敏+复核通道未实现，fail-closed）",
                tenant_id,
                subject_id,
                decision_id,
                base_details,
            )
        # 2. 分级未获批准（审批绑定分级集合）。
        if data_level not in self._approved_levels:
            self._deny(
                ErrorCode.DATA_RESTRICTED,
                f"{data_level.value} 未获外发批准",
                tenant_id,
                subject_id,
                decision_id,
                base_details,
            )
        # 3. 目的地校验（协议/端口/userinfo/IP/私网/rebinding）+ 白名单主机。
        host, err = self._destination_host(destination)
        if err is not None:
            self._deny(
                ErrorCode.EGRESS_DENIED,
                err,
                tenant_id,
                subject_id,
                decision_id,
                base_details,
            )
        details = {**base_details, "host": host}
        if host not in self._allowlist:
            self._deny(
                ErrorCode.EGRESS_DENIED,
                f"目的地 {host} 不在白名单",
                tenant_id,
                subject_id,
                decision_id,
                details,
            )
        # 4. 授权校验：对象版本/用途/目的地/有效期/租户/主体/分级上限/策略版本全匹配。
        valid = [
            g
            for g in grants
            if g.tenant_id == tenant_id
            and g.subject_id == subject_id
            and g.expires_at > now
            and g.policy_revision == self._policy_revision
            and g.object_version == object_version
            and g.purpose == purpose
            and _normalize_host(urlparse(g.destination).hostname or "") == host
            and g.max_data_level in self._approved_levels
            and _level_rank(g.max_data_level) >= _level_rank(data_level)
        ]
        if not valid:
            self._deny(
                ErrorCode.EGRESS_DENIED,
                "无匹配外发授权（版本/用途/目的地/有效期/策略版本）",
                tenant_id,
                subject_id,
                decision_id,
                details,
            )
        grant = max(valid, key=lambda g: _level_rank(g.max_data_level))
        allow_details = {**details, "grant_id": str(grant.grant_id)}
        _emit_audit(
            self._audit,
            tenant_id=tenant_id,
            actor_id=subject_id,
            action="egress.evaluate",
            object_ref=host,
            allowed=True,
            reason="外发授权匹配",
            details=allow_details,
        )
        return EgressDecision(
            allowed=True,
            reason="外发授权匹配",
            grant_id=grant.grant_id,
            decision_id=decision_id,
            policy_revision=self._policy_revision,
        )

    def _destination_host(self, destination: str) -> tuple[str | None, str | None]:
        """解析并校验目的地 URL，返回 (归一化主机, 失败原因)。

        边界（05 安全模型：TLS、禁止任意重定向、私网/IP/DNS rebinding）：
        - 仅允许 https（TLS）；http/ftp/空 scheme 拒绝；
        - 拒绝 userinfo（凭据不得入 URL）；
        - 拒绝 IP 直连（IPv4/IPv6 字面量，含私网/回环，防 rebinding/SSRF）；
        - 端口仅允许默认 443（显式非 443 端口拒绝，防错配绕过）；
        - 主机名归一化：小写 + 去尾点（防大小写/尾点变体绕过白名单）。
        解析失败统一返回可诊断失败原因，不抛裸异常。
        """
        try:
            parsed = urlparse(destination)
        except ValueError:
            return None, "目的地 URL 无法解析"
        if parsed.scheme != "https":
            return None, "目的地协议必须为 https（TLS）"
        if parsed.username is not None or parsed.password is not None:
            return None, "目的地不得包含 userinfo（凭据）"
        try:
            host = parsed.hostname
            port = parsed.port
        except ValueError:
            return None, "目的地主机名/端口格式非法"
        if not host:
            return None, "目的地缺少主机名"
        if _is_ip_literal(host):
            return None, "禁止 IP 直连/私网/DNS rebinding（仅白名单域名）"
        if port is not None and port != 443:
            return None, "目的地端口不在白名单（仅允许 443）"
        return _normalize_host(host), None

    def _deny(
        self,
        code: ErrorCode,
        reason: str,
        tenant_id: UUID,
        actor_id: UUID,
        decision_id: UUID,
        details: dict,
    ) -> NoReturn:
        """审计并拒绝外发判定（fail-closed）。

        边界：先经审计端口记录（best-effort），再抛 DomainError；审计失败不影响
        拒绝。object_ref 取归一化主机名（不存在时回退 "egress"），不记录原文 URL。
        """
        _emit_audit(
            self._audit,
            tenant_id=tenant_id,
            actor_id=actor_id,
            action="egress.evaluate",
            object_ref=details.get("host") or "egress",
            allowed=False,
            reason=reason,
            details=details,
        )
        raise DomainError(code, reason)


class RedirectGuard:
    """重定向防护：逐跳校验白名单，跨主机重定向一律拒绝。

    约束（05 安全模型：禁止任意重定向）：
    - 每一跳均经 https/端口/userinfo/IP 校验；
    - 起始 URL 必须在白名单；后续每一跳必须在白名单且其条目 allow_redirect=True；
    - 任一不满足即拒绝并审计（M01-R02）。
    """

    def __init__(self, policy: EgressPolicy) -> None:
        """绑定外发策略（共享白名单与审计端口）。"""
        self._policy = policy

    def check_redirect_chain(
        self,
        chain: list[str],
        *,
        tenant_id: UUID | None = None,
        actor_id: UUID | None = None,
    ) -> str:
        """校验重定向链每一跳均在白名单且为允许的重定向目标。

        参数:
            chain: 请求起始 URL 与后续重定向 URL（顺序）。
            tenant_id: 审计上下文租户（可选；未提供则不审计）。
            actor_id: 审计上下文主体（可选；未提供则不审计）。

        返回:
            str: 最终放行 URL。

        异常:
            DomainError: 任一跳非法/出白名单/非允许重定向目标即拒绝。
        """
        if not chain:
            self._reject("空重定向链", tenant_id, actor_id, object_ref="egress")
        origin_host, err = self._policy._destination_host(chain[0])
        if err is not None:
            self._reject(err, tenant_id, actor_id, object_ref="egress")
        if origin_host not in self._policy._allowlist:
            self._reject(
                f"起始目的地 {origin_host} 不在白名单",
                tenant_id,
                actor_id,
                object_ref=origin_host or "egress",
            )
        hops = [origin_host]
        final = chain[0]
        for hop in chain[1:]:
            host, hop_err = self._policy._destination_host(hop)
            if hop_err is not None:
                self._reject(hop_err, tenant_id, actor_id, object_ref="egress")
            if host not in self._policy._allowlist:
                self._reject(
                    f"重定向跨出白名单: {host}",
                    tenant_id,
                    actor_id,
                    object_ref=host or "egress",
                )
            if not self._policy._allowlist[host]:
                self._reject(
                    f"重定向目标 {host} 未声明 allow_redirect",
                    tenant_id,
                    actor_id,
                    object_ref=host or "egress",
                )
            hops.append(host)
            final = hop
        if tenant_id is not None and actor_id is not None:
            _emit_audit(
                self._policy._audit,
                tenant_id=tenant_id,
                actor_id=actor_id,
                action="egress.redirect",
                object_ref=origin_host or "egress",
                allowed=True,
                reason="重定向链校验通过",
                details={"hops": hops},
            )
        return final

    def _reject(
        self,
        reason: str,
        tenant_id: UUID | None,
        actor_id: UUID | None,
        *,
        object_ref: str,
    ) -> NoReturn:
        """审计并拒绝重定向链（best-effort）。

        边界：未提供审计上下文时跳过审计；审计失败不影响拒绝。
        """
        if tenant_id is not None and actor_id is not None:
            _emit_audit(
                self._policy._audit,
                tenant_id=tenant_id,
                actor_id=actor_id,
                action="egress.redirect",
                object_ref=object_ref,
                allowed=False,
                reason=reason,
            )
        raise DomainError(ErrorCode.EGRESS_DENIED, reason)
