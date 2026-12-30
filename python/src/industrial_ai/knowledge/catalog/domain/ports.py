"""M11 的显式依赖端口。

约束：无默认放行、无生产内存仓储、无 M04 功能导入。
边界：未装配权威事务/身份/索引端口时不能启动目录服务。
"""

from abc import ABC, abstractmethod
from contextlib import AbstractContextManager
from datetime import datetime

from industrial_ai.knowledge.catalog.domain.models import (
    CatalogState,
    Context,
    DocumentVersion,
    GenerationRef,
    KnowledgeSpace,
)


class CatalogRepository(ABC):
    """提供串行化目录事务。

    约束：适配层负责原子提交、回滚和跨进程 CAS，不允许脏读。
    边界：必须显式提供事务适配器，缺省情况下没有内存仓储或生产写入路径。
    """

    @abstractmethod
    def transaction(self) -> AbstractContextManager[CatalogState]:
        """打开隔离事务。

        约束：异常时回滚全部目录元数据。
        边界：对象字节与事务不原子，未引用对象须保持隔离等待对账。
        """
        raise NotImplementedError


class AuthorizationPort(ABC):
    """取得当前可信身份和资源权限。

    约束：实现必须活检身份、项目、资源、个人/Agent 以及授权修订。
    边界：拒绝与依赖故障均抛 DomainError，不能返回缓存成功。
    """

    @abstractmethod
    def require(
        self,
        context: Context,
        space: KnowledgeSpace,
        action: str,
        version: DocumentVersion | None,
        now: datetime,
    ) -> None:
        """检查本次精确操作。

        约束：Context 是待核对上下文，不能作为已认证证明。
        边界：动作由服务固定生成，权限拒绝须由权威端审计。
        """
        raise NotImplementedError


class IndexPort(ABC):
    """提供可验证索引代次读取。

    约束：必须核验实际目标 ID/hash/计数和验证记录，禁止只信 ready 标志。
    边界：核验失败或故障阻断发布和检索读取。
    """

    @abstractmethod
    def verified_generation(self, version: DocumentVersion) -> GenerationRef:
        """返回精确文档版本的当前已核验代次。

        约束：不得复用其他租户或版本的核验结果。
        边界：该端口不实现 M15 的索引构建，也不批准 M04 发布。
        """
        raise NotImplementedError
