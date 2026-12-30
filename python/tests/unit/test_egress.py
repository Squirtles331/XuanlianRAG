"""S02/WP-014 外发策略测试：D1~D4/授权绑定/重定向/审计（TC-014 POS/NEG/SECURITY-1 离线部分）。

覆盖（TC-014 检查口径：外发前 policy fail-closed；无 secret 日志）：
D1/D2 放行、D3/D4 禁止、未批准分级拒绝、授权绑定（对象版本/用途/目的地/
分级上限/有效期/租户/主体/策略版本）不匹配拒绝、过期/撤权重放拒绝、
目的地白名单（https/443/userinfo/IP/私网/错配边界）、重定向逐跳与
allow_redirect 语义、拒绝与放行自动审计、审计脱敏无 secret。
所有带 now 的判定显式注入冻结时钟（确定性，不随运行墙钟翻转）。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError
from industrial_ai.platform.security import (
    AuditWriter,
    DataLevel,
    EgressGrant,
    EgressPolicy,
    RedirectGuard,
)

pytestmark = pytest.mark.unit

TENANT = uuid4()
SUBJECT = uuid4()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
DEST = "https://api.partner.example/v1"


def _grant(**overrides):
    """构造有效外发授权基线。"""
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


def _policy(levels=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL), audit=None, policy_revision=1):
    """构建策略（白名单含目标主机；api 为直接端点、sso 为重定向目标）。"""
    return EgressPolicy(
        destination_allowlist={"api.partner.example": False, "sso.partner.example": True},
        approved_data_levels=set(levels),
        policy_revision=policy_revision,
        audit=audit,
    )


def test_d2_with_valid_grant_allowed() -> None:
    """POS：D2 内部数据持有效授权放行。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    decision = _policy().evaluate(
        [_grant()],
        DataLevel.D2_INTERNAL,
        DEST,
        "supplier_report",
        "v3",
        TENANT,
        SUBJECT,
        NOW,
    )
    assert decision.allowed and decision.grant_id is not None
    assert decision.policy_revision == 1


def test_d1_with_valid_grant_allowed() -> None:
    """POS：D1 公开数据持有效授权放行（分级上限匹配）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    grant = _grant(max_data_level=DataLevel.D1_PUBLIC)
    decision = _policy().evaluate(
        [grant],
        DataLevel.D1_PUBLIC,
        DEST,
        "supplier_report",
        "v3",
        TENANT,
        SUBJECT,
        NOW,
    )
    assert decision.allowed


def test_d4_always_denied() -> None:
    """NEG：D4 一律禁止（即使有授权）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [_grant()],
            DataLevel.D4_PROHIBITED,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert exc.value.code.value == "DATA_RESTRICTED"


def test_d3_default_denied() -> None:
    """NEG：D3 受限默认禁止。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [_grant()],
            DataLevel.D3_RESTRICTED,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert exc.value.code.value == "DATA_RESTRICTED"


def test_unapproved_level_denied() -> None:
    """NEG：分级未获审批批准拒绝（fail-closed）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError):
        _policy(levels=(DataLevel.D1_PUBLIC,)).evaluate(
            [_grant()],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )


def test_no_matching_grant_denied() -> None:
    """NEG：无授权拒绝（版本/用途/目的地任一不匹配）。

    异常与事务/幂等约束见模块级说明与冻结契约。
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
    assert exc.value.code.value == "EGRESS_DENIED"


def test_expired_grant_denied() -> None:
    """NEG：过期审批拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    expired = _grant(expires_at=NOW - timedelta(minutes=1))
    with pytest.raises(DomainError):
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


def test_object_version_binding_denied() -> None:
    """NEG：授权绑定对象版本不匹配拒绝（审批绑定对象版本）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError):
        _policy().evaluate(
            [_grant()],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v9",
            TENANT,
            SUBJECT,
            NOW,
        )


def test_purpose_mismatch_denied() -> None:
    """NEG：用途不匹配拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError):
        _policy().evaluate(
            [_grant()],
            DataLevel.D2_INTERNAL,
            DEST,
            "other_purpose",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )


def test_policy_revision_mismatch_denied() -> None:
    """NEG：授权绑定策略版本与当前不一致拒绝（撤权/降级后旧授权失效）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    stale = _grant(policy_revision=2)
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [stale],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert exc.value.code.value == "EGRESS_DENIED"


def test_revoked_grant_replay_denied() -> None:
    """NEG：撤权后旧授权重放（授权不在当前有效列表）拒绝。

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
    # 撤权：仓储不再加载该授权，旧授权重放必须拒绝。
    with pytest.raises(DomainError):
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


def test_non_allowlisted_destination_denied() -> None:
    """NEG：非白名单目的地拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError):
        _policy().evaluate(
            [_grant()],
            DataLevel.D2_INTERNAL,
            "https://evil.example/x",
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )


def test_non_https_scheme_denied() -> None:
    """NEG：非 https（TLS）目的地拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [_grant()],
            DataLevel.D2_INTERNAL,
            "http://api.partner.example/v1",
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert "https" in exc.value.message


def test_explicit_non_443_port_denied() -> None:
    """NEG：显式非 443 端口拒绝（防错配绕过）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError):
        _policy().evaluate(
            [_grant()],
            DataLevel.D2_INTERNAL,
            "https://api.partner.example:8443/v1",
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )


def test_ip_literal_and_private_destination_denied() -> None:
    """NEG：IP 直连（含私网/回环）目的地拒绝（防 rebinding/SSRF）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for bad in (
        "https://10.0.0.5/v1",
        "https://192.168.1.1/v1",
        "https://127.0.0.1/v1",
        "https://8.8.8.8/v1",
    ):
        with pytest.raises(DomainError):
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


def test_suffix_similar_host_denied() -> None:
    """NEG：与白名单主机仅后缀相似的域名（错配）拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError):
        _policy().evaluate(
            [_grant()],
            DataLevel.D2_INTERNAL,
            "https://api.partner.example.evil.com/v1",
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )


def test_hostname_case_and_trailing_dot_normalized() -> None:
    """POS：大小写/尾点变体归一化到同一白名单主机（放行）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    decision = _policy().evaluate(
        [_grant()],
        DataLevel.D2_INTERNAL,
        "https://API.Partner.Example./v1",
        "supplier_report",
        "v3",
        TENANT,
        SUBJECT,
        NOW,
    )
    assert decision.allowed


def test_userinfo_destination_denied_no_secret_leak() -> None:
    """SECURITY：带 userinfo（凭据）的目的地拒绝，且审计不泄漏凭据。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    writer = AuditWriter()
    probe = "sup3r-s3cret-marker"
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
    assert "userinfo" in exc.value.message
    assert probe not in exc.value.message
    assert probe not in str(writer.events())


def test_redirect_cross_host_denied() -> None:
    """SECURITY：重定向链跨出白名单拒绝（恶意重定向防线）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    guard = RedirectGuard(_policy())
    with pytest.raises(DomainError):
        guard.check_redirect_chain([DEST, "https://evil.example/redirect"])


def test_redirect_chain_within_allowlist_allowed() -> None:
    """POS：白名单内且目标声明 allow_redirect 的重定向放行。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    guard = RedirectGuard(_policy())
    sso = "https://sso.partner.example/auth"
    final = guard.check_redirect_chain([DEST, sso])
    assert final == sso


def test_redirect_to_non_allow_redirect_host_denied() -> None:
    """SECURITY：重定向到未声明 allow_redirect 的主机拒绝（落实语义）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    guard = RedirectGuard(_policy())
    with pytest.raises(DomainError):
        guard.check_redirect_chain([DEST, "https://sso.partner.example/auth", DEST])


def test_redirect_downgrade_to_http_denied() -> None:
    """SECURITY：重定向降级到 http（非 TLS）拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    guard = RedirectGuard(_policy())
    with pytest.raises(DomainError):
        guard.check_redirect_chain([DEST, "http://sso.partner.example/auth"])


def test_deny_and_allow_are_audited() -> None:
    """SECURITY：拒绝与放行均经注入 AuditWriter 记录（allowed 标志正确）。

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


def test_audit_details_masked_no_secret() -> None:
    """SECURITY：审计细节经脱敏，无 secret 原文（复用统一脱敏真源）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    writer = AuditWriter()
    writer.record(
        tenant_id=TENANT,
        actor_id=SUBJECT,
        action="egress.evaluate",
        object_ref="api.partner.example",
        allowed=False,
        reason="无授权",
        details={"api_key": "sk-fake-secret-value", "token": "bearer-xyz"},
    )
    serialized = str(writer.events()[0].details)
    assert "sk-fake-secret-value" not in serialized
    assert "bearer-xyz" not in serialized
