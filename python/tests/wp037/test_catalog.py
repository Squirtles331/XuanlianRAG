"""TC-037 四例和 M11-FUNC/EDGE 的本地可执行检查点。

约束：保留逐条正反断言；测试适配器明确合成，不映射成真实 PG/身份轨 PASS。
边界：只有本包测试，无旧包缺陷复跑或门禁变更。
"""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.isolation import MAX_BYTES
from industrial_ai.knowledge.catalog.domain.models import ScopeKind, State
from tests.wp037.support import NOW, harness


@pytest.mark.unit
def test_tc037_pos_complete_local_lifecycle(tmp_path: Path) -> None:
    """TC-037-POS：逐阶段验证扫描与发布前置。

    约束：真实落盘和扫描，无手工改状态。
    边界：本地合成，不证明 PG。
    """
    h = harness(tmp_path)
    version = h.upload()
    assert version.state == State.QUARANTINED
    with pytest.raises(DomainError, match="资料不可读取") as error:
        h.service.read(h.context, version.id)
    assert error.value.code == ErrorCode.SCAN_REQUIRED
    assert error.value.details[0].message == str(h.context.trace_id)
    with pytest.raises(DomainError) as error:
        h.service.publish(h.context, version.id, version.row_version)
    assert error.value.code == ErrorCode.SCAN_REQUIRED
    ready = h.service.scan(h.context, version.id)
    assert ready.state == State.READY and ready.row_version == 2
    assert h.service.read(h.context, version.id) == b"synthetic evidence"
    with pytest.raises(DomainError) as error:
        h.service.publish(h.context, version.id, ready.row_version)
    assert error.value.code == ErrorCode.INDEX_NOT_READY
    h.index.build(ready, b"synthetic evidence")
    published = h.service.publish(h.context, version.id, ready.row_version)
    assert published.state == State.PUBLISHED and published.row_version == 3
    assert h.service.read(h.context, version.id, retrieval=True) == b"synthetic evidence"


@pytest.mark.contract
@pytest.mark.parametrize("kind", list(ScopeKind))
def test_m11_func_scope_metadata_and_explicit_authorization(
    tmp_path: Path, kind: ScopeKind
) -> None:
    """M11-FUNC：验证全部空间类型与原件元数据。

    约束：公共/个人/Agent 类型都不能隐式授权。
    边界：只证明内部模型，不声明公共 API 已冻结。
    """
    h = harness(tmp_path, kind)
    version = h.published()
    assert version.sha256 == hashlib.sha256(b"synthetic evidence").hexdigest()
    assert version.source_ref == "synthetic:fixture" and version.owner_id == h.context.actor_id
    assert version.classification == 3 and version.retention_until == NOW + timedelta(days=1)
    assert version.version == 1 and version.trace_id == h.context.trace_id
    stranger = h.context.model_copy(update={"actor_id": uuid4()})
    with pytest.raises(DomainError) as error:
        h.service.read(stranger, version.id)
    assert error.value.code == ErrorCode.ACL_DENIED


@pytest.mark.security
@pytest.mark.parametrize("field", ["tenant_id", "project_id", "actor_id"])
def test_tc037_security_wrong_scope_hidden(tmp_path: Path, field: str) -> None:
    """TC-037-SECURITY-1：错误租户/项目/主体不可读取。

    约束：所有拒绝无正文和原件名称。
    边界：主体为合成 UUID。
    """
    h = harness(tmp_path)
    version = h.published()
    wrong = h.context.model_copy(update={field: uuid4()})
    with pytest.raises(DomainError) as error:
        h.service.read(wrong, version.id, retrieval=True)
    assert error.value.code == ErrorCode.ACL_DENIED
    assert version.filename not in str(error.value)
    assert "synthetic evidence" not in str(error.value)


@pytest.mark.security
@pytest.mark.parametrize(
    "name",
    [
        "../bad.txt",
        "a/b.txt",
        "a\\b.txt",
        "C:bad.txt",
        "CON.txt",
        "NUL.txt",
        "LPT1.txt",
        "bad.txt.",
        "bad\x00.txt",
        "bad\u202etxt.txt",
    ],
)
def test_tc037_neg_paths_never_written(tmp_path: Path, name: str) -> None:
    """TC-037-NEG：恶意路径在写入前拒绝。

    约束：包括 Windows 设备名和双向控制字符。
    边界：不创建攻击目标文件。
    """
    h = harness(tmp_path)
    with pytest.raises(DomainError) as error:
        h.upload(filename=name)
    assert error.value.code == ErrorCode.DOC_UNSUPPORTED
    assert not h.repository.state.versions
    assert not list(h.objects.root.rglob("*"))


@pytest.mark.security
@pytest.mark.parametrize(
    "content,code",
    [
        (b"PK\x03\x04archive", ErrorCode.DOC_UNSUPPORTED),
        (b"\x1f\x8bcompressed", ErrorCode.DOC_UNSUPPORTED),
        (b"MZexecutable", ErrorCode.DOC_UNSUPPORTED),
        (b"%PDF-document", ErrorCode.DOC_UNSUPPORTED),
        (b"bad\xff", ErrorCode.DOC_CORRUPT),
        (b"bad\x00text", ErrorCode.DOC_CORRUPT),
        (b"   ", ErrorCode.DOC_CORRUPT),
        (b"<script>alert(1)</script>", ErrorCode.DATA_RESTRICTED),
        (b"https://synthetic.invalid/reference", ErrorCode.DATA_RESTRICTED),
        (b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE", ErrorCode.DATA_RESTRICTED),
    ],
)
def test_tc037_security_content_failure_recorded(
    tmp_path: Path, content: bytes, code: ErrorCode
) -> None:
    """TC-037-SECURITY-1：伪装内容和恶意压缩留在隔离区。

    约束：扫描实际读取字节，失败记录必须提交。
    边界：未解压/执行任意内容。
    """
    h = harness(tmp_path)
    version = h.upload(content)
    with pytest.raises(DomainError) as error:
        h.service.scan(h.context, version.id)
    assert error.value.code == code
    failed = h.repository.state.versions[version.id]
    assert failed.state == State.FAILED and failed.failure_code == code.value
    for read in [False, True]:
        with pytest.raises(DomainError) as error:
            h.service.read(h.context, version.id, retrieval=read)
        assert error.value.code == ErrorCode.SCAN_REQUIRED


@pytest.mark.unit
@pytest.mark.parametrize("content", [b"", b"x" * (MAX_BYTES + 1)])
def test_tc037_neg_size_limits(tmp_path: Path, content: bytes) -> None:
    """TC-037-NEG：空和超限上传拒绝。

    约束：在对象写入前判定。
    边界：不降低大小断言。
    """
    h = harness(tmp_path)
    with pytest.raises(DomainError) as error:
        h.upload(content)
    assert error.value.code == ErrorCode.DOC_LIMIT
    assert not h.repository.state.versions


@pytest.mark.contract
def test_m11_func_duplicate_command_and_conflicting_replay(tmp_path: Path) -> None:
    """M11-FUNC：幂等摘要绑定所有元数据和正文。

    约束：重放不重复写文件、版本或上传事件。
    边界：同键改变正文/来源均明确冲突。
    """
    h = harness(tmp_path)
    command = h.command()
    original = h.service.upload(h.context, h.space.id, command, b"one")
    assert h.service.upload(h.context, h.space.id, command, b"one") == original
    for changed, content in [
        (command, b"two"),
        (command.model_copy(update={"source_ref": "synthetic:other"}), b"one"),
    ]:
        with pytest.raises(DomainError) as error:
            h.service.upload(h.context, h.space.id, changed, content)
        assert error.value.code == ErrorCode.VERSION_CONFLICT
    assert len(h.repository.state.versions) == 1
    assert len(list((h.objects.root / h.context.tenant_id.hex).iterdir())) == 1


@pytest.mark.security
def test_m11_edge_failed_new_version_preserves_old(tmp_path: Path) -> None:
    """M11-EDGE：新版本扫描失败仍可读旧合法版本。

    约束：原版本的 hash、来源、状态不改。
    边界：不回退撤权或恢复终态。
    """
    h = harness(tmp_path)
    old = h.published()
    new = h.upload(b"PKbad archive", document_id=old.document_id, expected_version=1)
    assert new.version == 2 and new.blob_id != old.blob_id
    with pytest.raises(DomainError):
        h.service.scan(h.context, new.id)
    assert h.service.read(h.context, old.id, retrieval=True) == b"synthetic evidence"
    assert h.repository.state.versions[old.id] == old


@pytest.mark.security
@pytest.mark.parametrize("delete", [False, True])
def test_m11_edge_terminal_tombstone_blocks_residual_index_and_replay(
    tmp_path: Path, delete: bool
) -> None:
    """M11-EDGE：撤销/删除全部版本及重放均拒绝。

    约束：故意保留索引残留证明读取活检有效。
    边界：不做真实对象永久删除。
    """
    h = harness(tmp_path)
    old = h.published()
    new = h.published(b"second", document_id=old.document_id, expected_version=1)
    h.service.invalidate(h.context, old.id, delete=delete)
    for version in [old, new]:
        assert (h.index.root / version.id.hex).exists()
        with pytest.raises(DomainError) as error:
            h.service.read(h.context, version.id, retrieval=True)
        assert error.value.code == ErrorCode.REVOKED
        with pytest.raises(DomainError):
            h.service.scan(h.context, version.id)
    with pytest.raises(DomainError) as error:
        h.upload(document_id=old.document_id, expected_version=2)
    assert error.value.code == ErrorCode.REVOKED
    h.service.invalidate(h.context, old.id, delete=delete)
    assert len(h.repository.state.versions) == 2


@pytest.mark.security
def test_m11_edge_permission_revoked_without_document_change(tmp_path: Path) -> None:
    """M11-EDGE：主体撤权不依赖索引或文档状态变化。

    约束：下一次读取必须重新询问权限端口。
    边界：仅合成撤权，不声称真实身份联调。
    """
    h = harness(tmp_path)
    version = h.published()
    h.authority.denied_versions.add(version.id)
    with pytest.raises(DomainError) as error:
        h.service.read(h.context, version.id, retrieval=True)
    assert error.value.code == ErrorCode.ACL_DENIED
    assert h.repository.state.versions[version.id].state == State.PUBLISHED


@pytest.mark.integration
def test_tc037_integration_local_disk_tenant_isolation_and_missing_blob(tmp_path: Path) -> None:
    """TC-037-INTEGRATION-2 局部：真实磁盘对象与目录组件集成。

    约束：同名同内容跨租户无共享引用；删去原件必须拒绝。
    边界：PG/M01/M15 适配未接入，完整 Case 保持 BLOCKED。
    """
    first, second = harness(tmp_path / "one"), harness(tmp_path / "two")
    a, b = first.published(), second.published()
    assert a.sha256 == b.sha256 and a.id != b.id and a.blob_id != b.blob_id
    assert a.tenant_id != b.tenant_id
    missing = first.objects.root / a.tenant_id.hex / a.blob_id.hex
    missing.unlink()
    with pytest.raises(DomainError) as error:
        first.service.read(first.context, a.id, retrieval=True)
    assert error.value.code == ErrorCode.DOC_CORRUPT
    assert second.service.read(second.context, b.id) == b"synthetic evidence"


@pytest.mark.integration
def test_tc037_integration_local_inventory_damage(tmp_path: Path) -> None:
    """TC-037-INTEGRATION-2 局部：实际损坏索引清单阻断正文。

    约束：不通过布尔模拟替代文件故障。
    边界：不证明真实向量索引可用性。
    """
    h = harness(tmp_path)
    version = h.published()
    (h.index.root / version.id.hex).write_text("corrupt", encoding="utf8")
    with pytest.raises(DomainError) as error:
        h.service.read(h.context, version.id, retrieval=True)
    assert error.value.code == ErrorCode.INDEX_NOT_READY


@pytest.mark.unit
def test_tc037_neg_commit_failure_orphan_never_visible(tmp_path: Path) -> None:
    """TC-037-NEG：元数据提交失败遗留对象仍不可见。

    约束：失败原样抛出，未登记目录版本/幂等收据。
    边界：内存事务故障注入不代替 PG 真实故障测试。
    """
    h = harness(tmp_path)
    h.repository.fail_commit = True
    with pytest.raises(DomainError) as error:
        h.upload()
    assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert not h.repository.state.versions and not h.repository.state.commands
    assert len(list((h.objects.root / h.context.tenant_id.hex).iterdir())) == 1


@pytest.mark.unit
def test_tc037_neg_concurrent_same_command_one_version(tmp_path: Path) -> None:
    """TC-037-NEG：并发相同命令只登记一次。

    约束：真实线程并发，所有返回 ID 相同。
    边界：测试仓储仅证明单进程事务端口假设。
    """
    h = harness(tmp_path)
    command = h.command()
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [
            executor.submit(h.service.upload, h.context, h.space.id, command, b"same")
            for _ in range(8)
        ]
        ids = {f.result(timeout=5).id for f in futures}
    assert len(ids) == 1 and len(h.repository.state.versions) == 1


@pytest.mark.contract
def test_m11_func_reference_is_original_and_live_checked(tmp_path: Path) -> None:
    """M11-FUNC：共享链接固定原版且双方权限活检。

    约束：新版本发布后链接仍指原版。
    边界：同租户同项目，跨租户共享无隐式许可。
    """
    h = harness(tmp_path)
    old = h.published()
    target = h.space.model_copy(update={"id": uuid4()})
    h.authority.allow(h.context, target)
    h.service.create_space(h.context, target)
    binding = h.service.bind(h.context, old.id, target.id)
    assert h.service.bind(h.context, old.id, target.id) == binding
    h.published(b"new content", document_id=old.document_id, expected_version=1)
    assert h.service.read_binding(h.context, binding.id) == b"synthetic evidence"
    h.authority.grants.remove((h.context.tenant_id, h.context.actor_id, target.id, "read"))
    with pytest.raises(DomainError) as error:
        h.service.read_binding(h.context, binding.id)
    assert error.value.code == ErrorCode.ACL_DENIED


@pytest.mark.unit
def test_tc037_neg_retention_cancel_and_stale_cas(tmp_path: Path) -> None:
    """TC-037-NEG：保留边界、取消与陈旧发布 CAS。

    约束：取消版本保持不可读，旧 CAS 不得推进状态。
    边界：不重试已取消版本。
    """
    h = harness(tmp_path)
    with pytest.raises(DomainError) as error:
        h.upload(retention_until=NOW + timedelta(days=4))
    assert error.value.code == ErrorCode.DOC_LIMIT
    version = h.upload()
    h.service.cancel(h.context, version.id)
    assert h.repository.state.versions[version.id].state == State.FAILED
    with pytest.raises(DomainError):
        h.service.scan(h.context, version.id)
    next_version = h.upload(document_id=version.document_id, expected_version=1)
    ready = h.service.scan(h.context, next_version.id)
    h.index.build(ready, b"synthetic evidence")
    with pytest.raises(DomainError) as error:
        h.service.publish(h.context, ready.id, 1)
    assert error.value.code == ErrorCode.VERSION_CONFLICT


@pytest.mark.security
def test_tc037_security_second_check_blocks_midread_revocation(tmp_path: Path) -> None:
    """TC-037-SECURITY-1：读取前后第二次活检拒绝撤权。

    约束：合成权限端口在第二次检查拒绝。
    边界：证明调用位置，不冒充生产并发撤权原子性。
    """
    h = harness(tmp_path)
    version = h.published()
    h.authority.deny_at = len(h.authority.calls) + 2
    with pytest.raises(DomainError) as error:
        h.service.read(h.context, version.id)
    assert error.value.code == ErrorCode.ACL_DENIED


@pytest.mark.unit
def test_tc037_neg_authority_outage_fails_closed(tmp_path: Path) -> None:
    """TC-037-NEG：权限依赖故障无成功回退。

    约束：不使用以前的授权或正文缓存。
    边界：无自动重试。
    """
    h = harness(tmp_path)
    version = h.published()
    h.authority.available = False
    calls = len(h.authority.calls)
    with pytest.raises(DomainError) as error:
        h.service.read(h.context, version.id)
    assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert len(h.authority.calls) == calls + 1


@pytest.mark.contract
def test_m11_func_models_reject_extra_and_invalid_scope(tmp_path: Path) -> None:
    """M11-FUNC：模型严格字段和范围约束。

    约束：不接受自报扫描通过或缺项目的空间。
    边界：只检查模块内部模型。
    """
    h = harness(tmp_path)
    with pytest.raises(ValidationError):
        h.command(scanned=True)
    with pytest.raises(ValidationError):
        type(h.space).model_validate(h.space.model_dump() | {"project_id": None})
    with pytest.raises(ValidationError):
        h.command(classification=True)
