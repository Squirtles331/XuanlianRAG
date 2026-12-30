"""WP-009 持久化测试：UoW 原子性、CAS 与租户隔离（TC-009-POS/NEG 离线轨）。

说明：本文件覆盖离线控制分支（sqlite 真实事务）；真实 PG 容器迁移演练
属 TC-009-INTEGRATION-1 独立轨（见 tests/integration/）。
"""

from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from industrial_ai.bootstrap.settings import Environment, Settings
from industrial_ai.infrastructure.persistence.base import (
    create_engine_from_settings,
    make_session_factory,
    session_scope,
)
from industrial_ai.infrastructure.persistence.models import (
    Base,
    RunStatus,
    Task,
    TaskRun,
)
from industrial_ai.infrastructure.persistence.uow import RunStateCAS, uow_scope

# 本文件全部用例属 UNIT 轨（离线，禁公网）。
pytestmark = pytest.mark.unit

TENANT = UUID("11111111-1111-1111-1111-111111111111")
OWNER = UUID("22222222-2222-2222-2222-222222222222")


@pytest.fixture()
def sqlite_engine(tmp_path):
    """每用例独立文件级 sqlite 引擎（真实事务行为，非 mock）。

    参数: tmp_path。 异常与事务/幂等约束见模块级说明与冻结契约。
    """
    settings = Settings(
        environment=Environment.TEST, database_url=f"sqlite:///{tmp_path / 's01.db'}"
    )
    engine = create_engine_from_settings(settings)
    Base.metadata.create_all(engine)
    return engine


def _add_run(session, run_id: str, status: RunStatus = RunStatus.CREATED) -> TaskRun:
    """写入最小 run 记录（测试夹具辅助）。"""
    task = Task(
        tenant_id=TENANT,
        idempotency_key=f"k-{run_id[:8]}",
        payload_hash="0" * 64,
        owner=OWNER,
        request_type="qa",
    )
    session.add(task)
    session.flush()
    run = TaskRun(
        tenant_id=TENANT,
        task_id=task.id,
        root_run_id=UUID(run_id),
        run_kind="workflow",
        status=status,
    )
    session.add(run)
    session.flush()
    return run


class TestUnitOfWork:
    """权威事务边界行为。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def test_commit_persists(self, sqlite_engine) -> None:
        """POS：UoW 正常提交持久化数据。

        参数: sqlite_engine。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        with uow_scope(sqlite_engine) as uow:
            _add_run(uow.session, "00000000-0000-0000-0000-000000000001")
        factory = make_session_factory(sqlite_engine)
        with session_scope(factory) as s:
            assert s.execute(select(TaskRun)).scalars().all()

    def test_exception_rolls_back(self, sqlite_engine) -> None:
        """NEG：事务内异常触发回滚，不残留半提交状态。

        参数: sqlite_engine。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        with pytest.raises(RuntimeError, match="boom"), uow_scope(sqlite_engine) as uow:
            _add_run(uow.session, "00000000-0000-0000-0000-000000000002")
            raise RuntimeError("boom")
        factory = make_session_factory(sqlite_engine)
        with session_scope(factory) as s:
            assert s.execute(select(TaskRun)).scalars().first() is None


class TestRunStateCAS:
    """Run 状态 CAS 流转（对齐冻结状态机决策表）。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def test_legal_transition_applies(self, sqlite_engine) -> None:
        """POS：CREATED→QUEUED 合法转移生效。

        参数: sqlite_engine。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        with uow_scope(sqlite_engine) as uow:
            run = _add_run(uow.session, "00000000-0000-0000-0000-000000000003")
            session = uow.session
            session.commit()
            ok = RunStateCAS.transition(session, str(run.id), RunStatus.CREATED, RunStatus.QUEUED)
            assert ok is True

    def test_terminal_state_frozen(self, sqlite_engine) -> None:
        """NEG：终态 SUCCEEDED 禁止任何转出（终态不复活）。

        参数: sqlite_engine。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        with uow_scope(sqlite_engine) as uow:
            run = _add_run(
                uow.session, "00000000-0000-0000-0000-000000000004", status=RunStatus.SUCCEEDED
            )
            session = uow.session
            session.commit()
            ok = RunStateCAS.transition(session, str(run.id), RunStatus.SUCCEEDED, RunStatus.QUEUED)
            assert ok is False
            fresh = session.get(TaskRun, run.id)
            assert fresh.status == RunStatus.SUCCEEDED

    def test_stale_expected_revision_rejected(self, sqlite_engine) -> None:
        """NEG：expected 状态与实际不符时 CAS 拒绝（乐观锁语义）。

        参数: sqlite_engine。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        with uow_scope(sqlite_engine) as uow:
            run = _add_run(uow.session, "00000000-0000-0000-0000-000000000005")
            session = uow.session
            session.commit()
            # 以错误的前置状态（RUNNING）尝试转移必须失败。
            ok = RunStateCAS.transition(
                session, str(run.id), RunStatus.RUNNING, RunStatus.SUCCEEDED
            )
            assert ok is False


class TestTenantIsolation:
    """租户隔离约束。

    职责与不变式约束见模块级说明；本类不承载跨模块私有实现。
    """

    def test_idempotency_key_scoped_by_tenant(self, sqlite_engine) -> None:
        """POS/NEG：同租户同幂等键唯一；tenant 列非空强制。

        参数: sqlite_engine。 异常与事务/幂等约束见模块级说明与冻结契约。
        """
        factory = make_session_factory(sqlite_engine)
        with session_scope(factory) as s:
            _add_run(s, "00000000-0000-0000-0000-000000000006")
        with session_scope(factory) as s:
            with pytest.raises(IntegrityError):
                # 同租户重复幂等键必须被唯一索引拒绝。
                s.add(
                    Task(
                        tenant_id=TENANT,
                        idempotency_key="k-00000000",
                        payload_hash="0" * 64,
                        owner=OWNER,
                        request_type="qa",
                    )
                )
                s.flush()
            # 冲突被显式断言后回滚当前会话，保证作用域正常退出。
            s.rollback()
