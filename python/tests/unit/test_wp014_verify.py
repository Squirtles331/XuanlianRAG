"""DS-0010｜STEP-028 WP-014 数据分类与外发 · 独立验证（OFFLINE 轨）。

本文件是 A16·DS 自动化测试在 WP-014 实施成果（DS-0008 @ 5c843af）之上编写的
独立验证套件：不与 A13 的实施自测（tests/unit/test_egress.py）混写，也非复跑
其用例即宣称完成——冻结检查点逐条拆为独立测试函数与断言（EXECUTION_RULES：
一个检查点通过不代表其他分支通过）。

Case ↔ 测试映射（检查口径以 execution/TEST_CASES.json 原文为准）：
- TC-014-POS（OFFLINE，工程必需）正向：D1–D4、egress grant、端点白名单/
  重定向控制、审计、脱敏；外发前 policy fail-closed；无 secret 日志。
  → test_pos_* 系列。
- TC-014-NEG（OFFLINE，工程必需）反例：构造 secret、注入、非法域、过期审批、
  撤权；异常/未满足条件时明确可诊断失败或阻塞，不产生假成功。
  → test_neg_* 系列。

确定性约定（DS-0004 教训）：所有带 now 的策略判定显式注入冻结时钟 NOW，
不混用真实墙钟；本套件任意时刻、连跑两次判定语义一致（allow/reason/code）。
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security import (
    AuditEvent,
    AuditWriter,
    DataLevel,
    EgressGrant,
    EgressPolicy,
    RedirectGuard,
)

pytestmark = pytest.mark.unit

# 独立常量：与本套件其他文件及 A13 自测隔离，避免跨文件共享状态。
TENANT = uuid4()
OTHER_TENANT = uuid4()
SUBJECT = uuid4()
OTHER_SUBJECT = uuid4()
# 冻结时钟：所有带 now 的判定显式注入，禁止依赖真实墙钟（确定性）。
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
DEST = "https://api.partner.example/v1"


def _grant(**overrides):
    """构造有效外发授权基线（DS-0010 独立 fixture，不共享 A13 常量）。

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


def _policy(audit=None, policy_revision=1, levels=(DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL)):
    """构建外发策略（api 为直接端点、sso 为重定向目标）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    return EgressPolicy(
        destination_allowlist={"api.partner.example": False, "sso.partner.example": True},
        approved_data_levels=set(levels),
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


# ── TC-014-POS 正向 ────────────────────────────────────────────────────────


def test_pos_d1_d2_allow_only_with_approval_and_grant() -> None:
    """TC-014-POS：D1/D2 仅持有效批准与 grant 同时满足才放行。

    逐项断言：持授权放行；仅批准（无 grant）仍拒绝（批准不代替授权）。
    """
    for level in (DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL):
        grant = _grant(max_data_level=level)
        decision = _policy().evaluate(
            [grant],
            level,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
        assert decision.allowed and decision.grant_id == grant.grant_id
    # 分级已批准但无有效 grant：仍 fail-closed 拒绝（批准 ≠ 授权）。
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


def test_pos_grant_destination_host_normalized() -> None:
    """TC-014-POS：授权目的地主机归一化（大小写/尾点变体等价放行）。

    授权以大小写/尾点变体登记，仍与请求归一化主机匹配，验证防变体绕过。
    """
    grant = _grant(destination="https://API.Partner.Example./v1")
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
    assert decision.allowed


def test_pos_multiple_grants_select_deterministic() -> None:
    """TC-014-POS：多 grant 下只选中满足条件的授权，选择确定且可追溯。

    过期授权不参与匹配；返回的 grant_id 为有效授权；连跑两次判定语义一致。
    """
    expired = _grant(expires_at=NOW - timedelta(seconds=1))
    valid = _grant()
    policy = _policy()
    decision = policy.evaluate(
        [expired, valid],
        DataLevel.D2_INTERNAL,
        DEST,
        "supplier_report",
        "v3",
        TENANT,
        SUBJECT,
        NOW,
    )
    assert decision.allowed and decision.grant_id == valid.grant_id
    again = policy.evaluate(
        [expired, valid],
        DataLevel.D2_INTERNAL,
        DEST,
        "supplier_report",
        "v3",
        TENANT,
        SUBJECT,
        NOW,
    )
    assert again.allowed and again.grant_id == valid.grant_id
    assert again.policy_revision == decision.policy_revision == 1


def test_pos_audit_minimal_normalized_info_no_original_url() -> None:
    """TC-014-POS：放行审计仅记录归一化主机名等最小信息，不存原文 URL/查询串。

    审计字段完整（租户/主体/动作/对象/原因/策略版本）；路径/查询/secret 不入审计。
    """
    writer = AuditWriter()
    probe = "SUP3R-S3CRET-MARKER"
    decision = _policy(audit=writer).evaluate(
        [_grant()],
        DataLevel.D2_INTERNAL,
        f"https://api.partner.example/v1?sig={probe}",
        "supplier_report",
        "v3",
        TENANT,
        SUBJECT,
        NOW,
    )
    assert decision.allowed
    (event,) = writer.events()
    serialized = str(event.details)
    assert probe not in serialized  # 查询串 secret 不入审计
    assert "sig=" not in serialized  # 无查询参数
    assert "/v1" not in serialized  # 无路径
    assert "api.partner.example" in serialized  # 仅归一化主机名
    # 审计字段完整：租户/主体/动作/对象/原因/策略版本。
    assert event.tenant_id == TENANT
    assert event.actor_id == SUBJECT
    assert event.action == "egress.evaluate"
    assert event.object_ref == "api.partner.example"
    assert event.allowed is True
    assert event.details["policy_revision"] == 1


def test_pos_allow_audit_failure_best_effort() -> None:
    """TC-014-POS：放行路径审计失败为 best-effort（不阻断已判定放行）。

    核对说明：冻结口径（05）要求审计关键写在 PG 同事务，未明确要求「放行路径
    审计失败即 fail-closed」；实现采用 suppress 隔离审计异常。本测试固化该可
    观察行为，供 A04 复核（详见 evidence 缺陷/核对清单）。
    """
    decision = _policy(audit=_BoomWriter()).evaluate(
        [_grant()],
        DataLevel.D2_INTERNAL,
        DEST,
        "supplier_report",
        "v3",
        TENANT,
        SUBJECT,
        NOW,
    )
    assert decision.allowed


# ── TC-014-NEG 反例与故障 ───────────────────────────────────────────────────


def test_neg_d4_denied_even_with_grant() -> None:
    """TC-014-NEG：D4 一律禁止（即使持有效授权）。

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
    assert exc.value.code == ErrorCode.DATA_RESTRICTED


def test_neg_d3_default_denied() -> None:
    """TC-014-NEG：D3 受限默认禁止（专用脱敏+复核通道未实现，fail-closed）。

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
    assert exc.value.code == ErrorCode.DATA_RESTRICTED
    assert "fail-closed" in exc.value.message


def test_neg_unapproved_level_denied() -> None:
    """TC-014-NEG：分级未获审批批准拒绝（审批绑定分级集合）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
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
    assert exc.value.code == ErrorCode.DATA_RESTRICTED


def test_neg_subject_binding_denied() -> None:
    """TC-014-NEG：授权绑定主体不匹配拒绝（他主体授权不得冒用）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    foreign = _grant(subject_id=OTHER_SUBJECT)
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


def test_neg_max_level_ceiling_insufficient_denied() -> None:
    """TC-014-NEG：分级上限不足拒绝（最小权限——窄授权不能覆盖更宽数据）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    narrow = _grant(max_data_level=DataLevel.D1_PUBLIC)
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [narrow],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_neg_grant_destination_host_mismatch_denied() -> None:
    """TC-014-NEG：授权目的地主机与请求主机不一致拒绝（审批绑定目的地）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    other = _grant(destination="https://other.example/v1")
    with pytest.raises(DomainError) as exc:
        _policy().evaluate(
            [other],
            DataLevel.D2_INTERNAL,
            DEST,
            "supplier_report",
            "v3",
            TENANT,
            SUBJECT,
            NOW,
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_neg_object_version_binding_denied() -> None:
    """TC-014-NEG：授权绑定对象版本不匹配拒绝（审批绑定对象版本）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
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
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_neg_purpose_binding_denied() -> None:
    """TC-014-NEG：用途不匹配拒绝（审批绑定用途）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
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
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_neg_tenant_binding_denied() -> None:
    """TC-014-NEG：租户不匹配拒绝（他租户授权不得授权本租户外发）。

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


def test_neg_policy_revision_binding_denied() -> None:
    """TC-014-NEG：授权绑定策略版本与当前不一致拒绝（撤权/降级后旧授权失效）。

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
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_neg_expired_grant_denied() -> None:
    """TC-014-NEG：过期审批拒绝（有效期绑定）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    expired = _grant(expires_at=NOW - timedelta(minutes=1))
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


def test_neg_revoked_grant_replay_denied() -> None:
    """TC-014-NEG：撤权后旧授权重放（授权不在当前有效列表）拒绝。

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


def test_neg_no_grant_denied() -> None:
    """TC-014-NEG：无授权拒绝（默认拒绝）。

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
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_neg_non_https_denied() -> None:
    """TC-014-NEG：非 https（TLS）目的地拒绝。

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
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert "https" in exc.value.message


def test_neg_non_443_port_denied() -> None:
    """TC-014-NEG：显式非 443 端口拒绝（防错配绕过）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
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
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_neg_userinfo_denied_no_leak() -> None:
    """TC-014-NEG：带 userinfo（凭据）目的地拒绝，拒绝原因与审计不泄漏凭据。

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
    assert exc.value.code == ErrorCode.EGRESS_DENIED
    assert "userinfo" in exc.value.message
    assert probe not in exc.value.message
    assert probe not in str(writer.events())


def test_neg_ip_private_loopback_denied() -> None:
    """TC-014-NEG：IP 直连（私网/回环/公网 IP）目的地拒绝（防 rebinding/SSRF）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    for bad in (
        "https://10.0.0.5/v1",
        "https://192.168.1.1/v1",
        "https://127.0.0.1/v1",
        "https://169.254.169.254/latest",
        "https://8.8.8.8/v1",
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


def test_neg_suffix_similar_host_denied() -> None:
    """TC-014-NEG：与白名单主机仅后缀相似的域名（错配）拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    with pytest.raises(DomainError) as exc:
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
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_neg_audit_failure_does_not_swallow_deny() -> None:
    """TC-014-NEG：审计后端故障不吞掉业务拒绝（fail-closed 判定优先于审计）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    policy = _policy(audit=_BoomWriter())
    with pytest.raises(DomainError) as exc:
        policy.evaluate(
            [], DataLevel.D2_INTERNAL, DEST, "supplier_report", "v3", TENANT, SUBJECT, NOW
        )
    assert exc.value.code == ErrorCode.EGRESS_DENIED


# ── 重定向控制（TC-014 检查口径：端点白名单/重定向控制） ──────────────────


def test_neg_redirect_cross_host_denied() -> None:
    """TC-014-NEG：重定向链跨出白名单拒绝（恶意重定向防线）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    guard = RedirectGuard(_policy())
    with pytest.raises(DomainError) as exc:
        guard.check_redirect_chain([DEST, "https://evil.example/steal"])
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_neg_redirect_empty_chain_denied() -> None:
    """TC-014-NEG：空重定向链拒绝（畸形输入不假成功）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    guard = RedirectGuard(_policy())
    with pytest.raises(DomainError) as exc:
        guard.check_redirect_chain([])
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_neg_redirect_malformed_url_denied() -> None:
    """TC-014-NEG：重定向链含畸形 URL 拒绝（逐跳校验，非 https 即拒）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    guard = RedirectGuard(_policy())
    with pytest.raises(DomainError) as exc:
        guard.check_redirect_chain([DEST, "not-a-valid-url"])
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_neg_redirect_downgrade_to_http_denied() -> None:
    """TC-014-NEG：重定向降级到 http（非 TLS）拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    guard = RedirectGuard(_policy())
    with pytest.raises(DomainError) as exc:
        guard.check_redirect_chain([DEST, "http://sso.partner.example/auth"])
    assert exc.value.code == ErrorCode.EGRESS_DENIED


def test_neg_redirect_to_non_allow_redirect_host_denied() -> None:
    """TC-014-NEG：重定向到未声明 allow_redirect 的主机拒绝（落实语义）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    guard = RedirectGuard(_policy())
    with pytest.raises(DomainError) as exc:
        guard.check_redirect_chain([DEST, "https://sso.partner.example/auth", DEST])
    assert exc.value.code == ErrorCode.EGRESS_DENIED
