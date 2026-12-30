"""适配器无关的 CatalogRepository 事务契约断言。

约束：仅依赖现有事务端口；未来 PG 适配应提供同样的隔离合成 fixture 再运行。
边界：本包当前调用者只有 MemoryTransactions，结果不证明真实 PG/FK/崩溃恢复。
"""

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Event
from uuid import UUID, uuid4

from industrial_ai.knowledge.catalog.domain.models import DocumentVersion, KnowledgeSpace, ScopeKind
from industrial_ai.knowledge.catalog.domain.ports import CatalogRepository


@dataclass(frozen=True)
class RepositorySeed:
    """提供范围一致、明确合成的空间和原版记录。

    约束：真实 PG 夹具还须创建原件定位及所需权威父行。
    边界：不创建数据库结构，不向任何实际存储连接。
    """

    space: KnowledgeSpace
    version: DocumentVersion
    command_id: UUID


def seed() -> RepositorySeed:
    """生成每项契约测试独立的合法内部模型。

    约束：随机 ID，UTC 时刻，摘要仅对应合成测试对象。
    边界：调用方负责生产适配所需的真实字节和 FK fixture。
    """
    tenant, actor, project, space_id = uuid4(), uuid4(), uuid4(), uuid4()
    now = datetime.now(UTC)
    space = KnowledgeSpace(
        id=space_id,
        tenant_id=tenant,
        owner_id=actor,
        kind=ScopeKind.PROJECT,
        project_id=project,
        created_at=now,
        retention_until=now + timedelta(days=2),
    )
    version = DocumentVersion(
        id=uuid4(),
        tenant_id=tenant,
        space_id=space_id,
        document_id=uuid4(),
        version=1,
        blob_id=uuid4(),
        sha256="0" * 64,
        size=1,
        filename="fixture.txt",
        media_type="text/plain",
        source_ref="synthetic:contract",
        owner_id=actor,
        classification=3,
        created_at=now,
        retention_until=now + timedelta(days=1),
        trace_id=uuid4(),
    )
    return RepositorySeed(space, version, uuid4())


def assert_commit_and_rollback(repository: CatalogRepository) -> None:
    """验证元数据、回执与审计整体提交和整体回滚。

    约束：回滚不能丢已有提交或留下半条新命令。
    边界：需要传入每测试独占的仓储，不隐式清空已有数据。
    """
    fixture = seed()
    version, space = fixture.version, fixture.space
    key = (space.tenant_id, space.owner_id, space.id, fixture.command_id)
    event = (uuid4(), space.tenant_id, version.id, "quarantined", version.trace_id)
    with repository.transaction() as state:
        assert not state.versions
        state.spaces[space.id] = space
        state.versions[version.id] = version
        state.commands[key] = ("0" * 64, version.id)
        state.events.append(event)
    with repository.transaction() as state:
        assert state.spaces[space.id] == space
        assert state.versions[version.id] == version
        assert state.commands[key] == ("0" * 64, version.id)
        assert state.events == [event]
        before = deepcopy(state)
    try:
        with repository.transaction() as state:
            state.versions.clear()
            state.commands.clear()
            state.events.append((uuid4(), space.tenant_id, version.id, "invalid", version.trace_id))
            raise RuntimeError("synthetic rollback")
    except RuntimeError as error:
        assert str(error) == "synthetic rollback"
    with repository.transaction() as state:
        assert state == before


def assert_detached_state_cannot_write(repository: CatalogRepository) -> None:
    """验证事务对象离开上下文后不再拥有写入权。

    约束：外部残留引用不能无事务地更改权威状态。
    边界：适配器可以复制、冻结或失效对象，但必须阻断隐式写入。
    """
    fixture = seed()
    with repository.transaction() as detached:
        detached.spaces[fixture.space.id] = fixture.space
    detached.spaces.clear()
    with repository.transaction() as state:
        assert state.spaces[fixture.space.id] == fixture.space


def assert_no_dirty_read(repository: CatalogRepository, *, rollback: bool) -> None:
    """通过真实线程验证未提交事务不能被其他读取看见。

    约束：允许读旧快照或等待提交；回滚之后不得保留临时记录。
    边界：PG 适配须自行在 transaction 中提供独立连接；此断言不替代 OS 进程崩溃。
    """
    fixture = seed()
    staged, release = Event(), Event()

    def writer() -> None:
        try:
            with repository.transaction() as state:
                state.spaces[fixture.space.id] = fixture.space
                staged.set()
                assert release.wait(5)
                if rollback:
                    raise RuntimeError("synthetic abort")
        except RuntimeError as error:
            assert rollback and str(error) == "synthetic abort"

    def reader() -> bool:
        with repository.transaction() as state:
            return fixture.space.id in state.spaces

    with ThreadPoolExecutor(max_workers=2) as pool:
        writing = pool.submit(writer)
        assert staged.wait(5)
        reading = pool.submit(reader)
        try:
            early = reading.result(timeout=0.05)
        except TimeoutError:
            early = None
        finally:
            release.set()
        writing.result(timeout=5)
        observed = reading.result(timeout=5)
    if early is not None:
        assert early is False
    if rollback:
        assert observed is False
    assert reader() is (not rollback)
