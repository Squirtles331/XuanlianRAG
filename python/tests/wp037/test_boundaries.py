"""WP-037 追加边界与故障测试，不修改旧包用例。

约束：每个故障明确断言错误分类及无成功副作用。
边界：所有输入、授权、文件为本地合成；未测试的真实轨不声称通过。
"""

import os
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.models import ScopeKind, State
from tests.wp037.support import NOW, harness


@pytest.mark.security
@pytest.mark.parametrize(
    "suffix,media",
    [
        ("zip", "application/zip"),
        ("pdf", "application/pdf"),
        ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("txt", "application/zip"),
    ],
)
def test_tc037_security_unsupported_types(tmp_path: Path, suffix: str, media: str) -> None:
    """TC-037-SECURITY-1：无扫描能力类型必须拒绝。

    约束：不得将 PDF/Office 或压缩包空成功处理。
    边界：这些 P0 能力明确待扫描器政策批准。
    """
    h = harness(tmp_path)
    with pytest.raises(DomainError) as error:
        h.upload(filename="fixture." + suffix, media_type=media)
    assert error.value.code == ErrorCode.DOC_UNSUPPORTED
    assert error.value.details[0].message == str(h.context.trace_id)


@pytest.mark.security
@pytest.mark.parametrize("content", [b"name,value\nx,=1+1", b'name,value\nx,"@SUM(1)"'])
def test_tc037_security_csv_formula(tmp_path: Path, content: bytes) -> None:
    """TC-037-SECURITY-1：表格公式需要人工核验。

    约束：实际扫描 CSV 字节，不执行表达式。
    边界：不承诺完整表格解析。
    """
    h = harness(tmp_path)
    version = h.upload(content, filename="fixture.csv", media_type="text/csv")
    with pytest.raises(DomainError) as error:
        h.service.scan(h.context, version.id)
    assert error.value.code == ErrorCode.DATA_RESTRICTED


@pytest.mark.integration
@pytest.mark.parametrize("tamper", ["replace", "remove", "hardlink"])
def test_tc037_integration_real_blob_faults(tmp_path: Path, tamper: str) -> None:
    """TC-037-INTEGRATION-2 局部：真实文件损坏、缺失与硬链接。

    约束：对象故障实际发生，读取不得返回替代正文。
    边界：仅本工单临时目录，未触生产对象。
    """
    h = harness(tmp_path)
    version = h.published()
    path = h.objects.root / version.tenant_id.hex / version.blob_id.hex
    if tamper == "replace":
        path.write_bytes(b"tampered content")
    elif tamper == "remove":
        path.unlink()
    else:
        os.link(path, tmp_path / "additional-link")
    with pytest.raises(DomainError) as error:
        h.service.read(h.context, version.id)
    assert error.value.code == ErrorCode.DOC_CORRUPT
    assert error.value.details[0].message == str(h.context.trace_id)


@pytest.mark.security
@pytest.mark.parametrize(
    "field,value",
    [
        ("tenant_id", "uuid"),
        ("space_id", "uuid"),
        ("version_id", "uuid"),
        ("sha256", "0" * 64),
        ("actual_count", 0),
    ],
)
def test_tc037_security_generation_binding(tmp_path: Path, field: str, value: object) -> None:
    """TC-037-SECURITY-1：索引结果不能跨版本或租户复用。

    约束：故意返回错误端口结果，服务必须二次核验。
    边界：不修改公共索引协议。
    """
    h = harness(tmp_path)
    version = h.upload()
    version = h.service.scan(h.context, version.id)
    ref = h.index.build(version, b"synthetic evidence")
    h.index.refs[version.id] = ref.model_copy(update={field: uuid4() if value == "uuid" else value})
    with pytest.raises(DomainError) as error:
        h.service.publish(h.context, version.id, version.row_version)
    assert error.value.code == ErrorCode.INDEX_NOT_READY
    assert h.repository.state.versions[version.id].state == State.READY


@pytest.mark.security
def test_m11_edge_exact_generation_required(tmp_path: Path) -> None:
    """M11-EDGE：已发布引用禁止静默切换代次。

    约束：同 hash 但代次 ID 不同仍拒绝。
    边界：只改本地合成索引引用。
    """
    h = harness(tmp_path)
    version = h.published()
    h.index.refs[version.id] = h.index.refs[version.id].model_copy(update={"id": uuid4()})
    with pytest.raises(DomainError) as error:
        h.service.read(h.context, version.id, retrieval=True)
    assert error.value.code == ErrorCode.INDEX_NOT_READY


@pytest.mark.contract
def test_m11_func_catalog_pagination_and_acl_filter(tmp_path: Path) -> None:
    """M11-FUNC：目录按当前授权分页且不泄漏总数。

    约束：被拒绝和已删除版本不能列出。
    边界：排序是稳定 ID，不依赖随机创建顺序。
    """
    h = harness(tmp_path)
    versions = [h.upload() for _ in range(4)]
    h.authority.denied_versions.add(versions[0].id)
    h.service.invalidate(h.context, versions[1].id, delete=True)
    expected = sorted([versions[2].id, versions[3].id], key=lambda value: value.int)
    first = h.service.list_versions(h.context, h.space.id, limit=1)
    second = h.service.list_versions(h.context, h.space.id, after=first[0].id, limit=1)
    assert [first[0].id, second[0].id] == expected
    assert h.service.list_versions(h.context, h.space.id, after=second[0].id) == ()
    for limit in [0, 201, True]:
        with pytest.raises(DomainError) as error:
            h.service.list_versions(h.context, h.space.id, limit=limit)
        assert error.value.code == ErrorCode.DOC_LIMIT


@pytest.mark.security
def test_m11_edge_no_classification_downgrade_or_space_move(tmp_path: Path) -> None:
    """M11-EDGE：上传新版本不能隐式降级或迁移所属空间。

    约束：同租户文档 ID 所属空间固定。
    边界：降低分级/迁移需要独立批准流程，本包不提供。
    """
    h = harness(tmp_path)
    old = h.published()
    with pytest.raises(DomainError) as error:
        h.upload(document_id=old.document_id, expected_version=1, classification=1)
    assert error.value.code == ErrorCode.DATA_RESTRICTED
    target = h.space.model_copy(update={"id": uuid4()})
    h.authority.allow(h.context, target)
    h.service.create_space(h.context, target)
    with pytest.raises(DomainError) as error:
        h.service.upload(h.context, target.id, h.command(document_id=old.document_id), b"another")
    assert error.value.code == ErrorCode.VERSION_CONFLICT


@pytest.mark.unit
def test_tc037_neg_deadline_and_expired_retention(tmp_path: Path) -> None:
    """TC-037-NEG：截止与保留过期不得读出正文。

    约束：边界时刻即拒绝，不允许重试扩张权限。
    边界：时间为确定性测试时钟。
    """
    h = harness(tmp_path)
    version = h.published()
    expired = h.context.model_copy(update={"deadline_at": NOW})
    with pytest.raises(DomainError) as error:
        h.service.read(expired, version.id)
    assert error.value.code == ErrorCode.DEADLINE_EXCEEDED
    h.service._clock = lambda: NOW + timedelta(days=1)
    later = h.context.model_copy(update={"deadline_at": NOW + timedelta(days=2)})
    with pytest.raises(DomainError) as error:
        h.service.read(later, version.id)
    assert error.value.code == ErrorCode.REVOKED


@pytest.mark.security
def test_tc037_security_agent_scope_binding(tmp_path: Path) -> None:
    """TC-037-SECURITY-1：Agent 空间不能借用另一个 Agent 上下文。

    约束：即使主体与租户相同也必须匹配 Agent。
    边界：Agent 身份仍为本地合成。
    """
    h = harness(tmp_path, ScopeKind.AGENT)
    version = h.published()
    wrong = h.context.model_copy(update={"agent_id": uuid4()})
    with pytest.raises(DomainError) as error:
        h.service.read(wrong, version.id)
    assert error.value.code == ErrorCode.ACL_DENIED


@pytest.mark.security
def test_m11_edge_source_revocation_blocks_reference(tmp_path: Path) -> None:
    """M11-EDGE：源文档撤销后链接和索引残留不可读。

    约束：目标许可仍存在，源活检必须阻断。
    边界：链接不复制正文。
    """
    h = harness(tmp_path)
    version = h.published()
    target = h.space.model_copy(update={"id": uuid4()})
    h.authority.allow(h.context, target)
    h.service.create_space(h.context, target)
    binding = h.service.bind(h.context, version.id, target.id)
    h.service.invalidate(h.context, version.id)
    with pytest.raises(DomainError) as error:
        h.service.read_binding(h.context, binding.id)
    assert error.value.code == ErrorCode.REVOKED


@pytest.mark.unit
def test_tc037_neg_cancel_has_no_retry(tmp_path: Path) -> None:
    """TC-037-NEG：已扫描和已取消状态不重新取消或扫描。

    约束：非法状态明确失败，无自动重跑。
    边界：不涉及旧缺陷轮次。
    """
    h = harness(tmp_path)
    version = h.published()
    with pytest.raises(DomainError) as error:
        h.service.cancel(h.context, version.id)
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(DomainError):
        h.upload(document_id=version.document_id, expected_version=0)
