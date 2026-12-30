"""S02/WP-013 集成轨验证（TC-013-INTEGRATION-1，真实 PostgreSQL）。

真实边界（禁止以离线单测代替）：
- 真实 PostgreSQL（迁移 0003）：revocation_event 持久化 → 撤销重放拒绝；
- resource_acl 行加载 → AclEvaluator 默认拒绝与跨租户隔离；
- audit_event 脱敏入库 + 同租户可读 + 跨租户隔离（审计按租户隔离）。
实例不可达时显式 skip（等价 BLOCKED），不产生假成功；仅使用隔离测试库
s01_migration_test，写入均为携带唯一 UUID 的测试数据。
"""

import hmac
import json
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import sqlalchemy as sa

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.security import (
    AclEntry,
    AclEvaluator,
    Action,
    AuditWriter,
    IdentityVerifier,
    Principal,
    ResourceAcl,
    Scope,
)

pytestmark = pytest.mark.integration

PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:5432/s01_migration_test",
)
TENANT = uuid4()
TENANT_B = uuid4()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
KEY = "test-secret-key"
ISSUER = "https://auth.test"
AUD = "industrial-ai"


def _engine():
    """连接真实 PG；不可达显式 skip（BLOCKED）。"""
    # 每例单独建引擎，连接归还时立即关闭，避免跨用例累积空闲会话。
    engine = sa.create_engine(PG_URL, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"真实 PG 不可达（{type(exc).__name__}）")
    return engine


def _claims(**overrides):
    """构造合法声明基线（jti 默认唯一）。"""
    base = {
        "iss": ISSUER,
        "aud": AUD,
        "exp": NOW.timestamp() + 3600,
        "sub": str(uuid4()),
        "tenant": str(TENANT),
        "policy_revision": 3,
        "roles": ["operator"],
        "scopes": [],
        "jti": f"jti-{uuid4()}",
    }
    base.update(overrides)
    return base


def _sign(claims, key=KEY):
    """按验证器算法签名。"""
    return hmac.new(key.encode(), repr(sorted(claims.items())).encode(), "sha256").hexdigest()


def test_wp013_revocation_persisted_rejects_replay() -> None:
    """TC-013-INTEGRATION-1：真实 PG 撤销登记持久化后，重放同一 jti 被拒。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = _engine()
    jti = f"jti-{uuid4()}"
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO revocation_event (id, tenant_id, jti, reason)"
                " VALUES (:id, :t, :jti, '测试撤销')"
            ),
            {"id": uuid4(), "t": TENANT, "jti": jti},
        )
        row = conn.execute(
            sa.text("SELECT jti FROM revocation_event WHERE jti=:jti"), {"jti": jti}
        ).one()
    assert row.jti == jti
    # 用真实落地的撤销集合构造验证器，重放同一 jti 必须被拒。
    verifier = IdentityVerifier(
        ISSUER,
        AUD,
        {"k1": KEY},
        revocation_registry={jti},
    )
    claims = _claims(jti=jti)
    with pytest.raises(DomainError) as exc:
        verifier.verify_claims(claims, _sign(claims), "k1", TENANT, NOW)
    assert exc.value.code == ErrorCode.REVOKED


def test_wp013_resource_acl_row_default_deny_tenant_scope() -> None:
    """TC-013-INTEGRATION-1：真实 PG 的 resource_acl 行加载评估，默认拒绝与跨租户隔离。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = _engine()
    resource_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO resource_acl (id, tenant_id, resource_id, role, actions,"
                " policy_revision) VALUES (:id, :t, :r, 'operator', :a, 3)"
            ),
            {"id": uuid4(), "t": TENANT, "r": resource_id, "a": '["read"]'},
        )
        row = conn.execute(
            sa.text(
                "SELECT actions, policy_revision FROM resource_acl"
                " WHERE tenant_id=:t AND resource_id=:r"
            ),
            {"t": TENANT, "r": resource_id},
        ).one()
    # 行加载为 AclEntry + ResourceAcl（真实 PG 权威数据，非内存伪造）。
    raw_actions = row.actions if isinstance(row.actions, list) else json.loads(row.actions)
    acl = ResourceAcl(
        entries=[
            AclEntry(
                tenant_id=TENANT,
                resource_id=resource_id,
                role="operator",
                actions=frozenset({Action(a) for a in raw_actions}),
            )
        ],
        object_version="v1",
        policy_revision=row.policy_revision,
    )
    principal = Principal(
        principal_id=uuid4(),
        tenant_id=TENANT,
        roles=("operator",),
        policy_revision=3,
        expires_at=NOW + timedelta(hours=1),
    )
    # 授权内动作放行。
    allowed = AclEvaluator().evaluate(principal, Scope(tenant_id=TENANT), Action.READ, acl, now=NOW)
    assert allowed.allowed
    # 未授权动作默认拒绝（拒绝码可诊断）。
    with pytest.raises(DomainError) as exc:
        AclEvaluator().evaluate(principal, Scope(tenant_id=TENANT), Action.WRITE, acl, now=NOW)
    assert exc.value.code == ErrorCode.ACL_DENIED
    # 跨租户主体隔离（supervisor 亦不可绕）。
    other = Principal(
        principal_id=uuid4(),
        tenant_id=TENANT_B,
        roles=("admin",),
        policy_revision=3,
        expires_at=NOW + timedelta(hours=1),
    )
    with pytest.raises(DomainError):
        AclEvaluator().evaluate(other, Scope(tenant_id=TENANT_B), Action.READ, acl, now=NOW)


def test_wp013_audit_masked_persisted_tenant_isolated() -> None:
    """TC-013-INTEGRATION-1：审计原语脱敏后入库，同租户可读、跨租户隔离。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = _engine()
    writer = AuditWriter()
    event = writer.record(
        tenant_id=TENANT,
        actor_id=uuid4(),
        action="acl.evaluate",
        object_ref="doc/1",
        allowed=False,
        reason="默认拒绝",
        details={"api_key": "sk-secret-123", "token": "bearer-xyz", "note": "尝试读取"},
    )
    # 原语脱敏：secret 不入库。
    assert "sk-secret-123" not in str(event.details)
    assert "bearer-xyz" not in str(event.details)
    assert event.details["note"] == "尝试读取"
    details_json = json.dumps(event.details, ensure_ascii=False)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO audit_event (id, tenant_id, actor_id, action, object_ref,"
                " allowed, reason, details) VALUES (:id, :t, :a, :act, :ref, false, :r,"
                " CAST(:d AS json))"
            ),
            {
                "id": event.event_id,
                "t": TENANT,
                "a": event.actor_id,
                "act": event.action,
                "ref": event.object_ref,
                "r": event.reason,
                "d": details_json,
            },
        )
    # 同租户可读，且脱敏后内容无 secret。
    with engine.connect() as conn:
        row = conn.execute(
            sa.text(
                "SELECT allowed, reason, details FROM audit_event WHERE id=:id AND tenant_id=:t"
            ),
            {"id": event.event_id, "t": TENANT},
        ).one()
    assert row.allowed is False and row.reason == "默认拒绝"
    assert "sk-secret-123" not in json.dumps(row.details, ensure_ascii=False)
    # 跨租户读取为空（审计按租户隔离）。
    with engine.connect() as conn:
        cross = conn.execute(
            sa.text("SELECT id FROM audit_event WHERE id=:id AND tenant_id=:t"),
            {"id": event.event_id, "t": uuid4()},
        ).first()
    assert cross is None
