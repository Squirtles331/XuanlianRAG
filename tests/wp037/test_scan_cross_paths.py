"""S7 扫描准入与绑定、状态、权限、回滚和并发的交叉回归。

约束：只用本工单合成对象；不改变原 112 项断言或公共契约。
边界：线程与内存事务不替代真实 PG/M01/M04/M15 轨。
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import (
    Context,
    DocumentVersion,
    KnowledgeSpace,
    State,
)
from industrial_ai.knowledge.catalog.domain.precheck import BINARY_TYPES
from industrial_ai.knowledge.catalog.domain.scan_result import TEXT_POLICY, ScanResult
from tests.wp037.binary_support import binary_harness, envelope
from tests.wp037.support import NOW, harness


@pytest.mark.integration
def test_s7_binary_candidate_preserves_old_binding(tmp_path: Path) -> None:
    """S7：二进制新版隔离/取消不替换已发布原版绑定。

    约束：链接始终引用旧原版；文档撤销后两版本及残留链接均拒绝。
    边界：旧版本走实际本地文本扫描链，不手造成功状态。
    """
    h = binary_harness(tmp_path)
    old = h.published()
    binding = h.service.bind(h.context, old.id, h.space.id)
    new = h.upload(
        envelope("pdf"),
        filename="fixture.pdf",
        media_type="application/pdf",
        document_id=old.document_id,
        expected_version=1,
    )
    with pytest.raises(DomainError) as error:
        h.service.bind(h.context, new.id, h.space.id)
    assert error.value.code == ErrorCode.INDEX_NOT_READY
    with pytest.raises(DomainError):
        h.service.scan(h.context, new.id)
    h.service.cancel(h.context, new.id)
    assert h.service.read_binding(h.context, binding.id) == b"synthetic evidence"
    assert h.repository.state.versions[new.id].state == State.FAILED
    h.service.invalidate(h.context, old.id, delete=True)
    with pytest.raises(DomainError) as error:
        h.service.read_binding(h.context, binding.id)
    assert error.value.code == ErrorCode.REVOKED
    assert all(v.state == State.DELETED for v in h.repository.state.versions.values())


@pytest.mark.security
@pytest.mark.parametrize("kind", ["pdf", "docx", "xlsx"])
def test_s7_corrupt_ready_flag_cannot_release_binary(tmp_path: Path, kind: str) -> None:
    """S7：错误仓储状态和手填政策不能给二进制读取/发布资格。

    约束：明确故障注入 READY/PUBLISHED，所有数据路径仍拒绝。
    边界：不将注入记录当作合法扫描或生产适配行为。
    """
    h = binary_harness(tmp_path)
    content = envelope(kind)
    version = h.upload(content, filename="fixture." + kind, media_type=BINARY_TYPES["." + kind])
    corrupt = version.model_copy(update={"state": State.READY, "scanner_revision": TEXT_POLICY})
    h.repository.state.versions[version.id] = corrupt
    for operation in [
        lambda: h.service.read(h.context, version.id),
        lambda: h.service.publish(h.context, version.id, corrupt.row_version),
    ]:
        with pytest.raises(DomainError) as error:
            operation()
        assert error.value.code == ErrorCode.SCAN_REQUIRED
    generation = h.index.build(corrupt, content)
    h.repository.state.versions[version.id] = corrupt.model_copy(
        update={"state": State.PUBLISHED, "generation_id": generation.id}
    )
    with pytest.raises(DomainError) as error:
        h.service.bind(h.context, version.id, h.space.id)
    assert error.value.code == ErrorCode.SCAN_REQUIRED
    assert not h.repository.state.bindings


@pytest.mark.security
@pytest.mark.parametrize("scope", ["tenant_id", "project_id"])
def test_s7_precheck_never_grants_cross_scope(tmp_path: Path, scope: str) -> None:
    """S7：元信息合格不能覆盖当前租户/项目权限边界。

    约束：扫描、读取、绑定均先拒绝错误范围。
    边界：没有访问真实身份或更改权限策略。
    """
    h = binary_harness(tmp_path)
    version = h.upload(envelope("pdf"), filename="fixture.pdf", media_type="application/pdf")
    other = h.context.model_copy(update={scope: uuid4()})
    for operation in [
        lambda: h.service.scan(other, version.id),
        lambda: h.service.read(other, version.id),
        lambda: h.service.bind(other, version.id, h.space.id),
    ]:
        with pytest.raises(DomainError) as error:
            operation()
        assert error.value.code == ErrorCode.ACL_DENIED
    assert h.repository.state.versions[version.id].state == State.QUARANTINED


@pytest.mark.security
def test_s7_precheck_cannot_masquerade_as_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S7：预检记录类型不可作为可信扫描结果消费。

    约束：即使故障端口返回真实预检记录也保留隔离。
    边界：仅测试注入；正常对象端口对二进制返回 None。
    """
    h = binary_harness(tmp_path)
    version = h.upload(envelope("pdf"), filename="fixture.pdf", media_type="application/pdf")
    precheck = h.objects.precheck(version)
    monkeypatch.setattr(h.objects, "scan_result", lambda version, now: precheck)
    with pytest.raises(DomainError) as error:
        h.service.scan(h.context, version.id)
    assert error.value.code == ErrorCode.SCAN_REQUIRED
    assert h.repository.state.versions[version.id] == version


@pytest.mark.security
@pytest.mark.parametrize("change", ["expiry", "permission"])
def test_s7_final_authorization_and_result_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """S7：最后一次授权期间结果过期或权限撤回均不能 READY。

    约束：不可仅检查扫描开始时刻；结果有效性和当前授权都必须成立。
    边界：合成时钟/权限演练不等于 M01 提交栅栏。
    """
    h = harness(tmp_path)
    version = h.upload()
    original = h.authority.require
    calls = 0

    def changing(
        context: Context,
        space: KnowledgeSpace,
        action: str,
        version: DocumentVersion | None,
        now: datetime,
    ) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            if change == "expiry":
                h.service._clock = lambda: NOW + timedelta(seconds=31)
            else:
                h.authority.denied_versions.add(version.id if version else uuid4())
        original(context, space, action, version, now)

    monkeypatch.setattr(h.authority, "require", changing)
    with pytest.raises(DomainError) as error:
        h.service.scan(h.context, version.id)
    assert error.value.code == (
        ErrorCode.SCAN_REQUIRED if change == "expiry" else ErrorCode.ACL_DENIED
    )
    assert h.repository.state.versions[version.id].state != State.READY
    assert not any(e[3] == "READY" for e in h.repository.state.events)


@pytest.mark.contract
def test_s7_binary_idempotency_and_scan_commit_rollback(tmp_path: Path) -> None:
    """S7：二进制准入幂等，文本扫描提交失败不留成功状态。

    约束：不同字节同键拒绝；回滚后重新执行仍只产生一次 READY 事件。
    边界：仓储提交故障注入，无真实 PG 事务声明。
    """
    h = binary_harness(tmp_path)
    command = h.command(filename="fixture.pdf", media_type="application/pdf")
    content = envelope("pdf")
    binary = h.service.upload(h.context, h.space.id, command, content)
    assert h.service.upload(h.context, h.space.id, command, content) == binary
    with pytest.raises(DomainError) as error:
        h.service.upload(h.context, h.space.id, command, content.replace(b"metadata", b"METADATA"))
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    text = h.upload()
    before = list(h.repository.state.events)
    h.repository.fail_commit = True
    with pytest.raises(DomainError) as error:
        h.service.scan(h.context, text.id)
    assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert h.repository.state.versions[text.id] == text
    assert h.repository.state.events == before
    h.repository.fail_commit = False
    assert h.service.scan(h.context, text.id).state == State.READY
    assert sum(e[3] == "READY" for e in h.repository.state.events) == 1


@pytest.mark.integration
def test_s7_scan_then_revoke_linearization(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """S7：扫描持事务与撤销竞争，撤销提交后禁止迟到重放。

    约束：真实双线程、明确等待上限；仅扫描先提交时允许一次 READY 事件。
    边界：本地串行测试仓储，不声称 PG 多连接线性化已验证。
    """
    h = harness(tmp_path)
    version = h.upload()
    entered, release = Event(), Event()
    original = h.objects.scan_result

    def waiting(version: DocumentVersion, now: datetime) -> ScanResult | None:
        result = original(version, now)
        entered.set()
        assert release.wait(5)
        return result

    monkeypatch.setattr(h.objects, "scan_result", waiting)
    with ThreadPoolExecutor(max_workers=2) as pool:
        scanning = pool.submit(h.service.scan, h.context, version.id)
        assert entered.wait(5)
        revoking = pool.submit(h.service.invalidate, h.context, version.id)
        release.set()
        assert scanning.result(timeout=5).state == State.READY
        revoking.result(timeout=5)
    assert h.repository.state.versions[version.id].state == State.REVOKED
    for operation in [
        lambda: h.service.scan(h.context, version.id),
        lambda: h.service.read(h.context, version.id),
    ]:
        with pytest.raises(DomainError) as error:
            operation()
        assert error.value.code == ErrorCode.REVOKED
