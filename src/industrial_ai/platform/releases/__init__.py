"""M04 配置与发布模块包（WP-018 交付）。

公开：发布清单/活跃绑定/ConfigRevision/灰度/运行固定合同对象，
内存 ``ReleaseService`` 与 PostgreSQL 持久化 ``PgReleaseService``。
"""

from industrial_ai.platform.releases.contracts import (
    ActiveBinding,
    AgentBinding,
    AgentImpact,
    AuthorizationProbe,
    ConfigBinding,
    ConfigFieldSpec,
    ConfigRevision,
    ConfigSchema,
    ImpactReport,
    ManifestDependency,
    PinnedDependency,
    ReleaseManifest,
    ReleaseRollout,
    ReleaseState,
    RolloutState,
    RunReleasePin,
    closure_digest,
)
from industrial_ai.platform.releases.errors import ReleaseError
from industrial_ai.platform.releases.pg_store import PgReleaseService
from industrial_ai.platform.releases.service import ReleaseService

__all__ = [
    "ActiveBinding",
    "AgentBinding",
    "AgentImpact",
    "AuthorizationProbe",
    "ConfigBinding",
    "ConfigFieldSpec",
    "ConfigRevision",
    "ConfigSchema",
    "ImpactReport",
    "ManifestDependency",
    "PgReleaseService",
    "PinnedDependency",
    "ReleaseError",
    "ReleaseManifest",
    "ReleaseRollout",
    "ReleaseService",
    "ReleaseState",
    "RolloutState",
    "RunReleasePin",
    "closure_digest",
]
