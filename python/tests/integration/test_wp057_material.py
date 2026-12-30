"""真实 PostgreSQL 保存和恢复材料版本。

内容读取端仅使用本次用例的合成对象，不启用网络和外部存储。
"""

from uuid import uuid4

import pytest

from industrial_ai.contracts.errors import DomainError, ErrorCode
from industrial_ai.engines.writing.material import Reference
from industrial_ai.engines.writing.store import MaterialStore
from tests.integration.test_wp019_registry import fx as fx
from tests.unit.test_wp057_writing import example

pytestmark = pytest.mark.integration


def test_material_is_versioned_and_reauthorized(fx):
    """恢复同一材料，验证幂等重放、并发重复创建和依赖撤销。

    候选权限由合成租户的真实 ACL 提供。
    """
    doc = example(fx.actor)
    ref = Reference(ref=uuid4(), digest_hex=doc.digest())
    fx.grant(doc.material_id)
    fx.grant(ref.ref)
    live = True
    store = MaterialStore(fx.engine, fx.access, lambda *args: live, lambda a, r: doc)
    key = uuid4()
    assert store.create(ref, key) == store.create(ref, key) == 1
    assert store.current(doc.material_id) == doc
    with pytest.raises(DomainError) as conflict:
        store.create(ref, uuid4())
    assert conflict.value.code == ErrorCode.VERSION_CONFLICT
    live = False
    with pytest.raises(DomainError) as blocked:
        store.current(doc.material_id)
    assert blocked.value.code == ErrorCode.EVIDENCE_REVOKED
