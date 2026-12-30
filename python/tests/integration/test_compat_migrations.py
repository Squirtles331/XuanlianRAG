"""验证两条候选迁移路线都可以在独占的测试模式先行。

只在当前测试新建的随机 PostgreSQL 模式上操作，升级必须保留先行路线的业务记录。
"""

from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from tests.integration.test_pg_persistence import isolated_pg as isolated_pg

pytestmark = pytest.mark.integration


def _heads(engine):
    """读取实际记录的迁移终点。

    多分支阶段也核对全部版本，不能只取第一行。
    """
    with engine.connect() as conn:
        return set(conn.scalars(text("SELECT version_num FROM alembic_version")))


@pytest.mark.parametrize("first", ["0035", "0036"])
def test_independent_upgrade_preserves_first_branch(isolated_pg, first):
    """两种次序都必须能到达同一个终点，重复升级不会覆盖先行数据。

    每一路插入不同的业务记录，随后退回既有基线并检查表集合。
    """
    cfg = Config("alembic.ini")
    db = isolated_pg
    command.upgrade(cfg, "0024")
    original = set(inspect(db).get_table_names())
    command.upgrade(cfg, first)
    assert _heads(db) == {first}
    added = set(inspect(db).get_table_names()) - original
    flow = {"workflow_definition", "blackboard_entry"}
    knowledge = {"memory_projection", "qa_feedback"}
    assert added.isdisjoint({"artifact", "experience_candidate"})
    ids = {k: uuid4() for k in ("id", "tenant", "project", "actor", "trace", "answer", "run")}
    if first == "0035":
        assert flow <= added and added.isdisjoint(knowledge)
        insert = text(
            "INSERT INTO workflow_definition"
            "(id,tenant_id,project_id,workflow_key,name,created_by,trace_id) "
            "VALUES (:id,:tenant,:project,'w','迁移演练',:actor,:trace)"
        )
        read = text("SELECT created_by FROM workflow_definition WHERE id=:id")
    else:
        assert knowledge <= added and added.isdisjoint(flow)
        insert = text(
            "INSERT INTO qa_feedback"
            "(id,tenant_id,project_id,principal_id,key_hash,run_id,answer_id,body,trace_id) "
            "VALUES (:id,:tenant,:project,:actor,repeat('b',64),:run,:answer,'{}',:trace)"
        )
        read = text("SELECT principal_id FROM qa_feedback WHERE id=:id")
    with db.begin() as conn:
        conn.execute(insert, ids)
    command.upgrade(cfg, "0036" if first == "0035" else "0035")
    assert _heads(db) == {"0035", "0036"}
    for _ in range(2):
        command.upgrade(cfg, "head")
        assert _heads(db) == {"0031"}
        assert flow | knowledge | {"artifact", "experience_candidate"} <= set(
            inspect(db).get_table_names()
        )
        with db.connect() as conn:
            assert conn.scalar(read, ids) == ids["actor"]
    command.downgrade(cfg, "0024")
    assert _heads(db) == {"0024"}
    assert set(inspect(db).get_table_names()) == original
