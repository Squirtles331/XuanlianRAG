"""WP-010 Outbox/Inbox 基元测试：至少一次投递、去重、失败恢复（TC-010-POS/NEG 离线轨）。

说明：本文件使用内存传输与 sqlite 真实事务验证投递控制分支；
真实 broker（Redis/Celery）重复/乱序/重启属 TC-010-INTEGRATION-1 独立轨。
"""

from uuid import UUID

import pytest

from industrial_ai.bootstrap.settings import Environment, Settings
from industrial_ai.contracts.ids import new_id
from industrial_ai.infrastructure.outbox import (
    MemoryTransport,
    OutboxRelay,
    build_effect_key,
    payload_hash_of,
)
from industrial_ai.infrastructure.persistence.base import (
    create_engine_from_settings,
    make_session_factory,
    session_scope,
)
from industrial_ai.infrastructure.persistence.models import (
    Base,
    OutboxDelivery,
    OutboxStatus,
)

# 本文件全部用例属 UNIT 轨（离线，禁公网）。
pytestmark = pytest.mark.unit

TENANT = UUID("11111111-1111-1111-1111-111111111111")


@pytest.fixture()
def engine(tmp_path):
    """独立 sqlite 引擎（真实事务）。

    参数: tmp_path。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    settings = Settings(
        environment=Environment.TEST, database_url=f"sqlite:///{tmp_path / 'outbox.db'}"
    )
    eng = create_engine_from_settings(settings)
    Base.metadata.create_all(eng)
    return eng


def _enqueue(engine, event_id: str) -> None:
    """在权威事务内写入一条待投递事件。"""
    with session_scope(make_session_factory(engine)) as session:
        relay = OutboxRelay(engine)
        relay.enqueue(
            session,
            tenant_id=TENANT,
            event_id=event_id,
            aggregate_type="task_run",
            aggregate_id=new_id(),
            aggregate_version=1,
            operation="run.created",
            payload={"k": "v"},
            target="interactive",
        )


class TestAtLeastOnceDelivery:
    """至少一次投递与业务去重。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def test_event_delivered_once_and_marked(self, engine) -> None:
        """POS：事件投递成功且状态置 delivered。

        参数: engine。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        transport = MemoryTransport()
        relay = OutboxRelay(engine, transport)
        _enqueue(engine, "evt-1")
        count = relay.deliver_batch(session_scope)
        assert count == 1
        assert transport.delivered == [("evt-1", "interactive")]
        factory = make_session_factory(engine)
        with session_scope(factory) as session:
            row = session.query(OutboxDelivery).filter_by(event_id="evt-1").one()
            assert row.status == OutboxStatus.DELIVERED
            assert row.attempt_count == 1

    def test_repeated_dispatch_dedup_by_inbox(self, engine) -> None:
        """NEG：重复投递经 inbox 去重返回 False（业务投影不重复执行）。

        参数: engine。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        transport = MemoryTransport()
        relay = OutboxRelay(engine, transport)
        factory = make_session_factory(engine)
        with session_scope(factory) as session:
            first = relay.consume_dedup(session, TENANT, "interactive", "evt-2", "h" * 64)
            assert first is True
        # 模拟 broker 至少一次导致的重复投递：同键必须被去重拒绝。
        with session_scope(factory) as session:
            second = relay.consume_dedup(session, TENANT, "interactive", "evt-2", "h" * 64)
            assert second is False


class TestFailureRecovery:
    """失败退避与恢复。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def test_transport_failure_marks_retry_with_backoff(self, engine) -> None:
        """NEG：传输故障记录失败与退避时间，不伪装成功。

        参数: engine。 异常与事务/幂等约束见模块级说明与冻结契约。
        """

        class FailingTransport(MemoryTransport):
            """总是失败的传输实现（真实异常路径演练）。

            职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
            """

            def dispatch(self, event_id: str, target: str, payload_hash: str) -> None:
                raise ConnectionError("broker unreachable")

        relay = OutboxRelay(engine, FailingTransport())
        _enqueue(engine, "evt-3")
        count = relay.deliver_batch(session_scope)
        assert count == 0
        factory = make_session_factory(engine)
        with session_scope(factory) as session:
            row = session.query(OutboxDelivery).filter_by(event_id="evt-3").one()
            assert row.status == OutboxStatus.FAILED
            assert row.attempt_count == 1
            assert row.next_retry_at is not None
            assert row.last_error == "ConnectionError"


class TestEffectKey:
    """effect_key 语义（04 冻结：不含 attempt_no）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def test_same_inputs_same_key_regardless_of_attempt(self) -> None:
        """POS：同输入跨 attempt 同键（幂等去重依据）。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        k1 = build_effect_key("t", "r", "s", "slot", "h")
        k2 = build_effect_key("t", "r", "s", "slot", "h")
        assert k1 == k2
        k3 = build_effect_key("t", "r", "s", "slot", "h2")
        assert k3 != k1

    def test_payload_hash_canonical_stable(self) -> None:
        """POS：键序不同的同载荷摘要一致（幂等键稳定）。

        异常与事务/幂等约束见模块级说明与冻结契约。
        """
        assert payload_hash_of({"a": 1, "b": 2}) == payload_hash_of({"b": 2, "a": 1})
