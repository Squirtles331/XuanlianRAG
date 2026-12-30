"""TC-019-INTEGRATION-1 的 PostgreSQL 结构和约束验证。

使用本地显式测试库，每例独立事务回滚，所有业务值均为随机或虚构数据。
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
TABLES = (
    "agent_definition",
    "agent_revision",
    "agent_release",
    "agent_scope_binding",
    "agent_command",
)


@pytest.fixture(scope="module")
def database():
    """从已迁移的真实数据库反射表结构。

    不自行建表，确保被验证的 DDL 来自 Alembic 迁移。
    """
    url = sa.engine.make_url(os.environ["INDUSTRIAL_TEST_PG_URL"])
    assert url.host in {"localhost", "127.0.0.1", "::1"}
    assert url.get_backend_name() == "postgresql"
    engine = sa.create_engine(url)
    try:
        metadata = sa.MetaData()
        metadata.reflect(engine, only=[*TABLES, "release_manifest"])
        yield engine, metadata.tables
    finally:
        engine.dispose()


@pytest.fixture()
def registry(database):
    """为每例登记两个租户和同租户内的两个不同智能体。

    各负例通过保存点独立触发数据库约束，关闭连接时回滚最外层事务。
    """
    engine, tables = database
    with engine.connect() as conn:
        tenant, project, owner = uuid4(), uuid4(), uuid4()
        agent, revision, manifest = uuid4(), uuid4(), uuid4()
        definition = dict(
            id=agent,
            tenant_id=tenant,
            project_id=project,
            agent_key="fixture",
            name="虚构智能体",
            owner_id=owner,
        )
        other_tenant, other_agent, foreign_manifest = uuid4(), uuid4(), uuid4()
        conn.execute(
            tables["agent_definition"].insert(),
            [
                definition,
                dict(definition, id=other_agent, agent_key="another", name="第二个虚构智能体"),
                dict(definition, id=uuid4(), tenant_id=other_tenant),
            ],
        )
        revision_data = dict(
            id=revision,
            tenant_id=tenant,
            agent_id=agent,
            version=1,
            definition={"input_schema": {"type": "object"}},
            digest="1" * 64,
            created_by=owner,
        )
        conn.execute(tables["agent_revision"].insert(), revision_data)
        # 只建立用于验证外键的草稿，没有真实审批或发布行为。
        draft = dict(
            id=manifest,
            tenant_id=tenant,
            resource_kind="agent",
            resource_key="fixture",
            version="1",
            content_digest="a" * 64,
            state="draft",
            config={},
            dependencies=[],
            row_version=1,
        )
        conn.execute(
            tables["release_manifest"].insert(),
            [
                draft,
                dict(draft, id=foreign_manifest, tenant_id=other_tenant),
            ],
        )
        release = dict(
            id=manifest,
            tenant_id=tenant,
            agent_id=agent,
            revision_id=revision,
            created_by=owner,
        )
        scope = dict(
            tenant_id=tenant, project_id=project, agent_id=agent, release_id=manifest, purpose="qa"
        )
        command = dict(
            tenant_id=tenant,
            actor_id=owner,
            project_id=project,
            operation="register",
            key_hash="a" * 64,
            request_hash="b" * 64,
            agent_id=agent,
            response={"version": 1},
        )
        yield (
            conn,
            tables,
            definition,
            revision_data,
            release,
            scope,
            command,
            (
                other_tenant,
                other_agent,
                foreign_manifest,
            ),
        )


def _reject(conn, statement, constraint):
    """核实失败来自预期的数据库约束。

    回滚失败语句的保存点，避免后续检查因整个事务失效而误通过。
    """
    with pytest.raises(sa.exc.IntegrityError) as failure, conn.begin_nested():
        conn.execute(statement)
    assert failure.value.orig.diag.constraint_name == constraint


def test_tc019_schema_storage_contract(database):
    """验证数据库真实单版本和五张表的列属性。

    检查 JSONB、带时区时间戳、非空租户、主键顺序及历史表共存。
    """
    engine, tables = database
    with engine.connect() as conn:
        cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        scripts = ScriptDirectory.from_config(cfg)
        head = scripts.get_current_head()
        assert head is not None
        assert "0007" in {node.revision for node in scripts.iterate_revisions(head, "base")}
        assert scripts.get_revision("0007").down_revision == "0006"
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == head
        assert sa.inspect(conn).has_table("agent_binding")
        indexes = sa.inspect(conn).get_indexes("agent_definition")
        assert any(index["column_names"] == ["tenant_id", "project_id", "id"] for index in indexes)
    for name in TABLES:
        columns = tables[name].c
        assert all(not column.nullable for column in columns)
        assert isinstance(columns.tenant_id.type, sa.Uuid)
        assert columns.created_at.type.timezone and columns.created_at.server_default is not None
    assert isinstance(tables["agent_revision"].c.definition.type, JSONB)
    assert isinstance(tables["agent_command"].c.response.type, JSONB)
    assert isinstance(tables["agent_definition"].c.row_version.type, sa.BigInteger)
    assert tables["agent_scope_binding"].primary_key.columns.keys() == [
        "tenant_id",
        "agent_id",
        "release_id",
        "project_id",
        "purpose",
    ]
    assert tables["agent_command"].primary_key.columns.keys() == [
        "tenant_id",
        "actor_id",
        "project_id",
        "operation",
        "key_hash",
    ]


def test_tc019_unique_definition_revision_and_retirement(registry):
    """同租户标识和版本唯一，注销保留原修订。

    另一租户可使用相同标识，非法状态与非正版本在入库前被拦截。
    """
    conn, tables, agent, revision, *_ = registry
    definitions, revisions = tables["agent_definition"], tables["agent_revision"]
    current = conn.execute(sa.select(definitions).where(definitions.c.id == agent["id"])).one()
    assert current.status == "active" and current.row_version == 1
    assert current.created_at == current.updated_at
    _reject(
        conn,
        definitions.insert().values(dict(agent, id=uuid4(), name="新名称")),
        "uq_agent_definition_key",
    )
    _reject(
        conn,
        definitions.insert().values(dict(agent, id=uuid4(), agent_key="new")),
        "uq_agent_definition_name",
    )
    conn.execute(definitions.insert(), dict(agent, id=uuid4(), project_id=uuid4(), agent_key="new"))
    _reject(
        conn, revisions.insert().values(dict(revision, id=uuid4())), "uq_agent_revision_version"
    )
    _reject(
        conn,
        revisions.insert().values(dict(revision, id=uuid4(), version=0)),
        "ck_agent_revision_version",
    )
    update = definitions.update().where(definitions.c.id == agent["id"])
    _reject(conn, update.values(status="disabled"), "ck_agent_definition_status")
    _reject(conn, update.values(row_version=0), "ck_agent_definition_row_version")
    conn.execute(update.values(status="retired", row_version=2))
    assert (
        conn.scalar(sa.select(revisions.c.digest).where(revisions.c.id == revision["id"]))
        == revision["digest"]
    )


def test_tc019_immutable_unpublished_revision(registry):
    """尚无发布引用的原修订同样不可直接改写或删除。

    校验触发器拦截后仍可追加新版本，原始内容不受影响。
    """
    conn, tables, _, revision, *_ = registry
    revisions = tables["agent_revision"]
    match = revisions.c.id == revision["id"]
    _reject(
        conn, revisions.update().where(match).values(definition={}), "ck_agent_revision_immutable"
    )
    _reject(conn, revisions.delete().where(match), "ck_agent_revision_immutable")
    conn.execute(revisions.insert(), dict(revision, id=uuid4(), version=2))
    assert conn.scalar(sa.select(revisions.c.definition).where(match)) == revision["definition"]


def test_tc019_tenant_and_agent_fk_isolation(registry):
    """跨租户和同租户错智能体的清单、修订、用途及回执均拒绝。

    每个外键都有合法路径，防止约束误伤本租户正常登记。
    """
    conn, tables, _, revision, release, scope, command, others = registry
    foreign, other_agent, foreign_manifest = others
    revisions, releases = tables["agent_revision"], tables["agent_release"]
    scopes, commands = tables["agent_scope_binding"], tables["agent_command"]
    _reject(
        conn,
        revisions.insert().values(dict(revision, id=uuid4(), tenant_id=foreign)),
        "fk_agent_revision_definition",
    )
    _reject(
        conn,
        releases.insert().values(dict(release, id=foreign_manifest)),
        "fk_agent_release_manifest",
    )
    _reject(
        conn,
        releases.insert().values(dict(release, agent_id=other_agent)),
        "fk_agent_release_revision",
    )
    conn.execute(releases.insert(), release)
    for change in [{"tenant_id": foreign}, {"agent_id": other_agent}]:
        _reject(conn, scopes.insert().values(dict(scope, **change)), "fk_agent_scope_release")
    _reject(
        conn,
        commands.insert().values(dict(command, tenant_id=foreign)),
        "fk_agent_command_definition",
    )
    conn.execute(scopes.insert(), [scope, dict(scope, purpose="review")])
    conn.execute(commands.insert(), [command, dict(command, actor_id=uuid4())])
    _reject(conn, scopes.insert().values(scope), "agent_scope_binding_pkey")
    _reject(
        conn, commands.insert().values(dict(command, request_hash="c" * 64)), "agent_command_pkey"
    )
