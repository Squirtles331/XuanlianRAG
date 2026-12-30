"""S8/S9 复用已有端口的连续合成版本轨迹。

约束：真实临时磁盘清单写入故障，不新增生产状态/构建或重试合同。
边界：本地清单不是 M15 索引；内存仓储与合成权限不证明 PG/M01。
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import Binding, DocumentVersion, State, Upload
from tests.wp037.support import Harness, harness


@dataclass
class VersionTrail:
    """从实际测试仓储快照记录事件与版本，不补写预期成功结果。

    约束：仅记录随机合成 ID、状态、摘要和计数，不输出正文。
    边界：证据只用于本机组件轨，不是正式业务审计。
    """

    root: Path
    snapshots: list[dict[str, object]] = field(default_factory=list)
    faults: list[dict[str, object]] = field(default_factory=list)

    def record(self, name: str, h: Harness) -> None:
        """记录当前事务已提交的状态及真实对象计数。

        约束：从存量状态读取，不根据预期填充状态。
        边界：不递归访问任何工作区外文件。
        """
        state = h.repository.state
        self.snapshots.append(
            {
                "step": name,
                "versions": [v.model_dump(mode="json") for v in state.versions.values()],
                "bindings": [b.model_dump(mode="json") for b in state.bindings.values()],
                "commands": [
                    {"scope": [str(x) for x in key], "digest": value[0], "version": str(value[1])}
                    for key, value in state.commands.items()
                ],
                "events": [[str(x) for x in event] for event in state.events],
                "tombstones": [
                    {"scope": [str(x) for x in key], "at": value.isoformat()}
                    for key, value in state.tombstones.items()
                ],
                "object_count": len(list((h.objects.root / h.context.tenant_id.hex).iterdir())),
                "authority_call_count": len(h.authority.calls),
                "observed_faults": list(self.faults),
            }
        )

    def save(self) -> None:
        """保存可复核的原始轨迹快照。

        约束：每测试独立临时路径，不覆盖前批证据。
        边界：本机合成来源标识不作为生产来源认证。
        """
        path = self.root / "trajectory.json"
        path.write_text(json.dumps(self.snapshots, ensure_ascii=False, indent=2), encoding="utf8")
        print(f"synthetic trajectory: {path}")


@dataclass
class VersionFlow:
    """携带连续轨迹中的真实组件结果供后续组合检查。

    约束：三个版本均通过原服务创建，没有注入 READY/PUBLISHED。
    边界：只有测试清单适配负责合成代次，未调用真实索引。
    """

    h: Harness
    trail: VersionTrail
    commands: tuple[Upload, Upload, Upload]
    versions: tuple[DocumentVersion, DocumentVersion, DocumentVersion]
    binding: Binding


def evolve_versions(root: Path) -> VersionFlow:
    """串联 v1 合法共享、v2 清单写失败/同请求恢复及 v3 替换。

    约束：原请求重放只查原结果；重建通过现有测试端口显式执行，不增加业务自动重试。
    边界：构建失败时 v2 保持 READY，本包无索引构建失败写状态端口，不伪造 FAILED。
    """
    h = harness(root)
    trail = VersionTrail(root)
    commands = [h.command()]
    first = h.service.upload(h.context, h.space.id, commands[0], b"version one")
    first = h.service.scan(h.context, first.id)
    h.index.build(first, b"version one")
    first = h.service.publish(h.context, first.id, first.row_version)
    target = h.space.model_copy(update={"id": uuid4()})
    h.authority.allow(h.context, target)
    h.service.create_space(h.context, target)
    binding = h.service.bind(h.context, first.id, target.id)
    trail.record("v1_published_explicit_same_project_binding", h)

    commands.append(h.command(document_id=first.document_id, expected_version=1))
    second = h.service.upload(h.context, h.space.id, commands[1], b"version two")
    second = h.service.scan(h.context, second.id)
    blocker = h.index.root / second.id.hex
    blocker.mkdir()
    with pytest.raises(OSError) as write_error:
        h.index.build(second, b"version two")
    trail.faults.append(
        {
            "operation": "local_manifest_build",
            "type": type(write_error.value).__name__,
            "errno": write_error.value.errno,
            "message": str(write_error.value),
        }
    )
    before = list(h.repository.state.events)
    with pytest.raises(DomainError) as error:
        h.service.publish(h.context, second.id, second.row_version)
    assert error.value.code == ErrorCode.INDEX_NOT_READY
    trail.faults.append(
        {
            "operation": "publish_after_manifest_failure",
            "type": type(error.value).__name__,
            "code": error.value.code.value,
            "message": error.value.message,
        }
    )
    assert h.repository.state.events == before
    assert h.repository.state.versions[first.id] == first
    assert h.repository.state.versions[second.id] == second
    assert second.state == State.READY and second.generation_id is None
    assert h.service.read_binding(h.context, binding.id) == b"version one"
    trail.record("v2_real_manifest_write_failed_publish_denied_v1_still_bound", h)

    before = list(h.repository.state.events)
    assert h.service.upload(h.context, h.space.id, commands[1], b"version two") == second
    assert h.repository.state.events == before
    assert len(h.repository.state.versions) == 2
    trail.record("same_upload_request_replay_returns_v2_without_rebuild", h)
    blocker.rmdir()  # 仅移除本函数刚创建的确定归属空夹具目录。
    h.index.build(second, b"version two")
    second = h.service.publish(h.context, second.id, second.row_version)
    assert h.service.read(h.context, second.id, retrieval=True) == b"version two"
    assert h.service.read_binding(h.context, binding.id) == b"version one"
    trail.record("v2_explicit_local_build_retry_succeeds_v1_binding_unchanged", h)

    commands.append(h.command(document_id=first.document_id, expected_version=2))
    third = h.service.upload(h.context, h.space.id, commands[2], b"version three")
    third = h.service.scan(h.context, third.id)
    h.index.build(third, b"version three")
    third = h.service.publish(h.context, third.id, third.row_version)
    assert [v.version for v in (first, second, third)] == [1, 2, 3]
    assert len({v.blob_id for v in (first, second, third)}) == 3
    assert h.repository.state.bindings[binding.id] == binding
    assert h.service.read_binding(h.context, binding.id) == b"version one"
    trail.record("v3_published_v1_original_reference_retained", h)
    return VersionFlow(
        h, trail, (commands[0], commands[1], commands[2]), (first, second, third), binding
    )
