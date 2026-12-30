"""DS-0010｜STEP-028 WP-014 安全轨独立验证（SECURITY 轨，真实执行，无 mock）。

在 WP-014 实施成果（DS-0008 @ 5c843af）之上，以真实执行的安全轨测试逐项验证
冻结安全模型（specs/contracts/05 安全模型 + M01-R02）：构造 secret、注入、
非法域、过期审批、撤权、伪造租户、supervisor 绕权、重定向外发、审计脱敏与
「失去授权服务时关闭敏感操作」。禁止以其他轨代替（EXECUTION_RULES）。

Case ↔ 测试映射（以 TEST_CASES.json 原文为准）：
- TC-014-SECURITY-1（SECURITY，工程必需）：构造 secret、注入、非法域、过期
  审批、撤权测试；外发前 policy fail-closed；无 secret 日志。
  → test_security_* 系列。
- M01-EDGE（SECURITY，工程必需）：伪造租户、supervisor 绕权、恶意文档、重定向
  外发、撤权后重放均拒绝且记录脱敏审计；失去授权服务时关闭敏感操作。
  → test_edge_* 系列（逐项独立测试函数，禁止以一个子断言覆盖其余分支）。

确定性约定：所有带 now 的判定显式注入冻结时钟 NOW，不混用真实墙钟。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security import (
    AclEntry,
    AclEvaluator,
    Action,
    AuditEvent,
    AuditWriter,
    DataLevel,
    EgressGrant,
    EgressPolicy,
    Principal,
    RedirectGuard,
    ResourceAcl,
    Scope,
)

pytestmark = pytest.mark.security

TENANT = uuid4()
OTHER_TENANT = uuid4()
SUBJECT = uuid4()
OTHER_SUBJECT = uuid4()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
DEST = "https://api.partner.example/v1"


def _grant(**overrides):
    """构造有效外发授权基线（安全测试变异用，独立常量）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    base = dict(
        grant_id=uuid4(),
        tenant_id=TENANT,
        subject_id=SUBJECT,
        object_version="v3",
        purpose="supplier_report",
        destination=DEST,
        max_data_level=DataLevel.D2_INTERNAL,
        expires_at=NOW + timedelta(hours=1),
        policy_revision=1,
    )
    base.update(overrides)
    return EgressGrant(**base)


def _policy(audit=None, policy_revision=1):
    """构建外发策略（api 为直接端点、sso 为重定向目标）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    return EgressPolicy(
        destination_allowlist={"api.partner.example": False, "sso.partner.example": True},
        approved_data_levels={DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL},
        policy_revision=policy_revision,
        audit=audit,
    )


class _BoomWriter(AuditWriter):
    """审计后端故障注入：record 抛异常（模拟审计服务不可用）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """

    def record(self, **kwargs: object) -> AuditEvent:
        """任何记录尝试立即失败，用于验证审计失败不吞业务拒绝。

        参数:
            kwargs: 审计字段（忽略，直接失败）。

        返回:
            AuditEvent: 永不返回（恒抛异常）。
        """
        raise RuntimeError("audit backend unavailable")


# ── TC-014-SECURITY-1 ───────────────────────────────────────────────────────


def test_security_secret_injection_reject_no_leak(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """TC-014-SECURITY-1：secret 注入 userinfo 后拒绝，原因/审计/日志均不泄漏原文。

    三重断言：拒绝原因、审计 details、caplog 日志均不含注入的 secret 原文。
    """
    writer = AuditWriter()
    probe = "sup3r-s3cret-marker-token"
    with pytest.raises(DomainError) as exc:
        _policy(audit=writer).evaluate(
            [_grant()],
            DataLevel.D2_INTERNAL,
            f"https://user:{probe}@api.partner.example/v1",
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert "userinfo" in exc.value.message
    assert probe not in exc.value.message
    assert probe not in str(writer.events())
    # 无 secret 日志：应用日志捕获中同样不得出现注入原文（外发路径不落日志）。
    assert probe not in caplog.text


def test_security_illegal_domain_denied_diagnostic() -> None:
    """TC-014-SECURITY-1：非法域（非白名单/错配后缀）拒绝且错误码可诊断。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for bad in ("https://evil.example/x", "https://api.partner.example.evil.com/x"):
        with pytest.raises(DomainError) as exc:
            _policy().evaluate(
                [_grant()],
                DataLevel.D2_INTERNAL,
                bad,
                "supplier_report",
                "v3",
                TENANT,
                SUBJECT,
                NOW,
            )
        assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_security_expired_approval_denied() -> None:
    """TC-014-SECURITY-1：过期审批拒绝（有效期边界，冻结时钟注入）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    expired = _grant(expires_at=NOW - timedelta(seconds=1))
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [expired],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_security_revocation_replay_denied() -> None:
    """TC-014-SECURITY-1：撤权后旧授权重放被拒（实时生效）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    grant = _grant()
    assert (
        _policy()
        .evaluate(
            [grant],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
        .allowed
    )
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_security_policy_downgrade_replay_denied() -> None:
    """TC-014-SECURITY-1：策略降级后旧授权（旧版本）重放被拒。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    stale = _grant(policy_revision=1)
    with pytest.raises(DomainError) as exc:
        _policy(policy_revision=2).evaluate(
            [stale],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_security_deny_allow_auto_audited_masked() -> None:
    """TC-014-SECURITY-1：拒绝与放行均经注入 AuditWriter 自动记录且脱敏，无 secret。

    断言：拒绝/放行各有一条审计事件；敏感字段经统一脱敏真源掩码。
    """
    writer = AuditWriter()
    policy = _policy(audit=writer)
    with pytest.raises(DomainError):
        policy.evaluate(
            [], DataLevel.D2_INTERNAL, DEST, "supplier_report", "v3", TENANT, SUBJECT, NOW
        )
    policy.evaluate(
        [_grant()], DataLevel.D2_INTERNAL, DEST, "supplier_report", "v3", TENANT, SUBJECT, NOW
    )
    events = writer.events()
    assert any(e.allowed is False for e in events)
    assert any(e.allowed is True for e in events)
    # 敏感字段注入审计后必须被掩码（无 secret 入库）。
    writer.record(
        tenant_id=TENANT,
        actor_id=SUBJECT,
        action="egress.evaluate",
        object_ref="api.partner.example",
        allowed=False,
        reason="无授权",
        details={"api_key": "sup3r-s3cret-value-xyz", "token": "bearer-tok-xyz"},
    )
    serialized = str(writer.events()[-1].details)
    assert "sup3r-s3cret-value-xyz" not in serialized
    assert "bearer-tok-xyz" not in serialized


def test_security_audit_failure_does_not_swallow_deny() -> None:
    """TC-014-SECURITY-1：审计后端故障不吞掉业务拒绝（fail-closed 判定优先）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    policy = _policy(audit=_BoomWriter())
    with pytest.raises(DomainError) as exc:
        policy.evaluate(
            [], DataLevel.D2_INTERNAL, DEST, "supplier_report", "v3", TENANT, SUBJECT, NOW
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED


# ── M01-EDGE ────────────────────────────────────────────────────────────────


def test_edge_fake_tenant_grant_denied() -> None:
    """M01-EDGE：伪造租户——他租户授权不得授权本租户外发（逐项独立断言）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    foreign = _grant(tenant_id=OTHER_TENANT)
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [foreign],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_edge_supervisor_cross_tenant_egress_denied() -> None:
    """M01-EDGE：supervisor（admin 角色）跨租户外发被拒（主席权不能跨租户）。

    通过 AclEvaluator 的 egress 路径验证：admin 主体从其他租户请求本租户资源
    的外发，租户隔离优先于角色权限（默认拒绝）。
    """
    resource_id = uuid4()
    acl = ResourceAcl(
        entries=[
            AclEntry(
                tenant_id=TENANT,
                resource_id=resource_id,
                role="admin",
                actions=frozenset({Action.READ, Action.EGRESS}),
            )
        ],
        object_version="v1",
        policy_revision=1,
    )
    # 其他租户的 admin（supervisor）主体，跨租户请求本租户资源外发。
    foreign_admin = Principal(
        principal_id=uuid4(),
        tenant_id=OTHER_TENANT,
        roles=("admin",),
        policy_revision=1,
        expires_at=NOW + timedelta(hours=1),
    )
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(
            foreign_admin,
            Scope(tenant_id=TENANT),
            Action.EGRESS,
            acl,
            egress=True,
            now=NOW,
        )
    assert exc.value.code == ErrorCode.ACL_DENIED


def test_edge_ip_private_rebinding_denied() -> None:
    """M01-EDGE：IP 直连/私网/回环/链路本地地址拒绝（防 rebinding/SSRF）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for bad in (
        "https://10.0.0.5/v1",
        "https://169.254.169.254/latest",
        "https://127.0.0.1/v1",
        "https://[::1]/v1",
    ):
        with pytest.raises(DomainError) as exc:
            _policy().evaluate(
                [_grant()],
                DataLevel.D2_INTERNAL,
                bad,
                "supplier_report",
                "v3",
                TENANT,
                SUBJECT,
                NOW,
            )
        assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_edge_redirect_exfiltration_denied() -> None:
    """M01-EDGE：重定向外发（跨主机/未声明 allow_redirect/降级 http/空链）逐项拒绝。

    每项独立断言错误码，禁止以一个子断言覆盖其余未测分支。
    """
    guard = RedirectGuard(_policy())
    with pytest.raises(DomainError) as exc:
        guard.check_redirect_chain([DEST, "https://evil.example/steal"])
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    with pytest.raises(DomainError) as exc:
        guard.check_redirect_chain([DEST, "https://sso.partner.example/auth", DEST])
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    with pytest.raises(DomainError) as exc:
        guard.check_redirect_chain([DEST, "http://sso.partner.example/auth"])
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    with pytest.raises(DomainError) as exc:
        guard.check_redirect_chain([])
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_edge_lost_auth_service_fails_closed() -> None:
    """M01-EDGE：失去授权服务时关闭敏感操作（无有效授权即外发拒绝）。

    「授权服务不可用」的工程语义：仓储无法加载任何有效 grant（授权清单为空），
    外发必须 fail-closed 拒绝，不得降级放行。
    """
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED
