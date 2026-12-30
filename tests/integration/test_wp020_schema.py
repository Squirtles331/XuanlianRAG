"""TC-020-INTEGRATION-1 的 M09 数据库契约与事务边界。

只使用显式本机测试库，反射迁移后的真实表，随机租户和运行随事务回滚。
"""

import os
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.dialects.postgresql import JSONB

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def database():
    """反射运行权威表、检查点和回执。

    缺少表或依赖不可用时直接失败，测试不补建任何表或索引。
    """
    url = sa.engine.make_url(os.environ["INDUSTRIAL_TEST_PG_URL"])
    assert url.get_backend_name() == "postgresql"
    assert url.host in {"127.0.0.1", "::1", "localhost"}
    engine = sa.create_engine(url)
    try:
        metadata = sa.MetaData()
        metadata.reflect(
            engine,
            only=[
                "task",
                "task_run",
                "task_event",
                "agent_definition",
                "task_checkpoint",
                "task_command",
            ],
        )
        yield engine, metadata.tables
    finally:
        engine.dispose()


@pytest.fixture()
def run(database):
    """以旧列集合写入一组虚构任务和运行。

    不提交外层事务，负例使用保存点，断言失败时也不残留跨用例数据。
    """
    engine, tables = database
    tenant, task_id, run_id, actor = uuid4(), uuid4(), uuid4(), uuid4()
    with engine.connect() as conn:
        conn.execute(
            tables["task"].insert(),
            dict(
                id=task_id,
                tenant_id=tenant,
                owner=actor,
                request_type="qa",
                idempotency_key="fixture",
                payload_hash="a" * 64,
                status="open",
            ),
        )
        conn.execute(
            tables["task_run"].insert(),
            dict(
                id=run_id,
                tenant_id=tenant,
                task_id=task_id,
                root_run_id=run_id,
                run_kind="agent",
                status="queued",
            ),
        )
        checkpoint = dict(
            id=uuid4(),
            tenant_id=tenant,
            run_id=run_id,
            version=1,
            body={"ir_version": 1, "input_ref": "fixture:input", "output_ref": "fixture:output"},
            digest="c" * 64,
            trace_id=uuid4(),
        )
        command = dict(
            tenant_id=tenant,
            project_id=uuid4(),
            actor_id=actor,
            operation="pause",
            key_hash="d" * 64,
            request_hash="e" * 64,
            run_id=run_id,
            response={"status": "paused"},
        )
        yield conn, tables, task_id, checkpoint, command


def _reject(conn, statement, constraint):
    """在独立保存点验证具体约束名。

    区分真实的租户或版本冲突与无关数据库异常。
    """
    with pytest.raises(sa.exc.IntegrityError) as failed, conn.begin_nested():
        conn.execute(statement)
    assert failed.value.orig.diag.constraint_name == constraint


def test_tc020_schema_head_and_receipt_domain(database):
    """当前数据库必须使用包含 0008 的单头迁移链。

    核对检查点与命令列的可空性、时间戳、JSONB 类型和完整幂等键。
    """
    engine, tables = database
    scripts = ScriptDirectory.from_config(
        Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    )
    head = scripts.get_current_head()
    assert head is not None
    assert "0008" in {node.revision for node in scripts.iterate_revisions(head, "base")}
    assert scripts.get_revision("0008").down_revision == "0007"
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == head
    for name, payload in [("task_checkpoint", "body"), ("task_command", "response")]:
        columns = tables[name].c
        assert all(not col.nullable for col in columns)
        assert isinstance(columns[payload].type, JSONB)
        assert columns.created_at.type.timezone and columns.created_at.server_default is not None
    assert isinstance(tables["task_checkpoint"].c.version.type, sa.BigInteger)
    assert isinstance(tables["task_run"].c.row_version.type, sa.BigInteger)
    assert tables["task_command"].primary_key.columns.keys() == [
        "tenant_id",
        "project_id",
        "actor_id",
        "operation",
        "key_hash",
    ]


def test_tc020_legacy_scope_and_real_agent_reference(run):
    """历史行不伪造项目、用途、智能体、重试来源或跟踪标识。

    当前任务可以登记同租户智能体，其他租户的真实外键必须失败。
    """
    conn, tables, task_id, checkpoint, command = run
    tasks, runs = tables["task"], tables["task_run"]
    match = tasks.c.id == task_id
    old = conn.execute(sa.select(tasks).where(match)).one()
    assert old.project_id is old.agent_id is old.purpose is None
    previous = conn.execute(sa.select(runs).where(runs.c.id == command["run_id"])).one()
    assert previous.row_version == 1 and previous.retry_of is previous.trace_id is None
    agent, foreign_agent = uuid4(), uuid4()
    for agent_id, tenant_id in [(agent, command["tenant_id"]), (foreign_agent, uuid4())]:
        conn.execute(
            tables["agent_definition"]
            .insert()
            .values(
                id=agent_id,
                tenant_id=tenant_id,
                project_id=command["project_id"],
                agent_key="fixture",
                name="虚构执行者",
                owner_id=command["actor_id"],
            )
        )
    update = tasks.update().where(match).values(project_id=command["project_id"], purpose="qa")
    _reject(conn, update.values(agent_id=foreign_agent), "fk_task_agent_definition")
    conn.execute(update.values(agent_id=agent))
    assert conn.scalar(sa.select(tasks.c.agent_id).where(match)) == agent
    conn.execute(
        runs.update().where(runs.c.id == command["run_id"]).values(trace_id=checkpoint["trace_id"])
    )
    assert (
        conn.scalar(sa.select(runs.c.trace_id).where(runs.c.id == command["run_id"]))
        == checkpoint["trace_id"]
    )


def test_tc020_retry_source_and_version_guards(run):
    """重试只能指向同租户的其他运行，初始版本必须为正。

    使用不同租户的真实运行验证复合外键，避免仅验证不存在的 UUID。
    """
    conn, tables, task_id, _, command = run
    tasks, runs = tables["task"], tables["task_run"]
    run_id, tenant = command["run_id"], command["tenant_id"]
    change = runs.update().where(runs.c.id == run_id)
    _reject(conn, change.values(row_version=0), "ck_task_run_version")
    _reject(conn, change.values(retry_of=run_id), "ck_task_run_retry_source")
    foreign, foreign_task, foreign_run = uuid4(), uuid4(), uuid4()
    conn.execute(
        tasks.insert().values(
            id=foreign_task,
            tenant_id=foreign,
            owner=uuid4(),
            request_type="qa",
            idempotency_key="fixture",
            payload_hash="a" * 64,
            status="open",
        )
    )
    conn.execute(
        runs.insert().values(
            id=foreign_run,
            tenant_id=foreign,
            task_id=foreign_task,
            root_run_id=foreign_run,
            run_kind="agent",
            status="failed",
        )
    )
    _reject(conn, change.values(retry_of=foreign_run), "fk_task_run_retry")
    conn.execute(change.values(status="failed"))
    retry = uuid4()
    conn.execute(
        runs.insert().values(
            id=retry,
            tenant_id=tenant,
            task_id=task_id,
            root_run_id=retry,
            run_kind="agent",
            status="queued",
            retry_of=run_id,
            trace_id=uuid4(),
        )
    )
    assert conn.scalar(sa.select(runs.c.retry_of).where(runs.c.id == retry)) == run_id
    assert conn.scalar(sa.select(runs.c.status).where(runs.c.id == run_id)) == "failed"


def test_tc020_checkpoint_append_only_and_tenant_isolation(run):
    """拒绝同版本重复、非正版本、跨租户关联和原地篡改。

    新版本可另行追加，旧版正文与摘要必须保持原样。
    """
    conn, tables, _, checkpoint, _ = run
    checkpoints = tables["task_checkpoint"]
    conn.execute(checkpoints.insert(), checkpoint)
    for fields, constraint in [
        ({}, "uq_task_checkpoint_version"),
        ({"version": 0}, "ck_task_checkpoint_version"),
        ({"tenant_id": uuid4()}, "fk_task_checkpoint_run"),
    ]:
        _reject(
            conn, checkpoints.insert().values(dict(checkpoint, id=uuid4(), **fields)), constraint
        )
    match = checkpoints.c.id == checkpoint["id"]
    _reject(conn, checkpoints.update().where(match).values(body={}), "ck_task_checkpoint_immutable")
    _reject(conn, checkpoints.delete().where(match), "ck_task_checkpoint_immutable")
    conn.execute(checkpoints.insert(), dict(checkpoint, id=uuid4(), version=2))
    saved = conn.execute(sa.select(checkpoints).where(match)).one()
    assert saved.body == checkpoint["body"] and saved.digest == checkpoint["digest"]


def test_tc020_command_replay_rolls_back_state_event_and_checkpoint(run):
    """命令冲突应原子撤销同事务内的状态、事件和检查点变更。

    其他操作者可独立使用相同幂等键，跨租户回执不能指向该运行。
    """
    conn, tables, _, checkpoint, command = run
    commands, events, runs = tables["task_command"], tables["task_event"], tables["task_run"]
    checkpoints = tables["task_checkpoint"]
    conn.execute(commands.insert(), [command, dict(command, actor_id=uuid4())])
    _reject(conn, commands.insert().values(dict(command, tenant_id=uuid4())), "fk_task_command_run")
    run_id = command["run_id"]
    with pytest.raises(sa.exc.IntegrityError) as conflict, conn.begin_nested():
        conn.execute(
            runs.update().where(runs.c.id == run_id).values(status="paused", row_version=2)
        )
        conn.execute(
            events.insert().values(
                tenant_id=command["tenant_id"],
                root_run_id=run_id,
                run_id=run_id,
                seq=1,
                event_type="run.state",
                event_version=1,
                trace_id=str(checkpoint["trace_id"]),
                sanitized_data="{}",
            )
        )
        conn.execute(checkpoints.insert(), checkpoint)
        conn.execute(commands.insert(), dict(command, request_hash="f" * 64))
    assert conflict.value.orig.diag.constraint_name == "task_command_pkey"
    assert conn.scalar(sa.select(events.c.id).where(events.c.root_run_id == run_id)) is None
    assert conn.scalar(sa.select(checkpoints.c.id).where(checkpoints.c.run_id == run_id)) is None
    current = conn.execute(sa.select(runs).where(runs.c.id == run_id)).one()
    assert current.status == "queued" and current.row_version == 1
