"""TC-037-POS 和 TC-037-NEG 的独立离线合同。

使用虚构租户、文件、原版、扫描与代际回执。清晰区分策略断言与实库集成证据。
"""

import hashlib
from uuid import UUID, uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.contracts import GenerationRef, Original, ScanReceipt, State
from industrial_ai.knowledge.catalog.policy import (
    require_readable,
    verified_generation,
    verified_scan,
)
from industrial_ai.knowledge.catalog.scanning import validate_upload
from industrial_ai.platform.security.contracts import DataLevel

pytestmark = pytest.mark.unit
LEVEL = DataLevel.D2_INTERNAL


@pytest.fixture
def receipts():
    """合成回执各自绑定完整原件。

    标识随机生成，不代表任何企业批准或生产发布。
    """
    data = b"sample"
    validate_upload("data.txt", "text/plain", data)
    original = Original(
        tenant_id=uuid4(),
        project_id=uuid4(),
        space_id=uuid4(),
        document_id=uuid4(),
        version_id=uuid4(),
        digest=hashlib.sha256(data).hexdigest(),
    )
    scan = ScanReceipt(original=original, receipt_id=uuid4(), clean=True, classification=LEVEL)
    gen = GenerationRef(
        original=original,
        classification=LEVEL,
        generation_id=uuid4(),
        approval_id=uuid4(),
        built=True,
        verified=True,
        approved=True,
    )
    return original, scan, gen


def test_tc037_positive_release_and_pinned_link(receipts):
    """扫描通过的原件可以进入处理，核验索引和批准后可按精确代际访问。

    发布前访问原件与检索时访问已发布版本是两个独立条件。
    """
    original, scan, gen = receipts
    assert verified_scan(original, scan) == scan
    require_readable(State.READY, scan.classification, None, None)
    assert verified_generation(original, LEVEL, gen, None, None) == gen
    assert verified_generation(original, LEVEL, gen, gen.generation_id, gen.approval_id) == gen
    require_readable(State.PUBLISHED, LEVEL, gen.generation_id, gen.generation_id)


@pytest.mark.parametrize(
    "field", ["tenant_id", "project_id", "space_id", "document_id", "version_id", "digest"]
)
def test_different_original_never_reuses_receipts(receipts, field):
    """逐项置换租户、项目和版本引用。

    同名同内容也不得使用外部安全回执。
    """
    original, scan, gen = receipts
    changed = original.model_copy(update={field: "0" * 64 if field == "digest" else uuid4()})
    with pytest.raises(DomainError) as exc:
        verified_scan(changed, scan)
    assert exc.value.code == ErrorCode.SCAN_REQUIRED
    with pytest.raises(DomainError) as exc:
        verified_generation(changed, LEVEL, gen, None, None)
    assert exc.value.code == ErrorCode.INDEX_NOT_READY


@pytest.mark.parametrize(
    ("state", "level", "requested", "code"),
    [
        (State.QUARANTINED, None, None, ErrorCode.SCAN_REQUIRED),
        (State.READY, None, None, ErrorCode.SCAN_REQUIRED),
        (State.READY, LEVEL, uuid4(), ErrorCode.ACL_DENIED),
        (State.REVOKED, LEVEL, None, ErrorCode.ACL_DENIED),
        (State.DELETED, LEVEL, None, ErrorCode.ACL_DENIED),
        (State.PUBLISHED, LEVEL, uuid4(), ErrorCode.ACL_DENIED),
        (State.READY, DataLevel.D4_PROHIBITED, None, ErrorCode.DATA_RESTRICTED),
    ],
)
def test_negative_read_states(state, level, requested, code):
    """未扫描、未分类、缺少目标代际或已停用的原版一律拒绝。

    禁止下载的密级不会因存在扫描回执而放宽。
    """
    with pytest.raises(DomainError) as exc:
        require_readable(state, level, None, requested)
    assert exc.value.code == code


def test_negative_unverified_or_missing_proofs(receipts):
    """缺失、空编号、不安全、未核验或未批准的回执不能使用。

    分别验证可重试的索引未就绪和不可自动重试的审批缺失。
    """
    original, scan, gen = receipts
    empty = UUID(int=0)
    for receipt in [
        None,
        scan.model_copy(update={"clean": False}),
        scan.model_copy(update={"receipt_id": empty}),
    ]:
        with pytest.raises(DomainError) as exc:
            verified_scan(original, receipt)
        assert exc.value.code == ErrorCode.SCAN_REQUIRED
    for result in [
        None,
        gen.model_copy(update={"built": False}),
        gen.model_copy(update={"verified": False}),
        gen.model_copy(update={"generation_id": empty}),
    ]:
        with pytest.raises(DomainError) as exc:
            verified_generation(original, LEVEL, result, None, None)
        assert exc.value.code == ErrorCode.INDEX_NOT_READY and exc.value.retryable
    for changes in ({"approved": False}, {"approval_id": empty}):
        with pytest.raises(DomainError) as exc:
            verified_generation(original, LEVEL, gen.model_copy(update=changes), None, None)
        assert exc.value.code == ErrorCode.APPROVAL_REQUIRED and not exc.value.retryable
