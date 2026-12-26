"""M04 配置与发布模块包（WP-018 交付）。

归属: src/industrial_ai/platform/releases/__init__.py；分层契约见 specs/02 与 specs/contracts。
"""

from industrial_ai.platform.releases.service import (
    ActiveBinding,
    ManifestDependency,
    ReleaseManifest,
    ReleaseService,
    ReleaseState,
)

__all__ = [
    "ActiveBinding",
    "ManifestDependency",
    "ReleaseManifest",
    "ReleaseService",
    "ReleaseState",
]
