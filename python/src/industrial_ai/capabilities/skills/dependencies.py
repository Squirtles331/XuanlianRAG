"""在联合发布的固定版本之上校验业务技能依赖。

发布服务负责跨资源审批和有效性。技能层额外拒绝间接递归、范围不兼容、
重复键的多版本及超限依赖图。整个检查不调用业务方法。
"""

from collections.abc import Callable
from uuid import UUID

from industrial_ai.capabilities.skills.contracts import SkillRevision, SkillTemplate, digest
from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.platform.releases.contracts import ReleaseManifest, ReleaseState
from industrial_ai.runtime.agent_registry.contracts import ResourceRef

MAX_SKILL_DEPTH = 16


def template(key: str, revision: SkillRevision) -> SkillTemplate:
    """为不可变修订生成最小联合发布模板。

    以内容摘要绑定技能，不向清单扩散业务步骤或企业示例。
    """
    if digest(revision.spec.model_dump(mode="json")) != revision.digest:
        raise DomainError(ErrorCode.VERSION_CONFLICT, "技能定义摘要不一致")
    return SkillTemplate(
        resource_key=key,
        version=str(revision.version),
        config={"revision_id": str(revision.revision_id), "revision_digest": revision.digest},
        dependencies=revision.spec.dependencies(),
    )


def require_manifest(tenant: UUID, candidate: SkillTemplate, manifest: ReleaseManifest) -> None:
    """仅接受发布端在当前授权事务已经解析出的有效固定清单。

    除精确版本外，还要匹配租户、资源类型、配置内容及所有直接依赖。
    """
    if (
        manifest.tenant_id != tenant
        or manifest.state != ReleaseState.PUBLISHED
        or manifest.resource_kind != candidate.resource_kind
        or manifest.resource_key != candidate.resource_key
        or manifest.version != candidate.version
        or manifest.config != candidate.config
        or manifest.dependencies != candidate.dependencies
    ):
        raise DomainError(ErrorCode.VERSION_CONFLICT, "技能发布与登记内容不一致")


def closure(
    key: str, root: SkillRevision, load: Callable[[ResourceRef], SkillRevision]
) -> tuple[SkillRevision, ...]:
    """自根向下核实固定技能版本，返回依赖在前的拓扑序。

    load 负责回读当前权限、资源和发布。按键判环避免通过切换版本递归。
    版本内所有用途与智能体的许可范围都要覆盖其调用方。
    """
    resolved: dict[str, SkillRevision] = {}
    depths: dict[str, int] = {}
    visiting: set[str] = set()
    versions: dict[tuple[str, str], str] = {}

    def visit(name: str, item: SkillRevision) -> int:
        """递归深度和宽度分别有上限，共享依赖只回读一次。

        缓存高度确保从更深路径访问已缓存子图时依然检查深度。
        """
        if len(visiting) >= MAX_SKILL_DEPTH or len(visiting) + len(resolved) >= 128:
            raise DomainError(ErrorCode.PLAN_LIMIT, "技能依赖图超出限制")
        visiting.add(name)
        height = 1
        for dep in item.spec.dependencies():
            identifier = (dep.resource_kind, dep.resource_key)
            if versions.setdefault(identifier, dep.required_version) != dep.required_version:
                raise DomainError(ErrorCode.VERSION_CONFLICT, "依赖版本冲突")
        for ref in item.spec.skill_refs:
            target = ref.resource_key
            if target in visiting:
                raise DomainError(ErrorCode.FLOW_INVALID, "技能依赖形成递归")
            entry = resolved.get(target)
            if entry is None:
                entry = load(ref)
                if str(entry.version) != ref.version or entry.manifest_id is None or entry.disabled:
                    raise DomainError(ErrorCode.NODE_DISABLED, "依赖技能版本不可用")
                depths[target] = visit(target, entry)
                resolved[target] = entry
            if not set(item.spec.purposes) <= set(entry.spec.purposes) or (
                entry.spec.agent_ids
                and (
                    not item.spec.agent_ids
                    or not set(item.spec.agent_ids) <= set(entry.spec.agent_ids)
                )
            ):
                raise DomainError(ErrorCode.DELEGATION_DENIED, "依赖技能范围不足")
            height = max(height, 1 + depths[target])
        if height > MAX_SKILL_DEPTH:
            raise DomainError(ErrorCode.PLAN_LIMIT, "技能依赖过深")
        visiting.remove(name)
        return height

    visit(key, root)
    return tuple(resolved.values())
