"""S5 扫描结果与隔离版本绑定的本地合成测试。

约束：结果篡改只通过测试注入，不增加业务提交扫描结果入口。
边界：测试不执行外部文件或真实病毒扫描。
"""

from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import DocumentVersion, State
from industrial_ai.knowledge.catalog.domain.scan_result import ScanResult
from tests.wp037.support import NOW, harness


@pytest.mark.security
@pytest.mark.parametrize(
    "field",
    [
        "tenant_id",
        "space_id",
        "document_id",
        "id",
        "blob_id",
        "source_ref",
        "sha256",
        "size",
        "version",
        "row_version",
        "filename",
        "media_type",
        "owner_id",
        "classification",
    ],
)
def test_s5_scan_subject_exact_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    """S5：每个身份、来源、内容及代次字段独立篡改都拒绝。

    约束：保持原版本隔离且无扫描成功事件。
    边界：注入模拟不可信端口返回，不修改产品 DTO。
    """
    h = harness(tmp_path)
    version = h.upload()
    receipt = h.objects.scan_result(version, NOW)
    assert receipt is not None
    original = getattr(version, field)
    value = (
        original + 1
        if type(original) is int
        else "changed"
        if isinstance(original, str)
        else uuid4()
    )
    altered = version.model_copy(update={field: value})
    wrong = replace(receipt, subject=altered.model_dump_json())
    monkeypatch.setattr(h.objects, "scan_result", lambda version, now: wrong)
    before = list(h.repository.state.events)
    with pytest.raises(DomainError) as error:
        h.service.scan(h.context, version.id)
    assert error.value.code == ErrorCode.SCAN_REQUIRED
    assert h.repository.state.versions[version.id] == version
    assert h.repository.state.events == before


@pytest.mark.security
@pytest.mark.parametrize(
    "fault", ["missing", "expired", "future", "naive", "policy", "failed", "long"]
)
def test_s5_untrusted_result_stays_quarantined(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    """S5：无可信通过、过期、未知政策和异常时间保持隔离。

    约束：禁止把预检或旧结果解释为新的扫描通过。
    边界：使用实际文本扫描产生原始结果后注入变体。
    """
    h = harness(tmp_path)
    version = h.upload()
    receipt = h.objects.scan_result(version, NOW)
    assert receipt is not None
    variants: dict[str, ScanResult | None] = {
        "missing": None,
        "expired": replace(receipt, expires_at=NOW),
        "future": replace(receipt, completed_at=NOW + timedelta(seconds=1)),
        "naive": replace(receipt, started_at=NOW.replace(tzinfo=None)),
        "policy": replace(receipt, policy_revision="unapproved"),
        "failed": replace(receipt, passed=False),
        "long": replace(receipt, expires_at=NOW + timedelta(days=1)),
    }
    monkeypatch.setattr(h.objects, "scan_result", lambda version, now: variants[fault])
    with pytest.raises(DomainError) as error:
        h.service.scan(h.context, version.id)
    assert error.value.code == ErrorCode.SCAN_REQUIRED
    assert h.repository.state.versions[version.id] == version


@pytest.mark.unit
@pytest.mark.parametrize("code", [ErrorCode.DEPENDENCY_UNAVAILABLE, ErrorCode.DEADLINE_EXCEEDED])
def test_s5_unavailable_scan_no_status_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: ErrorCode
) -> None:
    """S5：扫描依赖故障保持原隔离状态。

    约束：不以失败重试或缓存通过自动推进。
    边界：故障注入独立于真实扫描服务轨。
    """
    h = harness(tmp_path)
    version = h.upload()

    def unavailable(version: DocumentVersion, now: datetime) -> None:
        raise DomainError(code, "synthetic scanner outage")

    monkeypatch.setattr(h.objects, "scan_result", unavailable)
    with pytest.raises(DomainError) as error:
        h.service.scan(h.context, version.id)
    assert error.value.code == code
    assert h.repository.state.versions[version.id] == version


@pytest.mark.integration
def test_s5_scan_result_rechecks_real_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S5：扫描返回后实际原件被修改，提交不能成功。

    约束：对账以真实字节为准，结果元数据不能覆盖损坏。
    边界：仅修改本测试的临时合成原件。
    """
    h = harness(tmp_path)
    version = h.upload()
    original = h.objects.scan_result

    def corrupt(version: DocumentVersion, now: datetime) -> ScanResult | None:
        receipt = original(version, now)
        (h.objects.root / version.tenant_id.hex / version.blob_id.hex).write_bytes(b"changed")
        return receipt

    monkeypatch.setattr(h.objects, "scan_result", corrupt)
    with pytest.raises(DomainError) as error:
        h.service.scan(h.context, version.id)
    assert error.value.code == ErrorCode.DOC_CORRUPT
    assert h.repository.state.versions[version.id].state == State.FAILED


@pytest.mark.security
def test_s5_duplicate_and_late_result_no_revival(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S5：重复和撤销后迟到结果不能新增通过事件或复活。

    约束：状态和当前授权先于端口结果消费。
    边界：没有业务接收任意结果对象的 API。
    """
    h = harness(tmp_path)
    version = h.upload()
    receipt = h.objects.scan_result(version, NOW)
    monkeypatch.setattr(h.objects, "scan_result", lambda version, now: receipt)
    ready = h.service.scan(h.context, version.id)
    assert ready.state == State.READY
    with pytest.raises(DomainError) as error:
        h.service.scan(h.context, version.id)
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    assert sum(e[3] == "READY" for e in h.repository.state.events) == 1
    h.service.invalidate(h.context, version.id)
    with pytest.raises(DomainError) as error:
        h.service.scan(h.context, version.id)
    assert error.value.code == ErrorCode.REVOKED
    assert h.repository.state.versions[version.id].state == State.REVOKED
