"""仅供 WP-037 测试的合成权限、事务和索引文件适配。

约束：不随产品装配，无身份认证能力；显式合成身份不能充当真实轨证据。
边界：磁盘原件和索引清单真实读写，权威仓储仍是测试内存实现。
"""

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import RLock
from uuid import UUID, uuid4

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.isolation import QuarantineObjects
from industrial_ai.knowledge.catalog.domain.models import (
    CatalogState,
    Context,
    DocumentVersion,
    GenerationRef,
    KnowledgeSpace,
    ScopeKind,
    Upload,
)
from industrial_ai.knowledge.catalog.domain.ports import (
    AuthorizationPort,
    CatalogRepository,
    IndexPort,
)
from industrial_ai.knowledge.catalog.domain.service import CatalogService

NOW = datetime(2026, 12, 27, 12, tzinfo=UTC)
ACTIONS = {
    "create",
    "upload",
    "scan",
    "publish",
    "read",
    "retrieve",
    "share",
    "bind",
    "revoke",
    "delete",
    "list",
}


class MemoryTransactions(CatalogRepository):
    """测试内存事务，使用副本回滚和锁串行化。

    约束：只在 tests，不替代 A10 的 PG 约束/崩溃恢复测试。
    边界：注入提交失败时内存状态回滚，隔离对象可能遗留。
    """

    def __init__(self) -> None:
        """创建空测试仓储。

        约束：每个 fixture 独立。
        边界：不创建数据库或连接网络。
        """
        self.state = CatalogState()
        self.lock = RLock()
        self.fail_commit = False

    @contextmanager
    def transaction(self) -> Iterator[CatalogState]:
        """在锁内提交或回滚一次测试事务。

        约束：仅测试隔离/并发语义。
        边界：不声称具备数据库持久性。
        """
        with self.lock:
            working = deepcopy(self.state)
            yield working
            if self.fail_commit:
                raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "synthetic commit failure")
            self.state = deepcopy(working)


class SyntheticAuthority(AuthorizationPort):
    """测试专用显式许可表。

    约束：默认拒绝，许可绑定租户、主体、空间、动作，可追加版本拒绝。
    边界：不是 M01，不核验真实 token，不能用于真实身份轨。
    """

    def __init__(self) -> None:
        """创建空许可表。

        约束：每测试独立，无管理员隐式放行。
        边界：所有主体均为随机合成 UUID。
        """
        self.grants: set[tuple[UUID, UUID, UUID, str]] = set()
        self.denied_versions: set[UUID] = set()
        self.available = True
        self.calls: list[str] = []
        self.deny_at: int | None = None

    def allow(self, context: Context, space: KnowledgeSpace, actions: set[str] = ACTIONS) -> None:
        """给测试主体显式添加有限许可。

        约束：调用仅在 fixture，不通过产品服务自行授予。
        边界：不会自动授权其他租户或空间。
        """
        self.grants.update(
            (context.tenant_id, context.actor_id, space.id, action) for action in actions
        )

    def require(
        self,
        context: Context,
        space: KnowledgeSpace,
        action: str,
        version: DocumentVersion | None,
        now: datetime,
    ) -> None:
        """检查合成许可并记录调用。

        约束：缺许可、撤销、过期、故障都明确失败。
        边界：用于证明服务调用检查的位置，不证明真实认证正确。
        """
        self.calls.append(action)
        if not self.available:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "synthetic authority unavailable")
        if (
            self.deny_at == len(self.calls)
            or (context.tenant_id, context.actor_id, space.id, action) not in self.grants
            or (version is not None and version.id in self.denied_versions)
            or now >= NOW + timedelta(days=2)
        ):
            raise DomainError(ErrorCode.ACL_DENIED, "synthetic permission denied")


class LocalIndexInventory(IndexPort):
    """真实磁盘清单验证器，仅用于本地组件集成。

    约束：核验每份测试索引文件的版本、原件摘要和内容摘要。
    边界：不是向量构建或 Qdrant，不证明 M15/PG 真实联调。
    """

    def __init__(self, root: Path) -> None:
        """创建本工单内测试索引目录。

        约束：每次 fixture 隔离。
        边界：不访问现存索引服务。
        """
        self.root = root
        root.mkdir()
        self.refs: dict[UUID, GenerationRef] = {}

    def build(self, version: DocumentVersion, content: bytes) -> GenerationRef:
        """写入本地合成索引清单。

        约束：只从已知原版内容生成一条记录，记录摘要实际计算。
        边界：不执行向量化或模型调用。
        """
        generation = GenerationRef(
            id=uuid4(),
            tenant_id=version.tenant_id,
            space_id=version.space_id,
            version_id=version.id,
            sha256=version.sha256,
            expected_count=1,
            actual_count=1,
            verification_ref="local-inventory-check",
        )
        record = {"version_id": str(version.id), "sha256": hashlib.sha256(content).hexdigest()}
        (self.root / version.id.hex).write_text(json.dumps(record), encoding="utf8")
        self.refs[version.id] = generation
        return generation

    def verified_generation(self, version: DocumentVersion) -> GenerationRef:
        """读取实际索引清单并比对原版摘要。

        约束：缺失、损坏和摘要漂移都阻断。
        边界：本检查仅覆盖本地文件组件。
        """
        try:
            record = json.loads((self.root / version.id.hex).read_text(encoding="utf8"))
        except (OSError, ValueError) as exc:
            raise DomainError(ErrorCode.INDEX_NOT_READY, "local inventory unavailable") from exc
        if record != {"version_id": str(version.id), "sha256": version.sha256}:
            raise DomainError(ErrorCode.INDEX_NOT_READY, "local inventory mismatch")
        ref = self.refs.get(version.id)
        if ref is None:
            raise DomainError(ErrorCode.INDEX_NOT_READY, "local generation unavailable")
        return ref


@dataclass
class Harness:
    """组织一个合成测试实例。

    约束：所有字节都在 pytest 私有临时目录。
    边界：不读取真实客户数据。
    """

    service: CatalogService
    repository: MemoryTransactions
    authority: SyntheticAuthority
    objects: QuarantineObjects
    index: LocalIndexInventory
    context: Context
    space: KnowledgeSpace

    def command(self, **changes: object) -> Upload:
        """生成明确标注的合成命令。

        约束：源引用和内容均为虚构。
        边界：覆盖字段仍经模型校验。
        """
        values: dict[str, object] = dict(
            document_id=uuid4(),
            filename="fixture.txt",
            media_type="text/plain",
            source_ref="synthetic:fixture",
            classification=3,
            retention_until=NOW + timedelta(days=1),
            idempotency_key=uuid4(),
            expected_version=0,
        )
        values.update(changes)
        return Upload.model_validate(values)

    def upload(self, content: bytes = b"synthetic evidence", **changes: object) -> DocumentVersion:
        """创建真实隔离原件。

        约束：通过领域服务执行，未扫描仍不可读。
        边界：不伪造成功状态。
        """
        return self.service.upload(self.context, self.space.id, self.command(**changes), content)

    def published(
        self, content: bytes = b"synthetic evidence", **changes: object
    ) -> DocumentVersion:
        """实际完成本地上传、扫描、索引清单、发布链。

        约束：每一步独立调用，错误直接传播。
        边界：该辅助不代表生产发布许可。
        """
        version = self.upload(content, **changes)
        version = self.service.scan(self.context, version.id)
        self.index.build(version, content)
        return self.service.publish(self.context, version.id, version.row_version)


def harness(root: Path, kind: ScopeKind = ScopeKind.PROJECT) -> Harness:
    """构建全部隔离的本地合成组件。

    约束：生成随机身份；授权由测试显式设置。
    边界：任何真实身份/数据库/向量服务均未调用。
    """
    root.mkdir(exist_ok=True)
    project = uuid4() if kind == ScopeKind.PROJECT else None
    agent = uuid4() if kind == ScopeKind.AGENT else None
    context = Context(
        tenant_id=uuid4(),
        actor_id=uuid4(),
        project_id=project,
        agent_id=agent,
        trace_id=uuid4(),
        deadline_at=NOW + timedelta(minutes=1),
    )
    space = KnowledgeSpace(
        id=uuid4(),
        tenant_id=context.tenant_id,
        owner_id=context.actor_id,
        kind=kind,
        project_id=project,
        agent_id=agent,
        created_at=NOW,
        retention_until=NOW + timedelta(days=3),
    )
    repository, authority = MemoryTransactions(), SyntheticAuthority()
    objects, index = QuarantineObjects(root / "quarantine"), LocalIndexInventory(root / "index")
    service = CatalogService(repository, authority, objects, index, lambda: NOW)
    authority.allow(context, space)
    service.create_space(context, space)
    return Harness(service, repository, authority, objects, index, context, space)
