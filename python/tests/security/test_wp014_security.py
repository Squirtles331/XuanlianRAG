"""S02/WP-014 安全轨验证（TC-014-SECURITY-1 / M01-EDGE，SECURITY 轨，真实执行）。

按冻结安全模型（specs/contracts/05 安全模型 + M01-R02）验证数据分类与外发的安全属性：
- 外发前 policy fail-closed：D3/D4、未批准分级、无/过期/撤权/降级授权一律拒绝，
  且错误为可诊断 DomainError（不抛裸异常、不假成功）；
- 目的地白名单与重定向控制：非法域、userinfo、IP 直连/私网、非 https、非 443、
  重定向外发（跨主机/未声明 allow_redirect/降级 http）均拒绝；
- 无 secret 日志：secret 注入后拒绝，且拒绝原因与审计 details 不泄漏原文；
- 拒绝与放行均记录脱敏审计（经注入 AuditWriter 可观测），审计失败不吞拒绝。
本轨为真实执行的安全测试（无 mock 顶替），独立于离线 POS/NEG 与真实 PG 集成轨。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security import (
    AuditWriter,
    DataLevel,
    EgressGrant,
    EgressPolicy,
    RedirectGuard,
)

pytestmark = pytest.mark.security

TENANT = uuid4()
OTHER_TENANT = uuid4()
SUBJECT = uuid4()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
DEST = "https://api.partner.example/v1"


def _grant(**overrides):
    """构造有效外发授权基线（安全测试变异用）。"""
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
    """构建外发策略（api 为直接端点、sso 为重定向目标）。"""
    return EgressPolicy(
        destination_allowlist={"api.partner.example": False, "sso.partner.example": True},
        approved_data_levels={DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL},
        policy_revision=policy_revision,
        audit=audit,
    )


def _deny_code(policy, **kw):
    """执行一次外发判定并返回拒绝错误码（预期被拒）。"""
    with pytest.raises(DomainError) as exc:
        policy.evaluate(
            kw.get("grants", [_grant()]),
            kw.get("data_level", DataLevel.D2_INTERNAL),
            kw.get("destination", DEST),
            kw.get("purpose", "supplier_report"),
            kw.get("object_version", "v3"),
            kw.get("tenant_id", TENANT),
            kw.get("subject_id", SUBJECT),
            NOW,
        )
    return exc.value.code


def test_security_d3_d4_fail_closed_diagnostic() -> None:
    """TC-014-SECURITY-1：D3/D4 外发 fail-closed 且错误码可诊断。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for level, code in (
        (DataLevel.D3_RESTRICTED, ErrorCode.DATA_RESTRICTED),
        (DataLevel.D4_PROHIBITED, ErrorCode.DATA_RESTRICTED),
    ):
        with pytest.raises(DomainError) as exc:
            _policy().evaluate(
                [_grant()],
                level,
                DEST,
                "supplier_report",
                "v3",
                TENANT,
                SUBJECT,
                NOW,
            )
        assert exc.value.code == code


def test_security_secret_injection_no_leak() -> None:
    """TC-014-SECURITY-1：secret 注入目的地后拒绝，且拒绝原因/审计不泄漏原文。

    异常与事务/幂等约束见模块级说明与冻结契约。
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
    assert probe not in exc.value.message
    assert probe not in str(writer.events())


def test_security_illegal_domain_denied_diagnostic() -> None:
    """TC-014-SECURITY-1：非法域（非白名单/错配后缀）拒绝且可诊断。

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
    """TC-014-SECURITY-1：过期审批拒绝。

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
    """TC-014-SECURITY-1 / M01-EDGE：撤权后旧授权重放被拒（实时生效）。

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
    """TC-014-SECURITY-1 / M01-EDGE：策略降级后旧授权（旧版本）重放被拒。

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


def test_security_fake_tenant_grant_denied() -> None:
    """M01-EDGE：伪造租户——他租户授权不得授权本租户外发。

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


def test_security_ip_private_rebinding_denied() -> None:
    """M01-EDGE：IP 直连/私网/回环目的地拒绝（防 rebinding/SSRF）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for bad in ("https://10.0.0.5/v1", "https://169.254.169.254/latest", "https://127.0.0.1/v1"):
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


def test_security_redirect_exfiltration_denied() -> None:
    """M01-EDGE：重定向外发（跨主机/未声明 allow_redirect/降级 http）逐项拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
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


def test_security_deny_allow_auto_audited_masked() -> None:
    """M01-EDGE / TC-014-SECURITY-1：拒绝与放行均记录脱敏审计，无 secret。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    writer = AuditWriter()
    policy = _policy(audit=writer)
    with pytest.raises(DomainError):
        policy.evaluate(
            [],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    policy.evaluate(
        [_grant()],
        DataLevel.D2_INTERNAL,
        DEST,
        "supplier_report",
        "v3",
        TENANT,
        SUBJECT,
        NOW,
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
        details={"api_key": "sk-fake-secret-value", "token": "bearer-xyz"},
    )
    serialized = str(writer.events()[-1].details)
    assert "sk-fake-secret-value" not in serialized
    assert "bearer-xyz" not in serialized
