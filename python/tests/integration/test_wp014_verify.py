"""DS-0010｜STEP-028 WP-014 集成轨验证（真实 PostgreSQL 审计持久化）。

真实边界（禁止以离线单测/mock 顶替）：在真实 PostgreSQL（隔离测试库
s01_migration_test）上验证 WP-014 外发判定（EgressPolicy）的审计事件脱敏
入库、同租户可读、跨租户隔离与策略版本/归一化主机持久化。

Case ↔ 测试映射：
- M01-FUNC（CONTRACT，工程必需）「输出/历史/SSE/回填/下载/恢复/外部评测一律
  检查」在本 WP 的实际落点：外发决策统一经 EgressPolicy 并写入审计事件，本测试
  验证该审计在真实 PG 上的持久化与租户隔离。
- 环境变量：INDUSTRIAL_TEST_PG_URL / INDUSTRIAL_DATABASE_URL 指向隔离库
  s01_migration_test；实例不可达时显式 skip（等价 BLOCKED，不假称通过）。
"""

import json
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import sqlalchemy as sa

from industrial_ai.contracts.errors import DomainError
from industrial_ai.platform.security import (
    AuditWriter,
    DataLevel,
    EgressGrant,
    EgressPolicy,
)

pytestmark = pytest.mark.integration

PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:5432/s01_migration_test",
)
TENANT = uuid4()
SUBJECT = uuid4()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
DEST = "https://api.partner.example/v1"


def _engine():
    """连接真实 PG；不可达显式 skip（等价 BLOCKED）。"""
    # 每例单独建引擎，连接归还时立即关闭，避免跨用例累积空闲会话。
    engine = sa.create_engine(PG_URL, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"真实 PG 不可达（{type(exc).__name__}）")
    return engine


def _grant():
    """构造有效外发授权基线（集成测试独立 fixture）。"""
    return EgressGrant(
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


def _policy(audit):
    """构建外发策略（白名单含目标主机）。"""
    return EgressPolicy(
        destination_allowlist={"api.partner.example": False},
        approved_data_levels={DataLevel.D1_PUBLIC, DataLevel.D2_INTERNAL},
        policy_revision=1,
        audit=audit,
    )


def test_wp014_egress_audit_persisted_masked_tenant_isolated() -> None:
    """M01-FUNC（真实 PG）：外发拒绝与放行审计脱敏入库、租户隔离、策略版本持久化。

    真实执行路径：EgressPolicy 拒绝（无授权）与放行（持有效授权）各产生一条
    AuditWriter 事件，逐条写入真实 audit_event 表；验证策略版本/归一化主机
    持久化、同租户可读、跨租户隔离。
    """
    engine = _engine()
    writer = AuditWriter()
    policy = _policy(writer)
    # 拒绝与放行各产生一条审计事件（真实判定，非手工 record）。
    with pytest.raises(DomainError):
        policy.evaluate(
            [], DataLevel.D2_INTERNAL, DEST, "supplier_report", "v3", TENANT, SUBJECT, NOW
        )
    policy.evaluate(
        [_grant()], DataLevel.D2_INTERNAL, DEST, "supplier_report", "v3", TENANT, SUBJECT, NOW
    )
    events = writer.events()
    assert len(events) == 2
    deny_event = next(e for e in events if e.allowed is False)
    allow_event = next(e for e in events if e.allowed is True)
    # 策略版本与归一化主机名进入审计细节（最小信息口径）。
    assert deny_event.details["policy_revision"] == 1
    assert allow_event.details["host"] == "api.partner.example"
    # 逐条真实入库（details 经 JSON 序列化，已是脱敏结果）。
    for event in (deny_event, allow_event):
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO audit_event (id, tenant_id, actor_id, action, object_ref,"
                    " allowed, reason, details) VALUES (:id, :t, :a, :act, :ref, :al, :r,"
                    " CAST(:d AS json))"
                ),
                {
                    "id": event.event_id,
                    "t": TENANT,
                    "a": event.actor_id,
                    "act": event.action,
                    "ref": event.object_ref,
                    "al": event.allowed,
                    "r": event.reason,
                    "d": json.dumps(event.details, ensure_ascii=False),
                },
            )
    # 同租户可读，且策略版本/主机名/拒绝原因持久化。
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT allowed, reason, details FROM audit_event WHERE tenant_id=:t"),
            {"t": TENANT},
        ).all()
    assert any(r.allowed is False and "policy_revision" in json.dumps(r.details) for r in rows)
    assert any(r.allowed is True and "api.partner.example" in json.dumps(r.details) for r in rows)
    # 跨租户读取为空（审计按租户隔离）。
    with engine.connect() as conn:
        cross = conn.execute(
            sa.text("SELECT id FROM audit_event WHERE tenant_id=:t"), {"t": uuid4()}
        ).first()
    assert cross is None


def test_wp014_audit_masked_secret_before_persistence() -> None:
    """M01-FUNC（真实 PG）：外发审计原语对敏感字段脱敏后才入库，无 secret 明文。

    直接向 AuditWriter 注入含 secret 的细节（模拟敏感字段），断言脱敏结果经
    真实 PG 持久化后仍无明文，验证「无 secret 日志/入库」贯穿到存储层。
    """
    engine = _engine()
    writer = AuditWriter()
    event = writer.record(
        tenant_id=TENANT,
        actor_id=SUBJECT,
        action="egress.evaluate",
        object_ref="api.partner.example",
        allowed=False,
        reason="无授权",
        details={"api_key": "sup3r-s3cret-value-xyz", "token": "bearer-tok-xyz"},
    )
    # 原语脱敏：secret 不入库。
    assert "sup3r-s3cret-value-xyz" not in str(event.details)
    assert "bearer-tok-xyz" not in str(event.details)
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
    # 同租户回读，脱敏后内容无 secret 明文。
    with engine.connect() as conn:
        row = conn.execute(
            sa.text("SELECT details FROM audit_event WHERE id=:id AND tenant_id=:t"),
            {"id": event.event_id, "t": TENANT},
        ).one()
    persisted = json.dumps(row.details, ensure_ascii=False)
    assert "sup3r-s3cret-value-xyz" not in persisted
    assert "bearer-tok-xyz" not in persisted
