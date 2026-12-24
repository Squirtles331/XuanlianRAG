"""S02/WP-014 外发策略测试：D1~D4/授权绑定/重定向/审计（TC-014 POS/NEG/SECURITY-1 离线部分）。

归属: tests/unit/test_egress.py；分层契约见 specs/02 与 specs/contracts。
"""
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError
from industrial_ai.platform.security import (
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


def _policy(levels=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL)):
    """构建策略（白名单含目标主机）。"""
    return EgressPolicy(
        destination_allowlist={"api.partner.example": False, "sso.partner.example": True},
        approved_data_levels=set(levels),
    )


def test_d2_with_valid_grant_allowed() -> None:
    """POS：D2 内部数据持有效授权放行。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    decision = _policy().evaluate(
        [_grant()], DataLevel.D2_INTERNAL, DEST, "supplier_report", "v3",
        TENANT, SUBJECT, NOW,
    )
    assert decision.allowed and decision.grant_id is not None


def test_d4_always_denied() -> None:
    """NEG：D4 一律禁止（即使有授权）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [_grant()], DataLevel.D4_PROHIBITED, DEST, "supplier_report", "v3",
            TENANT, SUBJECT, NOW,
        )
    assert exc.value.code.value == "DATA_RESTRICTED"


def test_d3_default_denied() -> None:
    """NEG：D3 受限默认禁止。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError):
        _policy().evaluate(
            [_grant()], DataLevel.D3_RESTRICTED, DEST, "supplier_report", "v3",
            TENANT, SUBJECT, NOW,
        )


def test_unapproved_level_denied() -> None:
    """NEG：分级未获审批批准拒绝（fail-closed）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError):
        _policy(levels=(DataLevel.D1_PUBLIC,)).evaluate(
            [_grant()], DataLevel.D2_INTERNAL, DEST, "supplier_report", "v3",
            TENANT, SUBJECT, NOW,
        )


def test_no_matching_grant_denied() -> None:
    """NEG：无授权拒绝（版本/用途/目的地任一不匹配）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [], DataLevel.D2_INTERNAL, DEST, "supplier_report", "v3",
            TENANT, SUBJECT, NOW,
        )
    assert exc.value.code.value == "EGRESS_DENIED"


def test_expired_grant_denied() -> None:
    """NEG：过期审批拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    expired = _grant(expires_at=NOW - timedelta(minutes=1))
    with pytest.raises(DomainError):
        _policy().evaluate(
            [expired], DataLevel.D2_INTERNAL, DEST, "supplier_report", "v3",
            TENANT, SUBJECT, NOW,
        )


def test_object_version_binding_denied() -> None:
    """NEG：授权绑定对象版本不匹配拒绝（审批绑定对象版本）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError):
        _policy().evaluate(
            [_grant()], DataLevel.D2_INTERNAL, DEST, "supplier_report", "v9",
            TENANT, SUBJECT, NOW,
        )


def test_purpose_mismatch_denied() -> None:
    """NEG：用途不匹配拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError):
        _policy().evaluate(
            [_grant()], DataLevel.D2_INTERNAL, DEST, "other_purpose", "v3",
            TENANT, SUBJECT, NOW,
        )


def test_non_allowlisted_destination_denied() -> None:
    """NEG：非白名单目的地拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError):
        _policy().evaluate(
            [_grant()], DataLevel.D2_INTERNAL, "https://evil.example/x",
            "supplier_report", "v3", TENANT, SUBJECT, NOW,
        )


def test_redirect_cross_host_denied() -> None:
    """SECURITY：重定向链跨出白名单拒绝（恶意重定向防线）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    guard = RedirectGuard(_policy())
    with pytest.raises(DomainError):
        guard.check_redirect_chain([DEST, "https://evil.example/redirect"])


def test_redirect_chain_within_allowlist_allowed() -> None:
    """POS：白名单内重定向放行。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    guard = RedirectGuard(_policy())
    final = guard.check_redirect_chain(
        [DEST, "https://sso.partner.example/auth", DEST]
    )
    assert final == DEST
