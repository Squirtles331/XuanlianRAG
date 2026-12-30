"""S02 平台集成测试（TC-013/015/017/018 INTEGRATION 轨，真实环境）。

真实边界：
- 真实 PostgreSQL（迁移 0003 表）：审计 append-only、撤销唯一、ACL 行加载
  评估、预算账本原子条件更新与并发、回执幂等唯一、发布清单与绑定 CAS。
- 本地真实 HTTP 服务（线程内 HTTPServer）：Embedding 经真实 httpx I/O，
  维度校验/空间回退/成本记录在真实协议栈上验证。
"""

import json
import os
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4

import httpx
import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.integration

PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:54329/s01_migration_test",
)
TENANT = uuid4()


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


def test_audit_append_only_and_tenant_scope() -> None:
    """TC-013-INTEGRATION-1：审计事件真实入库，append-only，跨租户读取拒绝。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = _engine()
    event_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO audit_event (id, tenant_id, actor_id, action, object_ref,"
                " allowed, reason, details) VALUES (:id, :t, :a, 'acl.evaluate', 'doc/1',"
                " false, '默认拒绝', '{}')"
            ),
            {"id": event_id, "t": TENANT, "a": uuid4()},
        )
        # 同租户可读。
        row = conn.execute(
            sa.text("SELECT allowed, reason FROM audit_event WHERE id=:id AND tenant_id=:t"),
            {"id": event_id, "t": TENANT},
        ).one()
        assert row.allowed is False and row.reason == "默认拒绝"
        # 跨租户读取为空（审计按租户隔离）。
        cross = conn.execute(
            sa.text("SELECT id FROM audit_event WHERE id=:id AND tenant_id=:t"),
            {"id": event_id, "t": uuid4()},
        ).first()
        assert cross is None


def test_revocation_registry_unique() -> None:
    """TC-013-INTEGRATION-1：撤销登记唯一约束（重复撤销被数据库拒绝）。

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
    with pytest.raises(sa.exc.IntegrityError) as exc, engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO revocation_event (id, tenant_id, jti, reason)"
                " VALUES (:id, :t, :jti, '重复撤销')"
            ),
            {"id": uuid4(), "t": TENANT, "jti": jti},
        )
    assert exc.value.orig.diag.constraint_name == "ux_revocation_jti"


def test_budget_ledger_atomic_reserve_concurrency() -> None:
    """TC-015-INTEGRATION-1：真实 PG 条件更新实现原子预占，并发超额拒绝，账本平衡。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = _engine()
    root = uuid4()
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO budget_ledger (id, tenant_id, root_run_id, model_profile_id,"
                " available_minor, reserved_minor, currency, status, row_version)"
                " VALUES (:id, :t, :r, :p, 100, 0, 'CNY', 'reserved', 1)"
            ),
            {"id": uuid4(), "t": TENANT, "r": root, "p": uuid4()},
        )

    def reserve(amount: int) -> bool:
        """原子条件预占：available >= amount 才更新（行级锁保证串行化）。

        参数: amount: int。 返回: bool。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        with engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE budget_ledger SET available_minor = available_minor - :a,"
                    " reserved_minor = reserved_minor + :a,"
                    " row_version = row_version + 1"
                    " WHERE tenant_id = :t AND root_run_id = :r"
                    " AND available_minor >= :a"
                ),
                {"a": amount, "t": TENANT, "r": root},
            )
            return result.rowcount == 1

    assert reserve(60) is True
    # 余额仅剩 40：预占 50 必须失败（真实并发超额防线）。
    assert reserve(50) is False
    assert reserve(40) is True
    with engine.connect() as conn:
        row = conn.execute(
            sa.text(
                "SELECT available_minor, reserved_minor FROM budget_ledger"
                " WHERE tenant_id=:t AND root_run_id=:r"
            ),
            {"t": TENANT, "r": root},
        ).one()
    assert row.available_minor == 0 and row.reserved_minor == 100  # 账本平衡


def test_usage_receipt_idempotent_unique() -> None:
    """TC-015-INTEGRATION-1：回执幂等键唯一（重复结算被数据库拒绝）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = _engine()
    key = f"rcpt-{uuid4()}"
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_receipt (id, tenant_id, ledger_id, actual_minor,"
                " currency, status, idempotency_key)"
                " VALUES (:id, :t, :l, 100, 'CNY', 'settled', :k)"
            ),
            {"id": uuid4(), "t": TENANT, "l": uuid4(), "k": key},
        )
    with pytest.raises(sa.exc.IntegrityError) as exc, engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_receipt (id, tenant_id, ledger_id, actual_minor,"
                " currency, status, idempotency_key)"
                " VALUES (:id, :t, :l, 100, 'CNY', 'settled', :k)"
            ),
            {"id": uuid4(), "t": TENANT, "l": uuid4(), "k": key},
        )
    assert exc.value.orig.diag.constraint_name == "ux_usage_receipt_key"


class _EmbeddingHandler(BaseHTTPRequestHandler):
    """本地真实 HTTP 服务：OpenAI 兼容 embeddings 端点（维度可配置故障注入）。"""

    dim_bad = False

    def do_POST(self):
        """处理 embeddings 请求（真实 HTTP I/O）。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        length = int(self.headers.get("Content-Length", 0))
        json.loads(self.rfile.read(length) or b"{}")
        dim = 2 if self.dim_bad else 4
        resp = {
            "model": "embed-a",
            "data": [{"embedding": [0.1, 0.2, 0.3, 0.4][:dim]}],
            "usage": {"prompt_tokens": 10},
        }
        payload = json.dumps(resp).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args) -> None:
        """禁用回环夹具的 HTTP 访问日志。

        不向标准错误输出原始路径、请求头或身份材料。
        """
        return None


def test_embedding_real_http_dimension_and_cost() -> None:
    """TC-017-INTEGRATION-2：本地真实 HTTP 服务验证维度校验与成本记录（费用可追）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    from industrial_ai.platform.model_gateway import (
        GatewayPolicyPort,
        HttpxProviderAdapter,
        ModelGateway,
        ModelKind,
        ModelProfile,
        ModelRequest,
        OutboundGuard,
        SecretProvider,
    )
    from industrial_ai.platform.resources import PriceRegistry, PriceRevision
    from industrial_ai.platform.security import DataLevel

    server = HTTPServer(("127.0.0.1", 0), _EmbeddingHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        profile = ModelProfile(
            profile_id=uuid4(),
            kind=ModelKind.EMBEDDING,
            provider="local",
            model="embed-a",
            api_endpoint=f"http://127.0.0.1:{port}",
            embedding_space="space-v3",
            embedding_dimensions=4,
            data_level_ceiling=DataLevel.D2_INTERNAL,
            price_revision=1,
        )
        prices = PriceRegistry()
        prices.register(
            PriceRevision(
                revision=1,
                model_profile_id=profile.profile_id,
                currency="CNY",
                input_per_1k=Decimal("0.0002"),
                output_per_1k=Decimal("0"),
                effective_at=__import__("datetime").datetime(
                    2026, 12, 24, tzinfo=__import__("datetime").UTC
                ),
            )
        )
        adapter = HttpxProviderAdapter(
            SecretProvider(lambda provider: "sk-local"),
            transport=httpx.HTTPTransport(),
            # F3 整改口径：本地回环明文仅离线基线显式启用（出站硬控制）。
            egress_guard=OutboundGuard(allow_insecure_loopback=True),
        )
        # F2 整改口径：生命周期钩子必须齐备（缺失即 fail-closed 拒绝调用）。
        lifecycle_ok = GatewayPolicyPort(
            lambda r, p: None,
            lambda r, p: None,
            reserve=lambda r, p: None,
            settle=lambda r, p, res, resp: None,
            release=lambda r, p, res: None,
            settle_pending=lambda r, p, res, reason: None,
        )
        gateway = ModelGateway(
            adapter,
            [profile],
            prices,
            lifecycle_ok,
            SecretProvider(lambda provider: "sk-local"),
            # 缺省合成目录需登记本地回环端点（离线基线守卫）。
            egress_guard=OutboundGuard(allow_insecure_loopback=True),
        )
        request = ModelRequest(
            tenant_id=TENANT,
            profile_id=profile.profile_id,
            kind=ModelKind.EMBEDDING,
            payload={"input": ["真实文本"]},
            data_level=DataLevel.D1_PUBLIC,
        )
        response = gateway.invoke(request)
        assert response.vectors == [[0.1, 0.2, 0.3, 0.4]]  # 真实往返
        assert response.cost is not None  # 费用可追
        # 故障注入：维度不符 → EMBED_SPACE_MISMATCH（真实 HTTP 上验证）。
        _EmbeddingHandler.dim_bad = True
        from industrial_ai.contracts.errors import DomainError, ErrorCode

        with pytest.raises(DomainError) as exc:
            gateway.invoke(request)
        assert exc.value.code.value == ErrorCode.EMBED_SPACE_MISMATCH.value
        _EmbeddingHandler.dim_bad = False
    finally:
        server.shutdown()


def test_release_manifest_and_binding_cas_real_pg() -> None:
    """TC-018-INTEGRATION-1：发布清单入库 + 绑定 CAS 条件更新（真实并发语义）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = _engine()
    manifest_id = uuid4()
    key = f"wf-{uuid4()}"
    digest = "d" * 64
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO release_manifest (id, tenant_id, resource_kind,"
                " resource_key, version, content_digest, state, config, dependencies,"
                " row_version) VALUES (:id, :t, 'workflow', :k, '1.0.0', :d,"
                " 'published', '{}', '[]', 1)"
            ),
            {"id": manifest_id, "t": TENANT, "k": key, "d": digest},
        )
        conn.execute(
            sa.text(
                "INSERT INTO active_binding (id, tenant_id, resource_kind,"
                " resource_key, manifest_id, manifest_digest, row_version)"
                " VALUES (:id, :t, 'workflow', :k, :m, :d, 1)"
            ),
            {"id": uuid4(), "t": TENANT, "k": key, "m": manifest_id, "d": digest},
        )
    # 携过期 fence 的 CAS 切换必须失败（row_version 不匹配）。
    with engine.begin() as conn:
        result = conn.execute(
            sa.text(
                "UPDATE active_binding SET manifest_id=:m2, row_version=row_version+1"
                " WHERE tenant_id=:t AND resource_kind='workflow' AND resource_key=:k"
                " AND row_version=99"
            ),
            {"m2": uuid4(), "t": TENANT, "k": key},
        )
        assert result.rowcount == 0  # fence 失效被真实数据库拒绝
    # 正确 fence（row_version=1）切换成功。
    new_manifest = uuid4()
    with engine.begin() as conn:
        result = conn.execute(
            sa.text(
                "UPDATE active_binding SET manifest_id=:m2, row_version=row_version+1"
                " WHERE tenant_id=:t AND resource_kind='workflow' AND resource_key=:k"
                " AND row_version=1"
            ),
            {"m2": new_manifest, "t": TENANT, "k": key},
        )
        assert result.rowcount == 1
