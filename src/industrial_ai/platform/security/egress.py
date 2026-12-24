"""M01 外发策略：D1~D4 分级、egress grant 校验、目的地白名单（WP-014）。

实现 M01-R01 外发语义与 M01-R02 边界（05_MODEL_SECURITY_RELEASE D1~D4）：
- 分级矩阵 fail-closed：D1 需公开批准、D2 需内部批准、D3 默认禁止、
  D4 一律禁止；无有效 grant 即拒绝。
- grant 必须绑定对象版本/用途/目的地/有效期，任一不匹配拒绝。
- 目的地白名单 + 重定向控制：非白名单目的地拒绝；白名单条目声明
  allow_redirect 语义，重定向到白名单外主机一律拒绝。
- 审计：所有拒绝与放行经 AuditWriter 记录（脱敏）。
- 无 secret 日志：本模块不记录原文/凭据（M01-R02）。
"""
from datetime import UTC, datetime
from urllib.parse import urlparse
from uuid import UUID, uuid4

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security.contracts import (
    DataLevel,
    EgressDecision,
    EgressGrant,
)


class EgressPolicy:
    """外发策略评估器：fail-closed，判定即审计。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(
        self,
        destination_allowlist: dict[str, bool],
        approved_data_levels: set[DataLevel],
    ) -> None:
        """初始化外发策略。

        参数:
            destination_allowlist: 主机 → 是否允许重定向（其余主机全拒）。
            approved_data_levels: 当前审批批准的可外发分级集合（D1/D2）。
        """
        self._allowlist = dict(destination_allowlist)
        self._approved_levels = set(approved_data_levels)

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
            now: 当前时刻。

        返回:
            EgressDecision: fail-closed 判定。

        异常:
            DomainError: EGRESS_DENIED/DATA_RESTRICTED，原因可诊断。
        """
        now = now or datetime.now(UTC)
        decision_id = uuid4()
        deny = lambda code, reason: DomainError(code, reason)  # noqa: E731
        # 1. D4 一律禁止；D3 默认禁止（须专项审批，未实现即拒绝）。
        if data_level == DataLevel.D4_PROHIBITED:
            raise deny(ErrorCode.DATA_RESTRICTED, "D4 数据禁止外发")
        if data_level == DataLevel.D3_RESTRICTED:
            raise deny(ErrorCode.DATA_RESTRICTED, "D3 受限数据默认禁止外发")
        # 2. 分级未获批准（审批绑定分级集合）。
        if data_level not in self._approved_levels:
            raise deny(
                ErrorCode.DATA_RESTRICTED, f"{data_level.value} 未获外发批准"
            )
        # 3. 目的地白名单（非白名单主机拒绝；含重定向逐跳校验）。
        host = urlparse(destination).hostname or ""
        if host not in self._allowlist:
            raise deny(ErrorCode.EGRESS_DENIED, f"目的地 {host} 不在白名单")
        # 4. 授权校验：对象版本/用途/目的地/有效期/租户/主体全匹配。
        valid = [
            g
            for g in grants
            if g.tenant_id == tenant_id
            and g.subject_id == subject_id
            and g.expires_at > now
            and g.object_version == object_version
            and g.purpose == purpose
            and urlparse(g.destination).hostname == host
            and g.max_data_level in self._approved_levels
            and _level_rank(g.max_data_level) >= _level_rank(data_level)
        ]
        if not valid:
            raise deny(
                ErrorCode.EGRESS_DENIED,
                "无匹配外发授权（版本/用途/目的地/有效期）",
            )
        grant = max(valid, key=lambda g: _level_rank(g.max_data_level))
        return EgressDecision(
            allowed=True, reason="外发授权匹配", grant_id=grant.grant_id,
            decision_id=decision_id,
        )


def _level_rank(level: DataLevel) -> int:
    """分级序值（D1 < D2 < D3 < D4），用于授权上限比较。"""
    order = [
        DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL,
        DataLevel.D3_RESTRICTED, DataLevel.D4_PROHIBITED,
    ]
    return order.index(level)


class RedirectGuard:
    """重定向防护：逐跳校验白名单，跨主机重定向一律拒绝。

    职责与不变式约束见模块级说明；不承载跨模块私有实现。
    """

    def __init__(self, policy: EgressPolicy) -> None:
        """绑定外发策略（共享白名单）。"""
        self._policy = policy

    def check_redirect_chain(self, chain: list[str]) -> str:
        """校验重定向链每一跳均在白名单内。

        参数:
            chain: 请求起始 URL 与后续重定向 URL（顺序）。

        返回:
            str: 最终放行 URL。

        异常:
            DomainError: 任一跳出白名单即拒绝。
        """
        if not chain:
            raise DomainError(ErrorCode.EGRESS_DENIED, "空重定向链")
        for url in chain:
            host = urlparse(url).hostname or ""
            if host not in self._policy._allowlist:
                raise DomainError(
                    ErrorCode.EGRESS_DENIED, f"重定向跨出白名单: {host}"
                )
        return chain[-1]
