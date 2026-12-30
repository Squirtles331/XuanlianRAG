"""S1 对账、孤儿及撤权后清理计划的本地合成回归。

约束：产品只读；测试物理删除严格限制显式登记的 tmp_path 对象。
边界：合成权威事实不是 PG/M01 验收，不清理项目或真实资料。
"""

import hashlib
import os
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.knowledge.catalog.domain.recovery import (
    RecoveryAction,
    RecoveryPolicy,
    RecoveryReceipt,
)
from tests.wp037.support import NOW, Harness, harness


def enable(h: Harness) -> None:
    """显式授予合成维护许可并固定临时文件时间。

    约束：只用于测试主体，不能批准生产操作。
    边界：不隐式给普通 read/write 权限附加维护能力。
    """
    h.authority.allow(h.context, h.space, {"reconcile_tenant"})


def receipt(h: Harness, blob: object, data: bytes) -> RecoveryReceipt:
    """构造已核对的合成清理事实。

    约束：路径对象已由 fixture 独立登记并设为过期。
    边界：这些事实不能由外部请求直接传到生产维护端。
    """
    from uuid import UUID

    assert isinstance(blob, UUID)
    return RecoveryReceipt(
        h.context.tenant_id,
        h.space.id,
        blob,
        hashlib.sha256(data).hexdigest(),
        len(data),
        NOW - timedelta(seconds=1),
        True,
        True,
        False,
        True,
    )


@pytest.mark.integration
def test_s1_failed_commit_orphan_default_read_only(tmp_path: Path) -> None:
    """S1：提交回滚后的真实磁盘孤儿默认保留。

    约束：无归属回执时只报告不透明的待核对状态。
    边界：不删除、重传或补造目录引用。
    """
    h = harness(tmp_path)
    enable(h)
    h.repository.fail_commit = True
    with pytest.raises(DomainError):
        h.upload()
    h.repository.fail_commit = False
    before = tuple(h.objects.root.rglob("*"))
    plan = h.service.plan_recovery(h.context, h.space.id)
    assert len(plan) == 1 and plan[0].reason == "unknown_ownership"
    assert plan[0].blob_id is None and plan[0].action == RecoveryAction.HOLD
    assert before == tuple(h.objects.root.rglob("*"))
    assert h.repository.state.versions == {} and len(h.repository.state.events) == 1


@pytest.mark.integration
def test_s1_missing_corrupt_and_cancelled_objects(tmp_path: Path) -> None:
    """S1：缺失、损坏与取消版本不能被当成可清理孤儿。

    约束：取消版本仍有权威引用，默认 KEEP。
    边界：计划不自动修复损坏或删除失败版本。
    """
    h = harness(tmp_path)
    enable(h)
    missing, corrupt, cancelled = h.upload(), h.upload(), h.upload()
    (h.objects.root / missing.tenant_id.hex / missing.blob_id.hex).unlink()
    (h.objects.root / corrupt.tenant_id.hex / corrupt.blob_id.hex).write_bytes(b"bad")
    h.service.cancel(h.context, cancelled.id)
    plan = {item.blob_id: item for item in h.service.plan_recovery(h.context, h.space.id)}
    assert plan[missing.blob_id].action == RecoveryAction.MISSING
    assert plan[corrupt.blob_id].action == RecoveryAction.CORRUPT
    assert plan[cancelled.blob_id].action == RecoveryAction.KEEP


@pytest.mark.security
@pytest.mark.parametrize(
    "mutate,reason",
    [
        (lambda r: replace(r, commit_resolved=False), "commit_unknown"),
        (lambda r: replace(r, lease_until=None), "lease_unknown_or_active"),
        (lambda r: replace(r, lease_until=NOW), "lease_unknown_or_active"),
        (lambda r: replace(r, references_cleared=False), "reference_hold_or_replay_unresolved"),
        (lambda r: replace(r, legal_hold=True), "reference_hold_or_replay_unresolved"),
        (lambda r: replace(r, replay_safe=False), "reference_hold_or_replay_unresolved"),
    ],
)
def test_s1_unresolved_cleanup_facts_hold(
    tmp_path: Path, mutate: Callable[[RecoveryReceipt], RecoveryReceipt], reason: str
) -> None:
    """S1：提交、租约、引用、保全及回放任一不明均保留。

    约束：通过实际原件核验后仍须逐项满足权威条件。
    边界：只计划，不接受这些值作为物理删除批准。
    """
    h = harness(tmp_path)
    enable(h)
    data = b"orphan fixture"
    blob = h.objects.put(h.context.tenant_id, data)
    path = h.objects.root / h.context.tenant_id.hex / blob.hex
    os.utime(path, (NOW.timestamp() - 60, NOW.timestamp() - 60))
    facts = mutate(receipt(h, blob, data))
    plan = h.service.plan_recovery(
        h.context, h.space.id, receipts=(facts,), policy=RecoveryPolicy(timedelta(seconds=10))
    )
    assert plan[0].action == RecoveryAction.HOLD and plan[0].reason == reason
    assert path.read_bytes() == data


@pytest.mark.integration
def test_s1_synthetic_cleanup_recheck_repeat_and_replay(tmp_path: Path) -> None:
    """S1：仅清单中的合成孤儿在复核后物理删除，重复演练无副作用。

    约束：删除发生在测试代码且在临时根内精确单文件，无批量/递归清理。
    边界：产品模块仍没有删除函数，不能在真实目录复用此 fixture。
    """
    h = harness(tmp_path)
    enable(h)
    data = b"owned orphan fixture"
    blob = h.objects.put(h.context.tenant_id, data)
    path = h.objects.root / h.context.tenant_id.hex / blob.hex
    os.utime(path, (NOW.timestamp() - 60, NOW.timestamp() - 60))
    facts = receipt(h, blob, data)
    policy = RecoveryPolicy(timedelta(seconds=10))
    assert (
        h.service.plan_recovery(h.context, h.space.id, receipts=(facts,))[0].reason
        == "policy_unapproved"
    )
    first = h.service.plan_recovery(h.context, h.space.id, receipts=(facts,), policy=policy)
    assert first[0].action == RecoveryAction.PURGE_CANDIDATE
    assert first == h.service.plan_recovery(h.context, h.space.id, receipts=(facts,), policy=policy)
    assert path.resolve().is_relative_to(tmp_path.resolve()) and not path.is_symlink()
    assert path.read_bytes() == data
    path.unlink()
    repeat = h.service.plan_recovery(h.context, h.space.id, receipts=(facts,), policy=policy)
    assert repeat[0].action == RecoveryAction.MISSING
    assert repeat == h.service.plan_recovery(
        h.context, h.space.id, receipts=(facts,), policy=policy
    )
    assert not path.exists()


@pytest.mark.security
def test_s1_revoke_retention_and_scope_do_not_authorize_deletion(tmp_path: Path) -> None:
    """S1：撤权立即拒绝读取，但仍在保留期内不能清退。

    约束：错误租户回执拒绝，维护权限单独核验。
    边界：本例不物理删除任何对象。
    """
    h = harness(tmp_path)
    version = h.published()
    with pytest.raises(DomainError) as error:
        h.service.plan_recovery(h.context, h.space.id)
    assert error.value.code == ErrorCode.ACL_DENIED
    enable(h)
    h.service.invalidate(h.context, version.id)
    facts = receipt(h, version.blob_id, b"synthetic evidence")
    path = h.objects.root / version.tenant_id.hex / version.blob_id.hex
    os.utime(path, (NOW.timestamp() - 60, NOW.timestamp() - 60))
    plan = h.service.plan_recovery(
        h.context, h.space.id, receipts=(facts,), policy=RecoveryPolicy(timedelta(seconds=10))
    )
    assert plan[0].reason == "retention_active"
    with pytest.raises(DomainError) as error:
        h.service.read(h.context, version.id)
    assert error.value.code == ErrorCode.REVOKED
    with pytest.raises(DomainError) as error:
        h.service.plan_recovery(
            h.context, h.space.id, receipts=(replace(facts, tenant_id=uuid4()),)
        )
    assert error.value.code == ErrorCode.ACL_DENIED
    assert path.exists()
