"""DS-0017｜STEP-030 WP-015 第2轮复验 BLK-M02-001 唯一索引独立核验（真实 PostgreSQL）。

本文件为 A16 独立复验测试，核验 b0c3064 修订后迁移 0004 中 quota_policy
分层部分唯一索引在真实 PG 上确实生效（不是只看 DDL 定义）：
- 6 条按 level 的部分唯一索引（tenant/project/agent/root_task/node/model）
  在同 scope + 同 revision 时拒绝第二条插入（IntegrityError 唯一冲突）；
- 同 scope 但不同 revision、或不同 scope 同 revision 均允许插入（部分条件
  不误伤合法数据）；
- 不同 level 同 tenant + 同 revision 互不冲突（分层唯一语义彼此独立）；
- 同 level 缺 scope（如 project 层 project_id 为 NULL）不参与唯一约束
  （按迁移 WHERE 口径如实记录，不伪造约束）。

连接真实 PG 隔离库 s01_migration_test；测试数据使用独立 uuid4，事务内构造
后统一回滚自清理，不污染库；全部断言真实执行，不 xfail/skip，不伪造绿色。
"""

import os
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.integration

PG_URL = os.environ.get(
    "INDUSTRIAL_TEST_PG_URL",
    "postgresql+psycopg://postgres@localhost:5432/s01_migration_test",
)

# 六个 level 的 scope 列（参与该 level 部分唯一索引的维度列，tenant_id 为公共列）。
_SCOPE_COLS: dict[str, list[str]] = {
    "tenant": [],
    "project": ["project_id"],
    "agent": ["agent_id"],
    "root_task": ["root_run_id"],
    "node": ["node_id"],
    "model": ["model_profile_id"],
}


def _engine() -> sa.Engine:
    """连接真实 PG；不可达以 pytest.fail 记 BLOCKED（不 skip、不假称通过）。"""
    # 每例单独建引擎，连接归还时立即关闭，避免跨用例累积空闲会话。
    engine = sa.create_engine(PG_URL, poolclass=sa.pool.NullPool)
    try:
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except Exception as exc:
        pytest.fail(f"BLOCKED：真实 PostgreSQL 不可达（{type(exc).__name__}: {exc}）")
    return engine


def _new_scope(level: str) -> dict:
    """构造某 level 的 scope 取值（UUID 列用 uuid4，node_id 用字符串）。"""
    scope: dict = {}
    if "project_id" in _SCOPE_COLS[level]:
        scope["project_id"] = uuid4()
    if "agent_id" in _SCOPE_COLS[level]:
        scope["agent_id"] = uuid4()
    if "root_run_id" in _SCOPE_COLS[level]:
        scope["root_run_id"] = uuid4()
    if "node_id" in _SCOPE_COLS[level]:
        scope["node_id"] = f"node-{uuid4()}"
    if "model_profile_id" in _SCOPE_COLS[level]:
        scope["model_profile_id"] = uuid4()
    return scope


def _insert(conn: sa.Connection, tenant, level: str, revision: int, scope: dict) -> None:
    """插入一条 quota_policy 行；scope 列由参数显式给出，未给列保持 NULL。"""
    row = {
        "id": uuid4(),
        "tenant_id": tenant,
        "level": level,
        "max_root_budget_minor": 1_000_000,
        "currency": "CNY",
        "max_calls_per_minute": 100,
        "max_concurrency": 10,
        "price_revision": 1,
        "revision": revision,
        "row_version": 1,
    }
    row.update(scope)
    cols = ", ".join(row.keys())
    placeholders = ", ".join(f":{k}" for k in row)
    conn.execute(sa.text(f"INSERT INTO quota_policy ({cols}) VALUES ({placeholders})"), row)


@pytest.mark.parametrize("level", ["tenant", "project", "agent", "root_task", "node", "model"])
def test_quota_policy_partial_unique_per_level(level: str) -> None:
    """BLK-M02-001：逐 level 核验同 scope+同 revision 拒绝、不同 scope/revision 放行。

    参数: level: 被测层级（覆盖 tenant/project/agent/root_task/node/model 六个 level）。
    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = _engine()
    tenant = uuid4()
    scope = _new_scope(level)
    with engine.connect() as conn:
        trans = conn.begin()
        try:
            _insert(conn, tenant, level, 1, scope)  # 首条合法插入
            # 同 scope + 同 revision → 部分唯一索引必须拒绝（savepoint 隔离后继续）。
            with pytest.raises(IntegrityError), conn.begin_nested():
                _insert(conn, tenant, level, 1, scope)
            # 同 scope + 不同 revision → 允许（revision 参与唯一键）。
            _insert(conn, tenant, level, 2, scope)
            # 不同 scope + 同 revision → 允许（部分条件不误伤合法数据）。
            if level == "tenant":
                _insert(conn, uuid4(), level, 1, {})
            else:
                _insert(conn, tenant, level, 1, _new_scope(level))
        finally:
            trans.rollback()  # 统一回滚自清理


def test_quota_policy_different_level_same_revision_no_conflict() -> None:
    """BLK-M02-001：不同 level 同 tenant + 同 revision 互不冲突（分层唯一语义独立）。

    异常与事务/幂等约束见模块级说明与冻结契约。
    """
    engine = _engine()
    tenant = uuid4()
    with engine.connect() as conn:
        trans = conn.begin()
        try:
            _insert(conn, tenant, "tenant", 1, {})
            _insert(conn, tenant, "project", 1, {"project_id": uuid4()})
            _insert(conn, tenant, "agent", 1, {"agent_id": uuid4()})
            _insert(conn, tenant, "root_task", 1, {"root_run_id": uuid4()})
            _insert(conn, tenant, "node", 1, {"node_id": f"node-{uuid4()}"})
            _insert(conn, tenant, "model", 1, {"model_profile_id": uuid4()})
        finally:
            trans.rollback()


def test_quota_policy_null_scope_not_uniquely_constrained() -> None:
    """BLK-M02-001：project 层缺 scope（project_id=NULL）不参与唯一约束（按 WHERE 口径）。

    迁移 WHERE 为 level='project' AND project_id IS NOT NULL，故 project_id 为 NULL 的
    行不进入部分唯一索引，同 tenant+revision 的 NULL 行可重复插入；此为该索引设计口径，
    如实记录（不伪造约束），业务层应另行保证 scope 必填。
    """
    engine = _engine()
    tenant = uuid4()
    with engine.connect() as conn:
        trans = conn.begin()
        try:
            _insert(conn, tenant, "project", 1, {})  # project_id NULL
            _insert(conn, tenant, "project", 1, {})  # 同 tenant+revision 仍可插入（不冲突）
        finally:
            trans.rollback()
