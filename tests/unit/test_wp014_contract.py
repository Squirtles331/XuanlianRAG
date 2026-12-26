"""DS-0010｜STEP-028 WP-014 契约轨独立验证（CONTRACT 轨，M01-FUNC）。

按 specs/modules/M01_安全与治理.md 的 M01-R01 验证 WP-014 相关功能检查点
（不越界代替 WP-013 的 identity/ACL 全量检查，那些由 DS-0004/DS-0005 的
TC-013 覆盖）：EgressGrant/EgressDecision 契约字段与 policy_revision 回传、
数据分级 D1~D4、审批绑定对象版本/用途/目的地/有效期、can_view 与 can_egress
分离、权限版本实时二次校验、错误码可诊断。

Case ↔ 测试映射：
- M01-FUNC（CONTRACT，工程必需）→ test_contract_* 系列。
- 本文件用 pytest.mark.contract 标记（pyproject 已注册 contract 标记，
  --strict-markers 下可收集）。

确定性约定：所有带 now 的判定显式注入冻结时钟 NOW，不混用真实墙钟。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security import (
    AclEntry,
    AclEvaluator,
    Action,
    DataLevel,
    EgressGrant,
    EgressPolicy,
    Principal,
    ResourceAcl,
    Scope,
)

pytestmark = pytest.mark.contract

TENANT = uuid4()
SUBJECT = uuid4()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
DEST = "https://api.partner.example/v1"


def _grant(**overrides):
    """构造有效外发授权基线（契约测试独立 fixture）。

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
    """构建外发策略（白名单含目标主机）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    return EgressPolicy(
        destination_allowlist={"api.partner.example": False},
        approved_data_levels={DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL},
        policy_revision=policy_revision,
        audit=audit,
    )


def test_contract_data_level_enum_frozen_d1_d4() -> None:
    """M01-FUNC：数据分级枚举冻结为 D1~D4（05 契约，无越界值）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    assert {d.value for d in DataLevel} == {
        "D1_public",
        "D2_internal",
        "D3_restricted",
        "D4_prohibited",
    }


def test_contract_egress_grant_requires_all_bindings() -> None:
    """M01-FUNC：EgressGrant 契约字段完备，策略版本必须 >= 1（pydantic 约束）。

    逐项断言：对象版本/用途/目的地/有效期/分级上限/租户/主体/策略版本均存在。
    """
    grant = _grant()
    assert grant.tenant_id == TENANT
    assert grant.subject_id == SUBJECT
    assert grant.object_version == "v3"
    assert grant.purpose == "supplier_report"
    assert grant.destination == DEST
    assert grant.max_data_level == DataLevel.D2_INTERNAL
    assert grant.expires_at > NOW
    assert grant.policy_revision == 1
    # 策略版本下限约束：0 非法（拒绝构造）。
    with pytest.raises(ValidationError):
        EgressGrant(
            grant_id=uuid4(),
            tenant_id=TENANT,
            subject_id=SUBJECT,
            object_version="v3",
            purpose="supplier_report",
            destination=DEST,
            max_data_level=DataLevel.D2_INTERNAL,
            expires_at=NOW + timedelta(hours=1),
            policy_revision=0,
        )


def test_contract_egress_decision_carries_revision_and_grant() -> None:
    """M01-FUNC：EgressDecision 回传策略版本与授权标识，字段封闭。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    grant = _grant()
    decision = _policy().evaluate(
        [grant],
        DataLevel.D2_INTERNAL,
        DEST,
        "supplier_report",
        "v3",
        TENANT,
        SUBJECT,
        NOW,
    )
    assert decision.allowed is True
    assert decision.reason == "外发授权匹配"
    assert decision.grant_id == grant.grant_id
    assert decision.policy_revision == 1
    assert decision.decision_id is not None


def test_contract_error_codes_diagnostic_not_generic() -> None:
    """M01-FUNC：外发拒绝错误码可诊断（分级限制与授权不足分列，非通用 500）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    # D3/D4 → DATA_RESTRICTED（分级边界，独立于授权）。
    for level in (DataLevel.D3_RESTRICTED, DataLevel.D4_PROHIBITED):
        with pytest.raises(DomainError) as exc:
            _policy().evaluate(
                [_grant()], level, DEST, "supplier_report", "v3", TENANT, SUBJECT, NOW
            )
        assert exc.value.code == ErrorCode.DATA_RESTRICTED
    # 无授权/不匹配 → EGRESS_DENIED（授权边界）。
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [], DataLevel.D2_INTERNAL, DEST, "supplier_report", "v3", TENANT, SUBJECT, NOW
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_contract_can_view_vs_can_egress_separation() -> None:
    """M01-FUNC：用户可见（can_view）与模型可外发（can_egress）两种权限分离。

    断言：operator 角色仅 READ 能力（can_view 放行），即便资源 ACL 声明 EGRESS
    也不得走外发路径；admin 角色持 EGRESS 能力且 ACL 授权 EGRESS 时才可外发。
    """
    resource_id = uuid4()
    scope = Scope(tenant_id=TENANT)
    # operator：can_view 放行，can_egress 拒绝（角色无 EGRESS 能力）。
    viewer = Principal(
        principal_id=uuid4(),
        tenant_id=TENANT,
        roles=("operator",),
        policy_revision=1,
        expires_at=NOW + timedelta(hours=1),
    )
    acl_operator = ResourceAcl(
        entries=[
            AclEntry(
                tenant_id=TENANT,
                resource_id=resource_id,
                role="operator",
                actions=frozenset({Action.READ, Action.EGRESS}),
            )
        ],
        object_version="v1",
        policy_revision=1,
    )
    view = AclEvaluator().evaluate(viewer, scope, Action.READ, acl_operator, now=NOW)
    assert view.allowed
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(
            viewer,
            scope,
            Action.READ,
            acl_operator,
            egress=True,
            now=NOW,
        )
    assert exc.value.code == ErrorCode.ACL_DENIED
    # admin：持 EGRESS 能力且 ACL 授权 EGRESS 时，外发路径放行。
    admin = Principal(
        principal_id=uuid4(),
        tenant_id=TENANT,
        roles=("admin",),
        policy_revision=1,
        expires_at=NOW + timedelta(hours=1),
    )
    acl_admin = ResourceAcl(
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
    egress_ok = AclEvaluator().evaluate(
        admin,
        scope,
        Action.EGRESS,
        acl_admin,
        egress=True,
        now=NOW,
    )
    assert egress_ok.allowed


def test_contract_realtime_policy_revision_recheck() -> None:
    """M01-FUNC：权限版本实时二次校验——主体/授权绑定旧版本即拒绝（撤权后旧授权失效）。

    断言：EgressGrant 与 Principal 绑定旧策略版本，当前版本已提升时均被拒绝。
    """
    # EgressGrant 绑定旧版本，当前策略版本提升 → 拒绝。
    stale_grant = _grant(policy_revision=1)
    with pytest.raises(DomainError) as exc:
        _policy(policy_revision=2).evaluate(
            [stale_grant],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    # Principal 绑定旧版本，当前 ACL 版本提升 → 拒绝（实时二次校验）。
    resource_id = uuid4()
    acl = ResourceAcl(
        entries=[
            AclEntry(
                tenant_id=TENANT,
                resource_id=resource_id,
                role="operator",
                actions=frozenset({Action.READ}),
            )
        ],
        object_version="v1",
        policy_revision=2,
    )
    stale_principal = Principal(
        principal_id=uuid4(),
        tenant_id=TENANT,
        roles=("operator",),
        policy_revision=1,
        expires_at=NOW + timedelta(hours=1),
    )
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(
            stale_principal,
            Scope(tenant_id=TENANT),
            Action.READ,
            acl,
            now=NOW,
        )
    assert exc.value.code == ErrorCode.ACL_DENIED
