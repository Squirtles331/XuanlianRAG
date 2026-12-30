"""WP-037 错误关联与非法状态回归。

约束：保留真实错误，不降低断言或跳过用例。
边界：依赖异常注入仅验证本地处理分支，不代替真实服务故障轨。
"""

from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.isolation import scan_text
from tests.wp037.support import NOW, harness


@pytest.mark.unit
@pytest.mark.parametrize(
    "exception,code",
    [(TimeoutError(), ErrorCode.DEADLINE_EXCEEDED), (OSError(), ErrorCode.DEPENDENCY_UNAVAILABLE)],
)
def test_tc037_neg_dependency_error_typed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exception: Exception,
    code: ErrorCode,
) -> None:
    """TC-037-NEG：依赖抛出 I/O 或超时后分类失败。

    约束：不自动重试，trace 保留。
    边界：使用故障注入，不声称是真实服务中断。
    """
    h = harness(tmp_path)
    version = h.published()

    def fail(*args: object, **kwargs: object) -> None:
        raise exception

    monkeypatch.setattr(h.authority, "require", fail)
    with pytest.raises(DomainError) as error:
        h.service.read(h.context, version.id)
    assert error.value.code == code
    assert error.value.details[0].message == str(h.context.trace_id)


@pytest.mark.unit
def test_tc037_neg_real_object_write_failure(tmp_path: Path) -> None:
    """TC-037-NEG：真实磁盘目录冲突导致上传失败。

    约束：元数据不登记成功，错误带关联信息。
    边界：故障只发生于临时隔离目录。
    """
    h = harness(tmp_path)
    (h.objects.root / h.context.tenant_id.hex).write_bytes(b"not a directory")
    with pytest.raises(DomainError) as error:
        h.upload()
    assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
    assert not h.repository.state.versions


@pytest.mark.security
def test_tc037_security_scan_hash_cannot_be_rebound(tmp_path: Path) -> None:
    """TC-037-SECURITY-1：扫描函数独立拒绝不匹配摘要。

    约束：不可把其他版本的扫描内容绑定到本版本。
    边界：只调用确定性本地扫描器。
    """
    h = harness(tmp_path)
    version = h.upload()
    with pytest.raises(DomainError) as error:
        scan_text(version, b"another")
    assert error.value.code == ErrorCode.DOC_CORRUPT


@pytest.mark.security
def test_tc037_security_unknown_references_hidden(tmp_path: Path) -> None:
    """TC-037-SECURITY-1：不存在的资源不能暴露存在性。

    约束：未知空间/文档/链接统一 ACL_DENIED。
    边界：不尝试枚举真实对象。
    """
    h = harness(tmp_path)
    for operation in [
        lambda: h.service.read(h.context, uuid4()),
        lambda: h.service.read_binding(h.context, uuid4()),
        lambda: h.service.list_versions(h.context, uuid4()),
    ]:
        with pytest.raises(DomainError) as error:
            operation()
        assert error.value.code == ErrorCode.ACL_DENIED


@pytest.mark.unit
def test_tc037_neg_ready_not_retrievable_or_shareable(tmp_path: Path) -> None:
    """TC-037-NEG：扫描通过不等于已发布。

    约束：READY 不可检索或创建发布链接。
    边界：下载允许已扫描原件，检索权限另行检查。
    """
    h = harness(tmp_path)
    version = h.upload()
    h.service.scan(h.context, version.id)
    with pytest.raises(DomainError) as error:
        h.service.read(h.context, version.id, retrieval=True)
    assert error.value.code == ErrorCode.INDEX_NOT_READY
    with pytest.raises(DomainError) as error:
        h.service.bind(h.context, version.id, h.space.id)
    assert error.value.code == ErrorCode.INDEX_NOT_READY


@pytest.mark.contract
def test_m11_func_space_ownership_and_model_boundaries(tmp_path: Path) -> None:
    """M11-FUNC：空间创建幂等及模型范围保留验证。

    约束：定义冲突不能原地覆盖，所有者必须匹配创建主体。
    边界：不修改现有空间或公共契约。
    """
    h = harness(tmp_path)
    assert h.service.create_space(h.context, h.space) == h.space
    changed = h.space.model_copy(update={"revision": 2})
    with pytest.raises(DomainError) as error:
        h.service.create_space(h.context, changed)
    assert error.value.code == ErrorCode.VERSION_CONFLICT
    with pytest.raises(DomainError) as error:
        h.service.create_space(h.context, h.space.model_copy(update={"owner_id": uuid4()}))
    assert error.value.code == ErrorCode.ACL_DENIED
    invalid_values: list[dict[str, object]] = [{"retention_until": NOW}, {"agent_id": uuid4()}]
    for values in invalid_values:
        with pytest.raises(ValidationError):
            type(h.space).model_validate(h.space.model_dump() | values)


@pytest.mark.unit
def test_tc037_neg_invalid_cursor_and_clock(tmp_path: Path) -> None:
    """TC-037-NEG：非法游标和无时区时钟失败。

    约束：边界值不产生成功目录响应。
    边界：无回退为系统当前时间。
    """
    h = harness(tmp_path)
    with pytest.raises(DomainError) as error:
        h.service.list_versions(h.context, h.space.id, after=cast(UUID, "invalid"))
    assert error.value.code == ErrorCode.DOC_LIMIT
    h.service._clock = lambda: NOW.replace(tzinfo=None)
    with pytest.raises(DomainError) as error:
        h.upload()
    assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE


@pytest.mark.security
def test_tc037_security_list_dependency_failure_not_filtered(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TC-037-SECURITY-1：逐条目录权限故障不伪装为空列表。

    约束：只有明确无权才过滤，系统不可用必须抛出。
    边界：故障注入不修改生产授权。
    """
    h = harness(tmp_path)
    h.upload()
    original = h.authority.require
    calls = 0

    def fail_second(*args: object, **kwargs: object) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise DomainError(ErrorCode.DEPENDENCY_UNAVAILABLE, "synthetic list outage")
        original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(h.authority, "require", fail_second)
    with pytest.raises(DomainError) as error:
        h.service.list_versions(h.context, h.space.id)
    assert error.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
